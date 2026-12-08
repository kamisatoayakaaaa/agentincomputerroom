"""Compile Java sources and optionally execute main classes using the local JDK.

Each validation uses a fresh temporary class directory. Generated Java has the
user's permissions: this module is a compiler/test runner, not an OS sandbox.
"""

import json
import locale
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

try:
    from .extractor import java_package, java_types, mask_java_noncode
except ImportError:  # Supports both `from src...` and direct src/ imports.
    from extractor import java_package, java_types, mask_java_noncode


@dataclass(frozen=True)
class CommandResult:
    command: Tuple[str, ...]
    returncode: Optional[int]
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    elapsed_seconds: float = 0.0
    error: str = ""
    output_truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out and not self.error


@dataclass
class ValidationResult:
    compilation: CommandResult
    runs: Dict[str, CommandResult] = field(default_factory=dict)
    diagnostics: str = ""
    tests_skipped: bool = False
    skip_reason: str = ""

    @property
    def ok(self) -> bool:
        return self.compilation.ok and all(run.ok for run in self.runs.values())


def _decode(data: bytes) -> str:
    for encoding in dict.fromkeys(("utf-8", locale.getpreferredencoding(False), "gb18030")):
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def _jdk_environment() -> Dict[str, str]:
    env = dict(os.environ)
    # Avoid accidental agents, options, or classpaths injected by the host.
    for key in ("CLASSPATH", "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS", "JDK_JAVAC_OPTIONS"):
        env.pop(key, None)
    return env


def resolve_jdk_tool(command: str) -> str:
    """Resolve an already selected local JDK tool without installing anything."""
    if not isinstance(command, str) or not command.strip():
        raise ValueError("JDK 工具路径不能为空")
    candidate = shutil.which(command)
    if not candidate:
        raise FileNotFoundError("找不到 JDK 工具；请准备 runtime/jdk17，或在 config.json 配置已有 JDK 的路径: " + command)
    path = Path(candidate).resolve()
    if path.suffix.lower() in (".bat", ".cmd", ".ps1", ".sh"):
        raise ValueError("请直接指定白名单内的 javac/java 可执行文件: " + str(path))
    return str(path)


def run_command(command: Sequence[str], *, cwd: Path, timeout: float,
                max_output_chars: int = 12000, stdin: str = "") -> CommandResult:
    """Bound captured output in RAM while continuously draining both pipes.

    stdin comes from a temporary file so programs see EOF instead of waiting
    for an interactive terminal. A timeout kills and reaps the direct child.
    """
    if not math.isfinite(timeout) or timeout <= 0 or max_output_chars < 1:
        raise ValueError("timeout 和 max_output_chars 必须为正数")
    args = tuple(str(arg) for arg in command)
    start = time.monotonic()
    buffers = [bytearray(), bytearray()]
    counts = [0, 0]
    limit = max_output_chars * 4

    def drain(pipe, index):
        try:
            while True:
                chunk = pipe.read(8192)
                if not chunk:
                    break
                counts[index] += len(chunk)
                remaining = limit - len(buffers[index])
                if remaining > 0:
                    buffers[index].extend(chunk[:remaining])
        finally:
            pipe.close()

    timed_out = False
    with tempfile.TemporaryFile() as input_file:
        input_file.write(stdin.encode("utf-8"))
        input_file.seek(0)
        try:
            process = subprocess.Popen(args, cwd=str(cwd), stdin=input_file,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       shell=False, env=_jdk_environment())
        except OSError as exc:
            return CommandResult(args, None, elapsed_seconds=time.monotonic() - start, error=str(exc))
        readers = [threading.Thread(target=drain, args=(pipe, index), daemon=True)
                   for index, pipe in enumerate((process.stdout, process.stderr))]
        for reader in readers:
            reader.start()
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            process.kill()
            process.wait()
        except BaseException:
            process.kill()
            process.wait()
            raise
        finally:
            for reader in readers:
                reader.join(timeout=1)
    decoded = [_decode(bytes(buffer)) for buffer in buffers]
    truncated = any(counts[i] > len(buffers[i]) or len(decoded[i]) > max_output_chars for i in range(2))
    unfinished = any(reader.is_alive() for reader in readers)
    return CommandResult(
        args, process.returncode, decoded[0][:max_output_chars], decoded[1][:max_output_chars],
        timed_out, time.monotonic() - start,
        "输出管道未关闭，可能有继承管道的后代进程。" if unfinished else "", truncated,
    )


_DIAGNOSTIC = re.compile(r"^(.*\.java):(\d+):\s*(.*)$")


def summarize_diagnostics(stderr: str, source_dir: Optional[Path] = None,
                          max_lines: int = 16, max_chars: int = 4000) -> str:
    """Keep file/line/reason and symbol details; omit source/caret echoes."""
    root = str(Path(source_dir).resolve()) if source_dir else ""
    lines = []
    for raw in stderr.splitlines():
        line = raw.strip()
        match = _DIAGNOSTIC.match(line)
        if match:
            filename = match.group(1)
            if root:
                for prefix in (root + os.sep, root.replace("\\", "/") + "/"):
                    if filename.startswith(prefix):
                        filename = filename[len(prefix):]
                        break
            filename = filename.replace("\\", "/")
            lines.append("{}:{}: {}".format(filename, match.group(2), match.group(3)))
        elif re.match(r"(?:symbol|location|required|found|reason|符号|位置|需要|找到|原因)\s*:", line, re.I):
            lines.append(line)
    if not lines:
        lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    shortened = lines[:max_lines]
    if len(lines) > max_lines:
        shortened.append("... 更多诊断已省略")
    return "\n".join(shortened)[:max_chars]


_IDENT = r"(?:[^\W\d]|[$_])[\w$]*"
_MAIN = re.compile(
    r"\b(?P<mods>(?:(?:public|static|final|synchronized|strictfp)\s+)+)"
    r"void\s+main\s*\(\s*(?:final\s+)?(?:java\.lang\.)?String\s*"
    r"(?:(?:\[\s*\]|\.\.\.)\s*" + _IDENT + r"|" + _IDENT + r"\s*\[\s*\])\s*\)"
)


def find_main_classes(sources: Mapping[str, str]) -> List[str]:
    """Find conventional main methods on top-level classes (not in comments)."""
    names = []
    for source in sources.values():
        masked = mask_java_noncode(source)
        package = java_package(source)
        for declaration in java_types(source):
            if declaration.body_start < 0:
                continue
            end = declaration.body_end or len(source)
            for main in _MAIN.finditer(masked, declaration.body_start, end):
                modifiers = set(main.group("mods").split())
                before = masked[declaration.body_start:main.start()]
                if {"public", "static"}.issubset(modifiers) and before.count("{") - before.count("}") == 1:
                    name = (package + "." if package else "") + declaration.name
                    if name not in names:
                        names.append(name)
                    break
    return names


class JavaRunner:
    def __init__(self, javac_path: str = "javac", java_path: str = "java",
                 compile_timeout_seconds: float = 30, run_timeout_seconds: float = 5,
                 max_output_chars: int = 12000, max_diagnostic_lines: int = 16,
                 max_heap_mb: int = 256, release: Optional[int] = None,
                 auto_run_main: bool = True):
        for value in (compile_timeout_seconds, run_timeout_seconds):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise ValueError("编译/运行超时必须为正数")
        for value in (max_output_chars, max_diagnostic_lines, max_heap_mb):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError("输出上限、诊断行数和堆内存必须为正整数")
        if release is not None and (isinstance(release, bool) or not isinstance(release, int) or release < 8):
            raise ValueError("release 必须是 null 或不小于 8 的整数")
        if not isinstance(auto_run_main, bool):
            raise ValueError("auto_run_main 必须是布尔值")
        for path in (javac_path, java_path):
            if not isinstance(path, str) or not path.strip():
                raise ValueError("JDK 路径必须是非空字符串")
        self.javac_path = javac_path
        self.java_path = java_path
        self.compile_timeout = compile_timeout_seconds
        self.run_timeout = run_timeout_seconds
        self.max_output_chars = max_output_chars
        self.max_diagnostic_lines = max_diagnostic_lines
        self.max_heap_mb = max_heap_mb
        self.release = release
        self.auto_run_main = auto_run_main

    @classmethod
    def from_config(cls, config_path: Path) -> "JavaRunner":
        path = Path(config_path).resolve()
        config = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(config, dict) or not isinstance(config.get("java", {}), dict):
            raise ValueError("config.json 及其 java 字段必须是对象")
        options = dict(config.get("java", {}))
        # Resolve against the bundle on each launch, so moving the entire folder
        # to another drive never persists a build-machine or drive-letter path.
        bundled = path.parent / "runtime/jdk17"
        defaults = all(options.get(key, tool) == tool for key, tool in
                       (("javac_path", "javac"), ("java_path", "java")))
        if sys.platform == "win32" and bundled.exists() and defaults:
            for key, tool in (("javac_path", "javac"), ("java_path", "java")):
                executable = bundled / "bin" / (tool + ".exe")
                if not executable.is_file():
                    raise ValueError("随包 JDK 不完整，缺少 " + str(executable))
                options[key] = str(executable.resolve())
        # Explicit selections win as a pair; bare names otherwise use PATH.
        # Explicit relative paths resolve against
        # config.json, never against the task's source directory.
        for name in ("javac_path", "java_path"):
            value = options.get(name)
            if isinstance(value, str) and ("/" in value or "\\" in value) and not Path(value).is_absolute():
                options[name] = str((path.parent / value).resolve())
        return cls(**options)

    def _failure_message(self, result: CommandResult, root: Path) -> str:
        prefix = []
        if result.timed_out:
            prefix.append("进程超时，已终止直接启动的 JVM。")
        if result.error:
            prefix.append(result.error)
        summary = summarize_diagnostics(result.stderr or result.stdout, root, self.max_diagnostic_lines)
        if summary:
            prefix.append(summary)
        if result.output_truncated:
            prefix.append("输出已截断。")
        return "\n".join(prefix) or "进程返回码: {}".format(result.returncode)

    def compile_and_test(self, source_dir: Path, *, main_class: Optional[str] = None,
                         run_tests: Optional[bool] = None, stdin: str = "") -> ValidationResult:
        root = Path(source_dir).resolve()
        if not root.is_dir():
            raise ValueError("源码目录不存在: " + str(root))
        if main_class is not None and not re.fullmatch(_IDENT + r"(?:\." + _IDENT + r")*", main_class):
            raise ValueError("非法 Java 主类名: " + str(main_class))
        if run_tests is not None and not isinstance(run_tests, bool):
            raise ValueError("run_tests 必须是布尔值或 None")
        paths = sorted(root.rglob("*.java"))
        if not paths:
            raise ValueError("源码目录中没有 .java 文件: " + str(root))
        sources = {}
        for path in paths:
            try:
                path.resolve().relative_to(root)
            except ValueError:
                raise ValueError("源码路径越出任务目录: " + str(path)) from None
            sources[str(path.relative_to(root))] = path.read_text(encoding="utf-8-sig")
        try:
            javac = resolve_jdk_tool(self.javac_path)
        except (OSError, ValueError) as exc:
            result = CommandResult((self.javac_path,), None, error=str(exc))
            return ValidationResult(result, diagnostics=str(exc), tests_skipped=True, skip_reason="编译器不可用")
        with tempfile.TemporaryDirectory(prefix=".java-build-", dir=root) as build_dir:
            # Older Windows JDK launchers lose characters outside the active
            # code page in command-line arguments. Keep paths on the command
            # line relative and let javac read source names as UTF-8 instead.
            build_relative = Path(build_dir).relative_to(root).as_posix()
            source_list = Path(build_dir) / "sources.txt"
            quoted_sources = []
            for path in paths:
                name = "./" + path.relative_to(root).as_posix()
                for old, new in (("\\", "\\\\"), ('"', '\\"'), ("\n", "\\n"), ("\r", "\\r"), ("\t", "\\t"), ("\f", "\\f")):
                    name = name.replace(old, new)
                quoted_sources.append('"' + name + '"')
            source_list.write_text("\n".join(quoted_sources) + "\n", encoding="utf-8")
            command = [javac, "-J-Dfile.encoding=UTF-8", "-J-Duser.language=en", "-J-Duser.country=US",
                       "-encoding", "UTF-8", "-proc:none", "-implicit:none",
                       "-classpath", build_relative, "-sourcepath", build_relative, "-d", build_relative]
            if self.release is not None:
                command += ["--release", str(self.release)]
            command.append("@" + source_list.relative_to(root).as_posix())
            compilation = run_command(command, cwd=root, timeout=self.compile_timeout,
                                      max_output_chars=self.max_output_chars)
            result = ValidationResult(compilation)
            if not compilation.ok:
                result.diagnostics = self._failure_message(compilation, root)
                result.tests_skipped, result.skip_reason = True, "编译失败"
                return result
            should_run = self.auto_run_main if run_tests is None else run_tests
            if not should_run:
                result.tests_skipped, result.skip_reason = True, "调用方关闭运行验证"
                return result
            mains = [main_class] if main_class else find_main_classes(sources)
            if not mains:
                result.tests_skipped, result.skip_reason = True, "没有发现标准 main 入口，仅编译通过"
                return result
            try:
                java = resolve_jdk_tool(self.java_path)
            except (OSError, ValueError) as exc:
                result.runs[mains[0]] = CommandResult((self.java_path,), None, error=str(exc))
                result.diagnostics = str(exc)
                return result
            failures = []
            for name in mains:
                command = [java, "-ea", "-Xmx{}m".format(self.max_heap_mb),
                           "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-Dstderr.encoding=UTF-8",
                           "-Duser.language=en", "-Duser.country=US", "-cp", build_relative, name]
                execution = run_command(command, cwd=root, timeout=self.run_timeout,
                                        max_output_chars=self.max_output_chars, stdin=stdin)
                result.runs[name] = execution
                if not execution.ok:
                    failures.append(name + ":\n" + self._failure_message(execution, root))
            result.diagnostics = "\n\n".join(failures)
            return result
