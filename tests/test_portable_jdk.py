"""Portable JDK packaging and relocatable resolution, without a real model."""

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(1, str(PROJECT / "usb_dist"))
import bootstrap_jdk
import verify_bundle
from src.java_runner import JavaRunner
from test_packaging import pe_bytes


class PortableJDKTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="jdk 中文 ")
        self.root = Path(self.temp.name).resolve()
        self.bundle = self.root / "original drive" / "agent"
        self.archive = self.root / "jdk.zip"
        self.payload = {"bin/java.exe": pe_bytes(dll=False), "bin/javac.exe": pe_bytes(dll=False),
                        "bin/server/jvm.dll": pe_bytes(), "lib/modules": b"fixture modules",
                        "release": b'JAVA_VERSION="17.0.21.1"\n', "legal/java.base/LICENSE": b"fixture license"}

    def tearDown(self):
        self.temp.cleanup()

    def install(self, extra=None):
        payload = dict(self.payload, **(extra or {}))
        with zipfile.ZipFile(self.archive, "w") as archive:
            for name, content in payload.items():
                archive.writestr("jdk-17/" + name, content)
        with patch("bootstrap_jdk.SHA256", verify_bundle.sha256_file(self.archive)):
            return bootstrap_jdk.install_portable(self.archive, self.bundle)

    def config(self, java=None):
        self.bundle.mkdir(parents=True, exist_ok=True)
        path = self.bundle / "config.json"
        path.write_text(json.dumps({"java": java or {}}), encoding="utf-8")
        return path

    def test_installs_full_runtime_and_verifies_allowlisted_exes(self):
        self.install()
        result = verify_bundle.verify_jdk(self.bundle)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["executables"], ["bin/java.exe", "bin/javac.exe"])
        self.assertTrue(verify_bundle.scan_executables(self.bundle)["ok"])

    def test_relocation_works_without_path_or_java_home(self):
        self.install()
        self.config({"java_path": "java", "javac_path": "javac"})
        relocated = self.root / "another drive 中文" / "agent"
        relocated.parent.mkdir()
        self.bundle.rename(relocated)
        with patch("src.java_runner.sys.platform", "win32"), patch.dict("os.environ", {"PATH": "", "JAVA_HOME": "missing"}):
            runner = JavaRunner.from_config(relocated / "config.json")
        self.assertEqual(Path(runner.javac_path), relocated / "runtime/jdk17/bin/javac.exe")
        self.assertEqual(Path(runner.java_path), relocated / "runtime/jdk17/bin/java.exe")

    def test_linux_ignores_windows_runtime_and_custom_selection_wins(self):
        self.install()
        path = self.config()
        with patch("src.java_runner.sys.platform", "linux"):
            runner = JavaRunner.from_config(path)
        self.assertEqual((runner.java_path, runner.javac_path), ("java", "javac"))
        path = self.config({"java_path": "custom/java.exe", "javac_path": "custom/javac.exe"})
        with patch("src.java_runner.sys.platform", "win32"):
            runner = JavaRunner.from_config(path)
        self.assertEqual(Path(runner.java_path), self.bundle / "custom/java.exe")

    def test_partial_bundle_does_not_silently_use_system_jdk(self):
        self.install()
        (self.bundle / "runtime/jdk17/bin/javac.exe").unlink()
        with patch("src.java_runner.sys.platform", "win32"), self.assertRaisesRegex(ValueError, "不完整"):
            JavaRunner.from_config(self.config())
        self.assertFalse(verify_bundle.verify_jdk(self.bundle)["ok"])

    def test_tampered_or_unlisted_exe_is_rejected(self):
        self.install()
        extra = self.bundle / "runtime/jdk17/bin/unknown.exe"
        extra.write_bytes(pe_bytes(dll=False))
        self.assertFalse(verify_bundle.scan_executables(self.bundle)["ok"])
        extra.unlink()
        (self.bundle / "runtime/jdk17/bin/java.exe").write_bytes(b"tampered")
        self.assertFalse(verify_bundle.scan_executables(self.bundle)["ok"])

    def test_invalid_zip_hash_and_traversal_leave_destination_untouched(self):
        self.archive.write_bytes(b"bad archive")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            bootstrap_jdk.install_portable(self.archive, self.bundle)
        self.assertFalse((self.bundle / "runtime/jdk17").exists())
        with self.assertRaises(ValueError):
            self.install({"../../escape.exe": pe_bytes(dll=False)})
        self.assertFalse((self.bundle / "runtime/jdk17").exists())
        self.assertFalse((self.root / "escape.exe").exists())

    def test_wrong_architecture_rejected_before_install(self):
        with self.assertRaises(ValueError):
            self.install({"bin/java.exe": pe_bytes(machine=0x14c, dll=False)})
        self.assertFalse((self.bundle / "runtime/jdk17").exists())

    @unittest.skipUnless(sys.platform == "win32" and (PROJECT / "usb_dist/runtime/jdk17/bin/java.exe").is_file(),
                         "需要实际的 Windows 便携 JDK")
    def test_real_bundled_compiler_without_machine_java_configuration(self):
        runner = JavaRunner.from_config(PROJECT / "usb_dist/config.json")
        self.assertIn("runtime/jdk17", Path(runner.javac_path).as_posix())
        work = self.root / "java 中文"
        work.mkdir()
        (work / "Main.java").write_text('public class Main { public static void main(String[] a) { assert 2 + 2 == 4; System.out.println("便携 JDK OK"); } }', encoding="utf-8")
        with patch.dict("os.environ", {"PATH": "", "JAVA_HOME": "missing"}):
            result = runner.compile_and_test(work)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.runs["Main"].stdout.strip(), "便携 JDK OK")


if __name__ == "__main__":
    unittest.main(verbosity=2)
