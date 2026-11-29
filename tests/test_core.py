"""Run with: python -m unittest discover -s tests -v

Extractor tests need only Python; integration tests use the preinstalled JDK.
No model or llama_cpp import is required.
"""

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "usb_dist"))

from check_env import probe_llama
from src.extractor import ExtractionError, extract_java_files, write_files
from src.java_runner import JavaRunner, find_main_classes, summarize_diagnostics


OOP_OUTPUT = """生成以下四个文件：
```java // File: Animal.java
public abstract class Animal {
    public abstract String speak();
}
```
```java
// File: Swimmer.java
public interface Swimmer {
    String swim();
}
```
```java
// File: Lion.java
public class Lion extends Animal {
    public String speak() { return "roar"; }
    public static void main(String[] args) {
        Animal lion = new Lion();
        Animal fish = new Fish();
        assert lion.speak().equals("roar");
        assert fish.speak().equals("blub");
        assert ((Swimmer) fish).swim().equals("swim");
        System.out.println("OOP OK");
    }
}
```
```java
// File: Fish.java
public class Fish extends Animal implements Swimmer {
    public String speak() { return "blub"; }
    public String swim() { return "swim"; }
}
```
"""


class ExtractorTests(unittest.TestCase):
    def test_named_multifile_blocks(self):
        files = extract_java_files(OOP_OUTPUT)
        self.assertEqual(set(files), {"Animal.java", "Swimmer.java", "Lion.java", "Fish.java"})
        self.assertIn("implements Swimmer", files["Fish.java"])

    def test_multiple_markers_in_one_block(self):
        files = extract_java_files("```java\n// File: A.java\npublic class A {}\n"
                                   "// File: B.java\npublic interface B {}\n```")
        self.assertEqual(list(files), ["A.java", "B.java"])

    def test_inference_abstract_interface_package_and_enum(self):
        cases = [
            ("package school.bank; public abstract class Account {}", "school/bank/Account.java"),
            ("public interface Swimmer {}", "Swimmer.java"),
            ("class Helper {}", "Helper.java"),
            ("public enum Color { RED }", "Color.java"),
            ("public record Point(int x, int y) {}", "Point.java"),
            ("public class Outer { public static class Inner {} }", "Outer.java"),
            ("public class 账户 {}", "账户.java"),
        ]
        for code, name in cases:
            with self.subTest(name=name):
                self.assertEqual(list(extract_java_files("```java\n" + code + "\n```")), [name])

    def test_comment_and_string_do_not_name_file(self):
        code = ('// public class Fake {}\n/* public interface AlsoFake {} */\n'
                'public class Real { String s = "public class Wrong {}"; }')
        self.assertEqual(list(extract_java_files(code)), ["Real.java"])

    def test_file_marker_inside_block_comment_is_ignored(self):
        source = "/* example:\n// File: Fake.java\n*/\npublic class Real {}"
        self.assertEqual(list(extract_java_files(source)), ["Real.java"])

    def test_incomplete_trailing_file_or_fence_is_not_discarded(self):
        for output in (
            "// File: A.java\nclass A {}\n// File: B.java\n",
            "```java\nclass A {}\n```\n```java\nclass B {}",
        ):
            with self.subTest(output=output), self.assertRaises(ExtractionError):
                extract_java_files(output)

    def test_unfenced_prose_cleanup_keeps_imports(self):
        files = extract_java_files("下面是完整代码：\nimport java.util.List;\npublic class Main {}\n解释：程序已完成。")
        self.assertTrue(files["Main.java"].startswith("import java.util.List;"))
        self.assertNotIn("解释", files["Main.java"])

    def test_raw_markers_and_default_filename(self):
        self.assertEqual(set(extract_java_files("// File: A.java\nclass A {}\n// File: B.java\nclass B {}")),
                         {"A.java", "B.java"})
        self.assertEqual(list(extract_java_files("return 42;", default_filename="Main.java")), ["Main.java"])

    def test_duplicate_mismatch_and_ambiguous_types_rejected(self):
        for output in (
            "```java // File: A.java\npublic class B {}\n```",
            "```java\npublic class A {}\npublic class B {}\n```",
            "```java // File: A.java\nclass A {}\n```\n```java // File: a.java\nclass a {}\n```",
        ):
            with self.subTest(output=output), self.assertRaises(ExtractionError):
                extract_java_files(output)

    def test_invalid_paths_rejected(self):
        for name in ("../A.java", "/A.java", "C:\\A.java", "a/../../A.java", "CON.java", "LPT1.java", "COM¹.java",
                     "a//A.java", "A.py", "a/A.java:evil", "A.java.", "\\\\server\\A.java"):
            with self.subTest(name=name), self.assertRaises(ExtractionError):
                extract_java_files("```java // File: " + name + "\nclass A {}\n```")

    def test_empty_unclosed_nonjava_and_file_limit(self):
        for output in ("", "只有说明，没有代码", "```java\nclass A {}", "```python\nprint(1)\n```"):
            with self.subTest(output=output), self.assertRaises(ExtractionError):
                extract_java_files(output)
        with self.assertRaises(ExtractionError):
            extract_java_files(OOP_OUTPUT, max_files=3)

    def test_write_preflight_and_explicit_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with self.assertRaises(ExtractionError):
                write_files({"A.java": "class A {}", "../B.java": "class B {}"}, root)
            self.assertFalse((root / "A.java").exists())
            write_files({"A.java": "class A {}"}, root)
            with self.assertRaises(FileExistsError):
                write_files({"A.java": "changed"}, root)
            self.assertEqual((root / "A.java").read_text(encoding="utf-8"), "class A {}")
            write_files({"A.java": "class A { /* 中文 */ }\n"}, root, overwrite=True)
            self.assertIn("中文", (root / "A.java").read_text(encoding="utf-8"))

    def test_symlink_cannot_escape(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "task"
            outside = Path(folder) / "outside"
            root.mkdir()
            outside.mkdir()
            try:
                (root / "escape").symlink_to(outside, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("此主机不允许创建测试用符号链接")
            with self.assertRaises(ExtractionError):
                write_files({"escape/A.java": "class A {}"}, root)
            self.assertFalse((outside / "A.java").exists())


class RunnerUnitTests(unittest.TestCase):
    def test_main_discovery_ignores_comments_strings_and_nested_types(self):
        source = '''package school;
        public class Outer {
            // public static void main(String[] args) {}
            String s = "public static void main(String[] args) {}";
            static class Inner { public static void main(String[] args) {} }
        }
        class Actual { static public void main(final java.lang.String... args) {} }
        class ArrayAfterName { public static void main(String args[]) {} }
        class NotPublic { static void main(String[] args) {} }
        '''
        self.assertEqual(find_main_classes({"Outer.java": source}), ["school.Actual", "school.ArrayAfterName"])

    def test_compiler_diagnostic_summary(self):
        root = Path(tempfile.gettempdir()).resolve()
        error = str(root / "BankAccount.java") + ":7: error: cannot find symbol\n"
        error += "    balance += missing;\n               ^\n  symbol: variable missing\n  location: class BankAccount\n1 error"
        summary = summarize_diagnostics(error, root)
        self.assertIn("BankAccount.java:7: error: cannot find symbol", summary)
        self.assertIn("symbol: variable missing", summary)
        self.assertNotIn("balance +=", summary)
        self.assertNotIn("^", summary)

    def test_config_defaults_and_invalid_options(self):
        runner = JavaRunner.from_config(PROJECT / "usb_dist/config.json")
        self.assertEqual(runner.run_timeout, 5)
        config = json.loads((PROJECT / "usb_dist/config.json").read_text(encoding="utf-8"))
        self.assertEqual(config["max_retries"], 4)
        for options in ({"run_timeout_seconds": 0}, {"compile_timeout_seconds": float("nan")},
                        {"max_heap_mb": -1}, {"auto_run_main": "yes"}, {"release": True}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                JavaRunner(**options)

    def test_missing_compiler_is_actionable(self):
        with tempfile.TemporaryDirectory() as folder:
            write_files({"A.java": "class A {}"}, Path(folder))
            with patch("src.java_runner.shutil.which", return_value=None):
                result = JavaRunner(javac_path="missing-javac").compile_and_test(Path(folder))
            self.assertFalse(result.ok)
            self.assertIsNone(result.compilation.returncode)
            self.assertIn("找不到", result.diagnostics)
            self.assertFalse(result.runs)

    def test_missing_local_llama_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            ok, detail = probe_llama(Path(folder), timeout=3)
        self.assertFalse(ok)
        self.assertIn("导入失败", detail)


@unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "需要白名单内预装的 javac 和 java")
class JavaIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="java agent 中文 ")
        self.root = Path(self.temp.name)
        self.runner = JavaRunner()

    def tearDown(self):
        self.temp.cleanup()

    def test_bank_compiler_feedback_then_repair(self):
        fixture = PROJECT / "test_cases/case1_bank_account"
        bank = (fixture / "BankAccount.java").read_text(encoding="utf-8")
        client = (fixture / "Client.java").read_text(encoding="utf-8")
        placeholder = "// MISSING_PART: 拒绝非正数金额，并增加余额。"
        broken = bank.replace(placeholder, "balance += unknownAmount;")
        write_files(extract_java_files("```java\n" + broken + "\n```"), self.root)
        write_files({"Client.java": client}, self.root)
        failed = self.runner.compile_and_test(self.root)
        self.assertFalse(failed.ok)
        self.assertFalse(failed.compilation.ok)
        self.assertIn("BankAccount.java:", failed.diagnostics)
        self.assertIn("unknownAmount", failed.diagnostics)
        self.assertEqual(failed.runs, {})

        repaired = bank.replace(placeholder, 'if (amount <= 0) { throw new IllegalArgumentException("金额必须为正数"); }\n        balance += amount;')
        write_files(extract_java_files("```java\n" + repaired + "\n```"), self.root, overwrite=True)
        passed = self.runner.compile_and_test(self.root)
        self.assertTrue(passed.ok, passed.diagnostics)
        self.assertEqual(passed.runs["Client"].stdout.strip(), "银行测试通过")
        self.assertEqual((self.root / "Client.java").read_text(encoding="utf-8"), client)
        self.assertFalse(list(self.root.rglob("*.class")))

    def test_compilation_pass_does_not_hide_assertion_failure(self):
        fixture = PROJECT / "test_cases/case1_bank_account"
        write_files({p.name: p.read_text(encoding="utf-8") for p in fixture.glob("*.java")}, self.root)
        result = self.runner.compile_and_test(self.root)
        self.assertTrue(result.compilation.ok, result.diagnostics)
        self.assertFalse(result.ok)
        self.assertIn("AssertionError", result.diagnostics)

    def test_four_file_oop(self):
        write_files(extract_java_files(OOP_OUTPUT), self.root)
        result = self.runner.compile_and_test(self.root)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.runs["Lion"].stdout.strip(), "OOP OK")

    def test_unicode_source_names_in_quoted_argument_file(self):
        # Source names travel through the UTF-8 argfile, not the Windows
        # launcher's ANSI command line. The entry point stays portable ASCII.
        folder = self.root / "题目 #1's files"
        folder.mkdir()
        write_files({"账户.java": "public class 账户 { static int balance = 7; }",
                     "Client.java": 'public class Client { public static void main(String[] args) { assert 账户.balance == 7; System.out.println("OK"); } }'}, folder)
        result = self.runner.compile_and_test(self.root, main_class="Client")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.runs["Client"].stdout.strip(), "OK")

    def test_package_stdin_and_multiple_mains(self):
        output = '''```java
package lesson;
public class Main {
    public static void main(String[] args) {
        java.util.Scanner in = new java.util.Scanner(System.in, "UTF-8");
        System.out.println("收到:" + in.nextLine());
    }
}
```
```java
package lesson;
public class Second { public static void main(String... args) { System.out.println("SECOND"); } }
```'''
        write_files(extract_java_files(output), self.root)
        result = self.runner.compile_and_test(self.root, stdin="你好\n")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(set(result.runs), {"lesson.Main", "lesson.Second"})
        self.assertEqual(result.runs["lesson.Main"].stdout.strip(), "收到:你好")

    def test_no_main_and_disabled_execution_are_explicit(self):
        write_files({"Library.java": "public class Library {}"}, self.root)
        result = self.runner.compile_and_test(self.root)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertTrue(result.tests_skipped)
        self.assertIn("没有发现", result.skip_reason)
        write_files({"Main.java": 'public class Main { public static void main(String[] a) { throw new RuntimeException("must not run"); } }'}, self.root)
        result = self.runner.compile_and_test(self.root, run_tests=False)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertTrue(result.tests_skipped)
        self.assertFalse(result.runs)

    def test_compile_failure_never_runs_stale_class(self):
        write_files({"Main.java": 'public class Main { public static void main(String[] a) { System.out.println("old"); } }'}, self.root)
        self.assertTrue(self.runner.compile_and_test(self.root).ok)
        write_files({"Main.java": "public class Main { broken syntax }"}, self.root, overwrite=True)
        result = self.runner.compile_and_test(self.root)
        self.assertFalse(result.ok)
        self.assertFalse(result.runs)
        self.assertFalse(list(self.root.glob(".java-build-*")))

    def test_infinite_loop_is_killed(self):
        write_files({"Loop.java": 'public class Loop { public static void main(String[] a) { System.out.println("started"); while (true) {} } }'}, self.root)
        result = JavaRunner(run_timeout_seconds=0.5).compile_and_test(self.root)
        self.assertTrue(result.compilation.ok, result.diagnostics)
        self.assertFalse(result.ok)
        self.assertTrue(result.runs["Loop"].timed_out)
        self.assertIn("超时", result.diagnostics)

    def test_output_capture_is_bounded_for_both_streams(self):
        write_files({"Noisy.java": 'public class Noisy { public static void main(String[] a) { for (int i=0; i<10000; i++) { System.out.print("abc"); System.err.print("xyz"); } } }'}, self.root)
        result = JavaRunner(max_output_chars=256).compile_and_test(self.root, main_class="Noisy")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertTrue(result.runs["Noisy"].output_truncated)
        self.assertEqual(len(result.runs["Noisy"].stdout), 256)
        self.assertEqual(len(result.runs["Noisy"].stderr), 256)

    def test_explicit_main_runs_only_requested_test(self):
        write_files({"A.java": 'class A { public static void main(String[] a) { System.out.println("A"); } }',
                     "B.java": 'class B { public static void main(String[] a) { throw new RuntimeException("B must not run"); } }'}, self.root)
        result = self.runner.compile_and_test(self.root, main_class="A")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(list(result.runs), ["A"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
