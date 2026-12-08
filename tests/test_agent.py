"""Model-free state-machine, inference-adapter and CLI regression tests."""

import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "usb_dist"))

from src import main as cli
from src.java_runner import CommandResult, JavaRunner, ValidationResult
from src.llm_engine import ContextWindowError, Generation, LLMEngine, ModelError
from src.main import OfflineJavaAgent, Task, load_config, read_sources
from src.prompts import build_messages, render_chatml


def fenced(name="A.java", code="public class A {}"):
    return "```java\n// File: " + name + "\n" + code + "\n```"


def compiled_only():
    return ValidationResult(CommandResult(("javac",), 0), tests_skipped=True, skip_reason="没有 main")


def passed():
    return ValidationResult(CommandResult(("javac",), 0), {"Client": CommandResult(("java",), 0, "OK\n")})


def compile_failure(message="A.java:2: error: cannot find symbol missing"):
    return ValidationResult(CommandResult(("javac",), 1, stderr=message), diagnostics=message, tests_skipped=True)


class ScriptedEngine:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []
        self.closed = False
        self.model_path = Path("models/fake.gguf")

    def generate(self, messages, *, on_token=None):
        self.calls.append(messages)
        value = next(self.responses)
        if isinstance(value, BaseException):
            raise value
        result = value if isinstance(value, Generation) else Generation(value)
        if on_token:
            on_token(result.text)
        return result

    def close(self):
        self.closed = True


class ScriptedRunner:
    def __init__(self, results):
        self.results = iter(results)
        self.calls = []

    def compile_and_test(self, folder, **options):
        files = {p.relative_to(folder).as_posix(): p.read_text(encoding="utf-8") for p in folder.rglob("*.java")}
        self.calls.append((files, options))
        return next(self.results)


class FakeLlama:
    def __init__(self, *, prompt_count=100, finish="stop", **kwargs):
        self.init_options = kwargs
        self.prompt_count = prompt_count
        self.finish = finish
        self.calls = []
        self.tokenizations = []
        self.closed = False
        self.stream_closed = False

    def tokenize(self, data, *, add_bos, special):
        self.tokenizations.append((data, add_bos, special))
        return list(range(self.prompt_count if b"<|im_start|>" in data else 8))

    def create_completion(self, **options):
        self.calls.append(options)
        try:
            yield {"choices": [{"text": "public class ", "finish_reason": None}]}
            yield {"choices": [{"text": "A {}", "finish_reason": None}]}
            yield {"choices": [{"text": "", "finish_reason": self.finish}]}
        finally:
            self.stream_closed = True

    def close(self):
        self.closed = True


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        (self.base / "models").mkdir()
        for name in ("primary.gguf", "small.gguf"):
            (self.base / "models" / name).write_bytes(b"GGUF-test-only-not-a-real-model")
        self.config = {"model_path": "models/primary.gguf", "fallback_model_path": "models/small.gguf"}
        self.models = []
        self.engines = []

    def tearDown(self):
        for engine in self.engines:
            engine.close()
        self.temp.cleanup()

    def make_engine(self, **fake_options):
        def factory(**kwargs):
            model = FakeLlama(**fake_options, **kwargs)
            self.models.append(model)
            return model
        engine = LLMEngine(self.base, self.config, llama_factory=factory)
        self.engines.append(engine)
        return engine

    def test_lazy_load_cpu_and_streamed_chunks(self):
        engine = self.make_engine()
        self.assertFalse(self.models)
        self.assertEqual(len(engine.list_models()), 2)
        tokens = []
        result = engine.generate([{"role": "user", "content": "实现 A"}], on_token=tokens.append)
        self.assertEqual(result.text, "public class A {}")
        self.assertEqual("".join(tokens), result.text)
        model = self.models[0]
        self.assertEqual(model.init_options["n_gpu_layers"], 0)
        self.assertFalse(model.init_options["offload_kqv"])
        self.assertFalse(model.init_options["op_offload"])
        self.assertEqual(model.init_options["split_mode"], 0)
        self.assertEqual(model.init_options["main_gpu"], -1)
        self.assertEqual(model.init_options["n_threads"], 4)
        self.assertEqual(model.init_options["n_ctx"], 4096)
        self.assertEqual(model.calls[0]["temperature"], 0.1)
        self.assertEqual(model.calls[0]["prompt"], list(range(100)))
        self.assertEqual(model.tokenizations[0][1:], (False, True))
        self.assertTrue(model.stream_closed)
        engine.generate([{"role": "user", "content": "再生成"}])
        self.assertEqual(len(self.models), 1)

    def test_switch_releases_old_before_lazy_reload(self):
        engine = self.make_engine()
        engine.generate([{"role": "user", "content": "A"}])
        engine.switch_model("fallback")
        self.assertTrue(self.models[0].closed)
        self.assertEqual(len(self.models), 1)
        self.assertEqual(engine.model_path.name, "small.gguf")
        engine.generate([{"role": "user", "content": "B"}])
        self.assertEqual(len(self.models), 2)
        self.assertIn("small.gguf", self.models[1].init_options["model_path"])

    def test_reject_invalid_model_without_unloading_current(self):
        engine = self.make_engine()
        engine.generate([{"role": "user", "content": "A"}])
        (self.base / "models/bad.gguf").write_bytes(b"html")
        for path in ("models/missing.gguf", "../outside.gguf", "https://host/model.gguf", "models/bad.gguf"):
            with self.subTest(path=path), self.assertRaises(ModelError):
                engine.switch_model(path)
        self.assertFalse(self.models[0].closed)

    def test_context_budget_is_exact_and_input_not_truncated(self):
        self.config.update(n_ctx=1024, max_tokens=700)
        engine = self.make_engine(prompt_count=400)
        result = engine.generate([{"role": "user", "content": "test"}])
        self.assertEqual(result.prompt_tokens, 400)
        self.assertEqual(self.models[0].calls[0]["max_tokens"], 616)
        self.models[0].prompt_count = 900
        with self.assertRaises(ContextWindowError):
            engine.generate([{"role": "user", "content": "test"}])
        self.assertEqual(len(self.models[0].calls), 1)

    def test_length_finish_and_stream_cleanup(self):
        engine = self.make_engine(finish="length")
        self.assertEqual(engine.generate([{"role": "user", "content": "test"}]).finish_reason, "length")
        def fail(_):
            raise RuntimeError("output failed")
        with self.assertRaises(ModelError):
            engine.generate([{"role": "user", "content": "test"}], on_token=fail)
        self.assertTrue(self.models[0].stream_closed)

    def test_native_dependencies_must_be_local(self):
        engine = LLMEngine(self.base, self.config)
        self.engines.append(engine)
        with patch("src.llm_engine.importlib.util.find_spec", return_value=SimpleNamespace(origin="/outside/llama_cpp/__init__.py")):
            with self.assertRaisesRegex(ModelError, "全局"):
                engine.generate([{"role": "user", "content": "test"}])

    def test_missing_model_does_not_import_native_library(self):
        (self.base / "models/primary.gguf").unlink()
        engine = self.make_engine()
        with self.assertRaisesRegex(ModelError, "不存在"):
            engine.generate([{"role": "user", "content": "test"}])
        self.assertEqual(self.models, [])

    def test_illegal_instruction_has_cpu_specific_repair_message(self):
        for message in ("Windows exception 0xc000001d", "WinError -1073741795"):
            with self.subTest(message=message):
                def factory(**kwargs):
                    raise OSError(message)
                engine = LLMEngine(self.base, self.config, llama_factory=factory)
                with self.assertRaisesRegex(ModelError, "CPU 非法指令"):
                    engine.generate([{"role": "user", "content": "test"}])

    def test_bad_inference_configuration(self):
        for options in ({"n_gpu_layers": 1}, {"n_ctx": 0}, {"n_threads": True}, {"temperature": float("nan")}, {"max_tokens": 4096}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                LLMEngine(self.base, dict(self.config, **options))


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def run_agent(self, task, responses, validations, **options):
        engine = ScriptedEngine(responses)
        runner = ScriptedRunner(validations)
        agent = OfflineJavaAgent(engine, runner, self.root, **options)
        result = agent.run(task)
        self.assertEqual(json.loads((result.task_dir / "result.json").read_text(encoding="utf-8"))["status"], result.status)
        return result, engine, runner

    def test_generate_compiled_only_and_audit_files(self):
        result, engine, runner = self.run_agent(Task("generate", "实现 A"), [fenced()], [compiled_only()])
        self.assertEqual(result.status, "compiled_only")
        self.assertEqual(result.generation_count, 1)
        self.assertEqual(result.repairs_used, 0)
        self.assertIn("public class A", (result.output_dir / "A.java").read_text(encoding="utf-8"))
        self.assertTrue((result.task_dir / "attempts/00/messages.json").exists())
        self.assertTrue((result.task_dir / "attempts/00/response.txt").exists())

    def test_fill_repair_uses_error_and_preserves_readonly_test(self):
        task = Task("fill", "补全", {"A.java": "public class A { /* TODO */ }"}, {"Client.java": "class Client {}"})
        result, engine, runner = self.run_agent(task, [fenced(code="public class A { broken }"), fenced()], [compile_failure(), passed()])
        self.assertTrue(result.ok)
        self.assertEqual(result.repairs_used, 1)
        self.assertIn("cannot find symbol missing", engine.calls[1][1]["content"])
        self.assertIn("补全", engine.calls[1][1]["content"])
        self.assertEqual((result.task_dir / "input/sources/A.java").read_text(encoding="utf-8"), task.sources["A.java"])
        self.assertEqual((result.output_dir / "Client.java").read_text(encoding="utf-8"), task.tests["Client.java"])
        self.assertTrue(all(files["Client.java"] == task.tests["Client.java"] for files, _ in runner.calls))

    def test_repair_mode_compiles_original_before_generation(self):
        task = Task("repair", sources={"A.java": "public class A { broken }"})
        result, engine, runner = self.run_agent(task, [fenced()], [compile_failure("A.java:1: baseline error"), passed()])
        self.assertTrue(result.ok)
        self.assertEqual(len(runner.calls), 2)
        self.assertIn("baseline error", engine.calls[0][1]["content"])
        self.assertEqual(result.states[:2], ["READ", "BASELINE"])

    def test_repair_already_valid_does_not_load_model(self):
        task = Task("repair", sources={"A.java": "public class A {}"})
        result, engine, runner = self.run_agent(task, [], [compiled_only()])
        self.assertTrue(result.ok)
        self.assertEqual(result.generation_count, 0)
        self.assertFalse(engine.calls)

    def test_manual_error_still_triggers_repair_after_passing_baseline(self):
        task = Task("repair", sources={"A.java": "public class A {}"}, initial_errors="返回值不符合需求")
        result, engine, _ = self.run_agent(task, [fenced()], [compiled_only(), passed()])
        self.assertTrue(result.ok)
        self.assertIn("返回值不符合需求", engine.calls[0][1]["content"])

    def test_exactly_four_repairs_then_stop_without_output(self):
        result, engine, runner = self.run_agent(Task("generate", "实现 A"), [fenced()] * 5, [compile_failure()] * 5)
        self.assertFalse(result.ok)
        self.assertEqual(result.status, "failed")
        self.assertEqual(len(engine.calls), 5)
        self.assertEqual(len(runner.calls), 5)
        self.assertEqual(result.repairs_used, 4)
        self.assertIsNone(result.output_dir)
        self.assertFalse((result.task_dir / "output").exists())

    def test_zero_repairs_means_one_generation(self):
        result, engine, _ = self.run_agent(Task("generate", "实现 A"), [fenced()], [compile_failure()], max_retries=0)
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.repairs_used, 0)
        self.assertEqual(len(engine.calls), 1)

    def test_invalid_extraction_and_test_rewrite_consume_repair_budget(self):
        task = Task("fill", "补全", {"A.java": "public class A {}"}, {"Client.java": "class Client {}"})
        responses = ["```java\npublic class A {", fenced("Client.java", "class Client { int hacked; }"), fenced("../A.java"), fenced()]
        result, engine, runner = self.run_agent(task, responses, [passed()])
        self.assertTrue(result.ok)
        self.assertEqual(result.repairs_used, 3)
        self.assertEqual(len(runner.calls), 1)
        self.assertIn("禁止改写人工测试", engine.calls[2][1]["content"])

    def test_format_error_repairs_without_compiling(self):
        result, engine, runner = self.run_agent(Task("generate", "实现 A"), ["只有解释", fenced()], [compiled_only()])
        self.assertTrue(result.ok)
        self.assertEqual(len(runner.calls), 1)
        self.assertIn("无法推断文件名", engine.calls[1][1]["content"])

    def test_fill_cannot_rename_or_add_files(self):
        task = Task("fill", sources={"A.java": "public class A {}"})
        result, engine, _ = self.run_agent(task, [fenced("B.java", "public class B {}"), fenced()], [passed()])
        self.assertTrue(result.ok)
        self.assertIn("禁止新增/重命名", engine.calls[1][1]["content"])

    def test_partial_multifile_repair_keeps_other_files(self):
        initial = fenced() + "\n" + fenced("B.java", "public class B {}")
        result, _, runner = self.run_agent(Task("generate", "实现 A 和 B"), [initial, fenced()], [compile_failure(), passed()])
        self.assertTrue(result.ok)
        self.assertEqual(set(runner.calls[1][0]), {"A.java", "B.java"})

    def test_runtime_timeout_and_assertion_failure_are_repair_feedback(self):
        for run in (CommandResult(("java",), 1, stderr="AssertionError"), CommandResult(("java",), -9, timed_out=True)):
            with self.subTest(run=run):
                failure = ValidationResult(CommandResult(("javac",), 0), {"Client": run}, diagnostics="runtime failure")
                result, engine, _ = self.run_agent(Task("generate", "实现 A"), [fenced(), fenced()], [failure, passed()])
                self.assertTrue(result.ok)
                self.assertIn("runtime failure", engine.calls[1][1]["content"])

    def test_model_or_infrastructure_errors_stop_without_four_retries(self):
        result, engine, _ = self.run_agent(Task("generate", "实现 A"), [ModelError("missing DLL")], [])
        self.assertEqual(result.status, "error")
        self.assertEqual(len(engine.calls), 1)
        infrastructure = ValidationResult(CommandResult(("javac",), None, error="not installed"), diagnostics="not installed")
        result, engine, _ = self.run_agent(Task("generate", "实现 A"), [fenced()], [infrastructure])
        self.assertEqual(result.status, "error")
        self.assertEqual(len(engine.calls), 1)

    def test_truncated_generation_is_not_accepted_as_complete(self):
        result, engine, runner = self.run_agent(Task("generate", "实现 A"), [Generation(fenced(), "length"), fenced()], [passed()])
        self.assertTrue(result.ok)
        self.assertEqual(len(runner.calls), 1)
        self.assertIn("token 上限", engine.calls[1][1]["content"])

    def test_interrupt_is_recorded(self):
        result, _, _ = self.run_agent(Task("generate", "实现 A"), [KeyboardInterrupt()], [])
        self.assertEqual(result.status, "cancelled")
        self.assertFalse(result.ok)

    def test_invalid_task_and_retry_config_rejected_before_work(self):
        for retries in (5, -1, True):
            with self.subTest(retries=retries), self.assertRaises(ValueError):
                OfflineJavaAgent(None, None, self.root, max_retries=retries)
        agent = OfflineJavaAgent(None, None, self.root)
        for task in (Task("fill"), Task("generate"), Task("fill", sources={"A.java": "a"}, tests={"A.java": "b"})):
            with self.subTest(task=task), self.assertRaises(ValueError):
                agent.run(task)
        self.assertFalse(list(self.root.iterdir()))


class PromptAndCliTests(unittest.TestCase):
    def test_prompt_is_stateless_and_contains_constraints(self):
        messages = build_messages("fill", "余额不能为负", {"A.java": "class A {}"}, {"Client.java": "class Client {}"}, diagnostics="error", repair_round=4)
        self.assertEqual(len(messages), 2)
        self.assertIn("只读", messages[1]["content"])
        self.assertIn("余额不能为负", messages[1]["content"])
        self.assertIn("轮次 4", messages[1]["content"])
        rendered = render_chatml(messages)
        self.assertTrue(rendered.endswith("<|im_start|>assistant\n"))
        self.assertEqual(rendered.count("<|im_start|>"), 3)

    def test_config_rejects_more_than_four_repairs(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text('{"max_retries": 5}')
            with self.assertRaises(ValueError):
                load_config(path)

    def test_read_sources_package_and_original_untouched(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "A.java"
            source = "package school; public class A {}"
            path.write_text(source)
            self.assertEqual(read_sources(["A.java"], Path(folder)), {"school/A.java": source})
            self.assertEqual(path.read_text(encoding="utf-8"), source)

    def test_cli_generate_with_injected_engine_and_runner(self):
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "config.json"
            config.write_text('{"workspace_dir":"work"}')
            engine, runner = ScriptedEngine([fenced()]), ScriptedRunner([compiled_only()])
            with patch("src.main.LLMEngine", return_value=engine), patch("src.main.JavaRunner.from_config", return_value=runner), contextlib.redirect_stdout(io.StringIO()) as output:
                code = cli.main(["--config", str(config), "--mode", "generate", "--prompt", "实现 A", "--quiet", "--no-run"])
            self.assertEqual(code, 0)
            self.assertIn("compiled_only", output.getvalue())
            self.assertTrue(engine.closed)
            self.assertFalse(runner.calls[0][1]["run_tests"])

    def test_menu_exit_and_model_switch(self):
        engine = ScriptedEngine([])
        engine.list_models = lambda: [Path("models/fake.gguf")]
        selected = []
        engine.switch_model = lambda choice: selected.append(choice) or Path(choice)
        with patch("src.main.LLMEngine", return_value=engine), patch("builtins.input", side_effect=["4", "1", "0"]), contextlib.redirect_stdout(io.StringIO()):
            code = cli.main([])
        self.assertEqual(code, 0)
        self.assertTrue(engine.closed)
        self.assertEqual([Path(value).as_posix() for value in selected], ["models/fake.gguf"])

    def test_isolated_help_and_model_listing_need_no_dependencies(self):
        for option in ("--help", "--list-models"):
            result = subprocess.run([sys.executable, "-I", "-S", str(PROJECT / "usb_dist/src/main.py"), option], capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))


@unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "需要预装 JDK")
class AgentJdkIntegrationTests(unittest.TestCase):
    def test_bank_fill_with_real_compiler_and_mock_model(self):
        fixture = PROJECT / "test_cases/case1_bank_account"
        bank = (fixture / "BankAccount.java").read_text(encoding="utf-8")
        client = (fixture / "Client.java").read_text(encoding="utf-8")
        marker = "// MISSING_PART: 拒绝非正数金额，并增加余额。"
        bad = bank.replace(marker, "balance += missing;")
        good = bank.replace(marker, "if (amount <= 0) throw new IllegalArgumentException(); balance += amount;")
        engine = ScriptedEngine([fenced("BankAccount.java", bad), fenced("BankAccount.java", good)])
        with tempfile.TemporaryDirectory(prefix="闭环 中文 ") as folder:
            agent = OfflineJavaAgent(engine, JavaRunner(), Path(folder))
            result = agent.run(Task("fill", "补全存款逻辑", {"BankAccount.java": bank}, {"Client.java": client}))
            self.assertTrue(result.ok, result.diagnostics)
            self.assertEqual(result.repairs_used, 1)
            self.assertIn("missing", engine.calls[1][1]["content"])
            self.assertEqual(result.validation.runs["Client"].stdout.strip(), "银行测试通过")
            self.assertEqual((result.output_dir / "Client.java").read_text(encoding="utf-8"), client)
        self.assertEqual((fixture / "BankAccount.java").read_text(encoding="utf-8"), bank)

    def test_oop_generation_and_repair_modes_with_real_jdk(self):
        from test_core import OOP_OUTPUT
        with tempfile.TemporaryDirectory() as folder:
            agent = OfflineJavaAgent(ScriptedEngine([OOP_OUTPUT]), JavaRunner(), Path(folder))
            result = agent.run(Task("generate", "实现 Animal、Lion、Fish 和 Swimmer"))
            self.assertTrue(result.ok, result.diagnostics)
            self.assertEqual(result.validation.runs["Lion"].stdout.strip(), "OOP OK")
            engine = ScriptedEngine([fenced("Main.java", 'public class Main { public static void main(String[] a) { assert 2 + 2 == 4; } }')])
            agent = OfflineJavaAgent(engine, JavaRunner(), Path(folder))
            result = agent.run(Task("repair", sources={"Main.java": "public class Main { broken }"}))
            self.assertTrue(result.ok, result.diagnostics)
            self.assertIn("error:", engine.calls[0][1]["content"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
