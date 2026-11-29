"""Offline CLI and deterministic generate/extract/compile/repair state machine."""

# Bootstrap before application or third-party imports; also works with -I -S.
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR / "libs"))
sys.path.insert(1, str(BASE_DIR / "src"))

import argparse
import json
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Callable, Dict, List, Optional

try:
    from .extractor import ExtractionError, extract_java_files, java_package, validate_java_path, write_files
    from .java_runner import JavaRunner, ValidationResult
    from .llm_engine import Generation, LLMEngine, ModelError
    from .prompts import MODES, build_messages
except ImportError:
    from extractor import ExtractionError, extract_java_files, java_package, validate_java_path, write_files
    from java_runner import JavaRunner, ValidationResult
    from llm_engine import Generation, LLMEngine, ModelError
    from prompts import MODES, build_messages


def load_config(path: Path) -> dict:
    config = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(config, dict) or config.get("schema_version", 1) != 1:
        raise ValueError("配置必须是 schema_version=1 的 JSON 对象")
    for key, default, minimum, maximum in (("max_retries", 4, 0, 4), ("max_java_files", 4, 1, 4)):
        value = config.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
            raise ValueError("{} 必须是 {}–{} 的整数".format(key, minimum, maximum))
        config[key] = value
    workspace = config.get("workspace_dir", "workspace")
    if not isinstance(workspace, str) or not workspace.strip():
        raise ValueError("workspace_dir 必须是非空路径")
    return config


def _json(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")


@dataclass
class Task:
    mode: str
    requirement: str = ""
    sources: Dict[str, str] = field(default_factory=dict)
    tests: Dict[str, str] = field(default_factory=dict)
    main_class: Optional[str] = None
    stdin: str = ""
    initial_errors: str = ""
    run_tests: Optional[bool] = None


@dataclass
class TaskResult:
    task_dir: Path
    status: str = "running"
    generation_count: int = 0
    repairs_used: int = 0
    output_dir: Optional[Path] = None
    diagnostics: str = ""
    validation: Optional[ValidationResult] = None
    states: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status in ("passed", "compiled_only")


class OfflineJavaAgent:
    def __init__(self, engine, runner: JavaRunner, workspace: Path, *, max_retries: int = 4, max_java_files: int = 4):
        if isinstance(max_retries, bool) or not isinstance(max_retries, int) or not 0 <= max_retries <= 4:
            raise ValueError("最多允许 4 次自动修复，max_retries 必须在 0–4 之间")
        if isinstance(max_java_files, bool) or not isinstance(max_java_files, int) or not 1 <= max_java_files <= 4:
            raise ValueError("max_java_files 必须在 1–4 之间")
        self.engine, self.runner = engine, runner
        self.workspace = Path(workspace).resolve()
        self.max_retries, self.max_java_files = max_retries, max_java_files

    def _check_task(self, task: Task):
        if task.mode not in MODES:
            raise ValueError("未知任务模式")
        if task.mode in ("fill", "repair") and not task.sources:
            raise ValueError("填空/修复模式需要可编辑 Java 源码")
        if task.mode == "generate" and not task.requirement.strip():
            raise ValueError("生成模式需要题目要求")
        if len(task.sources) > self.max_java_files:
            raise ValueError("可编辑源码文件超过上限")
        names = set()
        for name, source in list(task.sources.items()) + list(task.tests.items()):
            safe = validate_java_path(name)
            if safe != name:
                raise ValueError("任务内文件名请使用规范的 / 分隔路径: " + name)
            if name.casefold() in names:
                raise ValueError("源码/人工测试名称重叠或大小写冲突: " + name)
            if not isinstance(source, str) or not source.strip():
                raise ValueError("源码内容为空: " + name)
            names.add(name.casefold())

    def _merge(self, task: Task, current: Dict[str, str], extracted: Dict[str, str]) -> Dict[str, str]:
        candidate = dict(current)
        readonly = {name.casefold(): name for name in task.tests}
        known = {name.casefold(): name for name in current}
        changed = False
        for name, code in extracted.items():
            if name.casefold() in readonly:
                original = readonly[name.casefold()]
                if name == original and code.strip() == task.tests[original].strip():
                    continue  # Tolerate an unchanged echoed test, never write it.
                raise ExtractionError("禁止改写人工测试: " + original)
            if name.casefold() in known and name != known[name.casefold()]:
                raise ExtractionError("已有文件名大小写不能改变: " + name)
            if task.mode in ("fill", "repair") and name not in task.sources:
                raise ExtractionError("本模式只能修改指定的原始文件，禁止新增/重命名: " + name)
            candidate[name] = code
            changed = True
        if not changed:
            raise ExtractionError("没有返回可编辑的 Java 文件")
        if len(candidate) > self.max_java_files:
            raise ExtractionError("可编辑 Java 文件总数超过 {}".format(self.max_java_files))
        return candidate

    def _validate(self, task: Task, sources: Dict[str, str], folder: Path) -> ValidationResult:
        write_files(dict(sources, **task.tests), folder)
        result = self.runner.compile_and_test(folder, main_class=task.main_class,
                                              run_tests=task.run_tests, stdin=task.stdin)
        _json(folder.parent / "validation.json", asdict(result))
        return result

    @staticmethod
    def _infrastructure_error(validation: ValidationResult) -> bool:
        return bool(validation.compilation.error or validation.compilation.timed_out
                    or any(run.error for run in validation.runs.values()))

    def run(self, task: Task, *, on_token: Optional[Callable[[str], None]] = None,
            on_status: Optional[Callable[[str], None]] = None) -> TaskResult:
        self._check_task(task)
        self.workspace.mkdir(parents=True, exist_ok=True)
        task_dir = Path(tempfile.mkdtemp(prefix="task-" + datetime.now().strftime("%Y%m%d-%H%M%S-") , dir=self.workspace))
        result = TaskResult(task_dir)

        def state(value, message):
            result.states.append(value)
            if on_status:
                on_status(message)

        def finish(status, diagnostics="", current=None):
            result.status, result.diagnostics = status, diagnostics
            result.output_dir = None
            if current is not None and status in ("passed", "compiled_only"):
                output_dir = task_dir / "output"
                write_files(dict(current, **task.tests), output_dir)
                result.output_dir = output_dir
            state(status.upper(), diagnostics or ("仅编译通过" if status == "compiled_only" else "验证通过"))
            _json(task_dir / "result.json", asdict(result))
            return result

        current = dict(task.sources)
        feedback = task.initial_errors
        invalid_output = ""
        try:
            state("READ", "任务目录: " + str(task_dir))
            write_files(task.sources, task_dir / "input" / "sources")
            write_files(task.tests, task_dir / "input" / "tests")
            _json(task_dir / "input" / "task.json", asdict(task))
            if task.mode == "repair":
                state("BASELINE", "先编译并验证现有代码")
                result.validation = self._validate(task, current, task_dir / "baseline" / "src")
                if self._infrastructure_error(result.validation):
                    return finish("error", result.validation.diagnostics)
                if result.validation.ok and not task.initial_errors.strip():
                    return finish("compiled_only" if result.validation.tests_skipped else "passed", current=current)
                feedback = "\n".join(text for text in (task.initial_errors, result.validation.diagnostics) if text)

            for index in range(self.max_retries + 1):
                result.repairs_used = index
                attempt = task_dir / "attempts" / "{:02d}".format(index)
                attempt.mkdir(parents=True)
                context = "主类: {}；运行验证: {}；标准输入:\n{}".format(
                    task.main_class or "自动发现", task.run_tests if task.run_tests is not None else "使用配置", task.stdin)
                messages = build_messages(task.mode, task.requirement, current, task.tests,
                                          diagnostics=feedback, repair_round=index,
                                          invalid_output=invalid_output, max_files=self.max_java_files,
                                          execution_context=context)
                _json(attempt / "messages.json", messages)
                state("GENERATE" if index == 0 else "REPAIR", "首次生成" if index == 0 else "自动修复 {}/{}".format(index, self.max_retries))
                result.generation_count += 1
                generation = self.engine.generate(messages, on_token=on_token)
                if not isinstance(generation, Generation):
                    raise ModelError("推理引擎必须返回 Generation 结果")
                (attempt / "response.txt").write_text(generation.text, encoding="utf-8")
                _json(attempt / "generation.json", {key: value for key, value in asdict(generation).items() if key != "text"})
                try:
                    state("EXTRACT", "提取并检查 Java 文件")
                    if generation.finish_reason == "length":
                        raise ExtractionError("生成达到 token 上限，可能不完整；请缩短代码或只返回需要修改的完整文件。")
                    extracted = extract_java_files(generation.text,
                                                   default_filename=next(iter(current)) if len(current) == 1 else None,
                                                   max_files=self.max_java_files + len(task.tests))
                    current = self._merge(task, current, extracted)
                except ExtractionError as exc:
                    feedback, invalid_output = str(exc), generation.text
                    (attempt / "error.txt").write_text(feedback, encoding="utf-8")
                    continue
                invalid_output = ""
                state("VALIDATE", "编译并运行验证")
                result.validation = self._validate(task, current, attempt / "src")
                if self._infrastructure_error(result.validation):
                    return finish("error", result.validation.diagnostics)
                if result.validation.ok:
                    return finish("compiled_only" if result.validation.tests_skipped else "passed", current=current)
                feedback = result.validation.diagnostics
            return finish("failed", "已用完 {} 次自动修复。\n{}".format(self.max_retries, feedback))
        except KeyboardInterrupt:
            return finish("cancelled", "任务已中断；原始输入与已完成的轮次记录已保留。")
        except (ModelError, OSError, ValueError) as exc:
            return finish("error", str(exc))


def input_path(value: str, workspace: Path) -> Path:
    path = Path(value.strip().strip('"'))
    return (path if path.is_absolute() else workspace / path).resolve()


def read_sources(values: List[str], workspace: Path) -> Dict[str, str]:
    files = {}
    seen = set()
    for value in values:
        path = input_path(value, workspace)
        paths = sorted(path.rglob("*.java")) if path.is_dir() else [path]
        if not paths:
            raise ValueError("目录没有 Java 文件: " + str(path))
        for file in paths:
            if file.suffix != ".java" or not file.is_file():
                raise ValueError("需要 .java 文件或源码目录: " + str(file))
            if path.is_dir():
                try:
                    file.resolve().relative_to(path)
                except ValueError:
                    raise ValueError("源码链接越出输入目录: " + str(file)) from None
            source = file.read_text(encoding="utf-8-sig")
            package = java_package(source)
            name = file.relative_to(path).as_posix() if path.is_dir() else ((package.replace(".", "/") + "/") if package else "") + file.name
            name = validate_java_path(name)
            if name.casefold() in seen:
                raise ValueError("重复输入文件: " + name)
            seen.add(name.casefold())
            files[name] = source
    return files


def _multiline(label: str) -> str:
    print(label + "（单独输入一行 . 结束）")
    lines = []
    while True:
        line = input()
        if line == ".":
            return "\n".join(lines)
        lines.append(line)


def _print_result(result: TaskResult):
    print("\n结果: {}；模型调用 {} 次，自动修复 {} 次".format(result.status, result.generation_count, result.repairs_used))
    print("任务记录: " + str(result.task_dir))
    if result.output_dir:
        print("结果源码: " + str(result.output_dir))
    if result.diagnostics:
        print(result.diagnostics)
    if result.validation:
        if result.validation.tests_skipped:
            print("运行验证: " + result.validation.skip_reason)
        for name, execution in result.validation.runs.items():
            print("{}: returncode={}, timeout={}".format(name, execution.returncode, execution.timed_out))
            if execution.stdout:
                print(execution.stdout.rstrip())


def _interactive(engine, agent, stream):
    while True:
        print("\n离线 Java Agent | 当前模型: " + engine.model_path.name)
        print("1. 代码填空补全\n2. 根据需求生成多类 Java 程序\n3. 修复现有报错代码\n4. 切换本地模型\n0. 退出")
        try:
            choice = input("选择: ").strip()
            if choice == "0":
                return 0
            if choice == "4":
                models = engine.list_models()
                for index, path in enumerate(models, 1):
                    print("{}. {}".format(index, path.name))
                if not models:
                    print("models/ 尚无 GGUF 文件。")
                    continue
                selected = input("模型序号（或 primary / fallback）: ").strip()
                if selected.isdigit():
                    number = int(selected)
                    if not 1 <= number <= len(models):
                        raise ValueError("模型序号超出范围")
                    selected = str(models[number - 1])
                print("已选择: " + str(engine.switch_model(selected)))
                continue
            mode = {"1": "fill", "2": "generate", "3": "repair"}.get(choice)
            if mode is None:
                print("请输入 0–4。")
                continue
            requirement = _multiline("输入题目要求，也可粘贴包含完整 Java 源码的题目")
            print("相对路径以 {} 为基准。多个路径用 | 分隔。".format(agent.workspace))
            sources = read_sources([v.strip() for v in input("可编辑源码文件/目录（可留空）: ").split("|") if v.strip()], agent.workspace)
            tests = read_sources([v.strip() for v in input("人工测试文件/目录（只读，可留空）: ").split("|") if v.strip()], agent.workspace)
            if mode in ("fill", "repair") and not sources:
                sources = extract_java_files(requirement, max_files=agent.max_java_files)
            main_class = input("测试主类（留空自动发现）: ").strip() or None
            run_tests = False if input("编译后运行测试？[Y/n]: ").strip().lower() == "n" else None
            stdin_file = input("标准输入文本文件（相对 workspace，可留空）: ").strip()
            stdin = input_path(stdin_file, agent.workspace).read_text(encoding="utf-8-sig") if stdin_file else ""
            errors = _multiline("粘贴已有错误（可直接输入 . 跳过）") if mode == "repair" else ""
            task = Task(mode, requirement, sources, tests, main_class, stdin, errors, run_tests)
            result = agent.run(task, on_token=stream, on_status=lambda text: print("\n[状态] " + text, flush=True))
            _print_result(result)
            if result.status == "cancelled":
                return 130
        except EOFError:
            return 0
        except (OSError, ValueError, ModelError) as exc:
            print("错误: " + str(exc))


def main(argv=None) -> int:
    # Configure before argparse: --help also prints Chinese, including when
    # stdout is redirected to a pipe on an English Windows installation.
    for output in (sys.stdout, sys.stderr):
        if hasattr(output, "reconfigure"):
            output.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="本地 Qwen2.5-Coder GGUF 离线 Java Agent")
    parser.add_argument("--config", type=Path, default=BASE_DIR / "config.json")
    parser.add_argument("--mode", choices=list(MODES) + ["1", "2", "3"])
    question = parser.add_mutually_exclusive_group()
    question.add_argument("--prompt", default="")
    question.add_argument("--prompt-file", help="UTF-8 题目文件；相对 workspace")
    parser.add_argument("--source", action="append", default=[], help="可编辑 Java 文件或目录，可重复；相对 workspace")
    parser.add_argument("--test", action="append", default=[], help="只读人工测试文件或目录，可重复；相对 workspace")
    parser.add_argument("--main-class", help="例如 lesson.Client；默认自动发现 main")
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--stdin", default="")
    inputs.add_argument("--stdin-file", help="UTF-8 标准输入文件；相对 workspace")
    errors = parser.add_mutually_exclusive_group()
    errors.add_argument("--error", default="")
    errors.add_argument("--error-file", help="UTF-8 已有错误文本；相对 workspace")
    parser.add_argument("--model", help="primary / fallback / models/ 内 GGUF 路径；路径相对 config.json")
    parser.add_argument("--list-models", action="store_true")
    parser.add_argument("--no-run", action="store_true", help="只编译，不运行 Java")
    parser.add_argument("--quiet", action="store_true", help="隐藏流式代码，保留状态和结果")
    args = parser.parse_args(argv)
    engine = None
    try:
        config_path = args.config.resolve()
        config = load_config(config_path)
        base = config_path.parent
        workspace = (base / config.get("workspace_dir", "workspace")).resolve()
        engine = LLMEngine(base, config)
        if args.list_models:
            models = engine.list_models()
            print("\n".join(str(path) for path in models) if models else "models/ 尚无 GGUF 文件。")
            return 0
        if args.model:
            engine.switch_model(args.model)
        runner = JavaRunner.from_config(config_path)
        agent = OfflineJavaAgent(engine, runner, workspace, max_retries=config["max_retries"], max_java_files=config["max_java_files"])
        stream = None if args.quiet else lambda token: print(token, end="", flush=True)
        if args.mode is None:
            if args.prompt or args.prompt_file or args.source or args.test or args.main_class or args.stdin or args.stdin_file or args.error or args.error_file or args.no_run:
                parser.error("使用任务参数时必须指定 --mode")
            return _interactive(engine, agent, stream)
        mode = {"1": "fill", "2": "generate", "3": "repair"}.get(args.mode, args.mode)
        requirement = input_path(args.prompt_file, workspace).read_text(encoding="utf-8-sig") if args.prompt_file else args.prompt
        sources = read_sources(args.source, workspace)
        tests = read_sources(args.test, workspace)
        if mode in ("fill", "repair") and not sources:
            sources = extract_java_files(requirement, max_files=config["max_java_files"])
        stdin = input_path(args.stdin_file, workspace).read_text(encoding="utf-8-sig") if args.stdin_file else args.stdin
        errors = input_path(args.error_file, workspace).read_text(encoding="utf-8-sig") if args.error_file else args.error
        task = Task(mode, requirement, sources, tests, args.main_class, stdin, errors, False if args.no_run else None)
        result = agent.run(task, on_token=stream, on_status=lambda text: print("\n[状态] " + text, flush=True))
        _print_result(result)
        return 0 if result.ok else (130 if result.status == "cancelled" else 1)
    except KeyboardInterrupt:
        print("\n已中断。")
        return 130
    except (OSError, ValueError, TypeError, ModelError) as exc:
        print("错误: " + str(exc), file=sys.stderr)
        return 2
    finally:
        if engine is not None:
            engine.close()


if __name__ == "__main__":
    raise SystemExit(main())
