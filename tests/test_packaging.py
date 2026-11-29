"""Offline synthetic wheels, manifests, download resumes and bootstrap tests."""

import base64
import contextlib
import csv
import hashlib
import io
import json
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(1, str(PROJECT / "usb_dist"))
import bootstrap_python
import build_libs
import download_models
import verify_bundle
import launch


def pe_bytes(machine=0x8664, dll=True):
    data = bytearray(512)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3c, 0x80)
    data[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<HH", data, 0x84, machine, 0)
    struct.pack_into("<HH", data, 0x94, 240, 0x2000 if dll else 2)
    struct.pack_into("<H", data, 0x98, 0x20b)
    return bytes(data)


def make_wheel(folder, *, tag="py3-none-win_amd64", requires=(), python=">=3.9", payload=None):
    prefix = "llama_cpp_python-1.0.dist-info"
    entries = {"llama_cpp/__init__.py": b"VERSION='test'\n",
               prefix + "/WHEEL": ("Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: " + tag + "\n").encode(),
               prefix + "/METADATA": ("Metadata-Version: 2.1\nName: llama-cpp-python\nVersion: 1.0\nRequires-Python: " + python + "\n" + "".join("Requires-Dist: " + item + "\n" for item in requires)).encode()}
    entries.update(payload or {})
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    for name, content in entries.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).decode().rstrip("=")
        writer.writerow((name, "sha256=" + digest, len(content)))
    writer.writerow((prefix + "/RECORD", "", ""))
    entries[prefix + "/RECORD"] = output.getvalue().encode()
    path = Path(folder) / ("llama_cpp_python-1.0-" + tag + ".whl")
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return path


class WheelTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.target = build_libs.target_info("3.11")

    def tearDown(self):
        self.temp.cleanup()

    def test_target_tags_and_requires_python(self):
        valid = make_wheel(self.root)
        self.assertEqual(build_libs.inspect_wheel(valid, self.target)["name"], "llama-cpp-python")
        for options in ({"tag": "cp310-cp310-win_amd64"}, {"tag": "py3-none-macosx_11_0_arm64"}, {"python": ">=3.12"}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                build_libs.inspect_wheel(make_wheel(self.root, **options), self.target)

    def test_reject_traversal_in_wheel(self):
        wheel = make_wheel(self.root, payload={"../escape.py": b"x"})
        with self.assertRaises(ValueError):
            build_libs.inspect_wheel(wheel, self.target)

    def test_record_catches_tampered_content(self):
        wheel = make_wheel(self.root)
        with zipfile.ZipFile(wheel) as archive:
            entries = {name: archive.read(name) for name in archive.namelist()}
        entries["llama_cpp/__init__.py"] = b"changed"
        with zipfile.ZipFile(wheel, "w") as archive:
            for name, content in entries.items():
                archive.writestr(name, content)
        with self.assertRaisesRegex(ValueError, "RECORD"):
            build_libs.inspect_wheel(wheel, self.target)

    def test_target_markers_use_windows_not_build_host(self):
        wheel = make_wheel(self.root, requires=['colorama>=0.4; sys_platform == "win32"'])
        root = build_libs.inspect_wheel(wheel, self.target)
        with self.assertRaisesRegex(ValueError, "colorama"):
            build_libs.check_dependencies([root], self.target)
        extra = {"name": "colorama", "version": "0.4.6", "requires_dist": []}
        self.assertTrue(build_libs.check_dependencies([root, extra], self.target)["ok"])
        mac = build_libs.target_info("3.11", "macosx_11_0_arm64")
        self.assertTrue(build_libs.check_dependencies([root], mac)["ok"])

    def test_missing_and_conflicting_dependencies(self):
        root = build_libs.inspect_wheel(make_wheel(self.root, requires=["numpy>=2"]), self.target)
        with self.assertRaises(ValueError):
            build_libs.check_dependencies([root, {"name": "numpy", "version": "1.0", "requires_dist": []}], self.target)
        with self.assertRaises(ValueError):
            build_libs.check_dependencies([root, root], self.target)

    def test_remove_executables_but_preserve_bin_dlls(self):
        (self.root / "bin").mkdir()
        (self.root / "bin/f2py").write_text("#!/python\n")
        (self.root / "bin/needed.dll").write_bytes(pe_bytes())
        (self.root / "tool.EXE").write_bytes(pe_bytes(dll=False))
        (self.root / "renamed.dat").write_bytes(pe_bytes(dll=False))
        removed = build_libs.remove_entrypoints(self.root)
        self.assertTrue((self.root / "bin/needed.dll").exists())
        self.assertEqual({item["path"] for item in removed}, {"bin/f2py", "tool.EXE", "renamed.dat"})

    def test_bad_wheel_does_not_replace_previous_libs(self):
        wheels = self.root / "wheels"
        wheels.mkdir()
        make_wheel(wheels, tag="cp310-cp310-win_amd64")
        output = self.root / "libs"
        output.mkdir()
        (output / "precious.py").write_text("keep")
        with self.assertRaises(ValueError):
            build_libs.install_wheels(wheels, output, self.target)
        self.assertEqual((output / "precious.py").read_text(), "keep")

    def test_native_dependency_graph_ignores_unused_cli_helper(self):
        native = [{"path": "llama_cpp/lib/llama.dll", "imports": ["ggml.dll", "MSVCP140.dll"]},
                  {"path": "llama_cpp/lib/ggml.dll", "imports": ["KERNEL32.dll"]},
                  {"path": "bin/unused.dll", "imports": ["unneeded-ssl.dll"]}]
        external, unused = verify_bundle.native_dependencies(native)
        self.assertEqual(external, ["KERNEL32.dll", "MSVCP140.dll"])
        self.assertEqual(unused, ["bin/unused.dll"])

    def test_offline_mode_does_not_download(self):
        fake = {"packages": [], "files": {}, "excluded": [], "external_dlls": []}
        with patch("build_libs.find_cpu_wheel", side_effect=AssertionError("network")), patch("build_libs.install_wheels", return_value=fake), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(build_libs.main(["--python-version", "3.11", "--offline"]), 0)


class IntegrityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.libs = self.root / "libs"
        self.libs.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def seal(self):
        return build_libs.seal_libraries(self.libs, build_libs.target_info("3.11"), [], {"ok": True}, [])

    def test_manifest_detects_missing_changed_and_unexpected_files(self):
        path = self.libs / "module.py"
        path.write_text("value = 1")
        self.seal()
        self.assertTrue(verify_bundle.verify_libs(self.libs)["ok"])
        path.write_text("value = 2")
        self.assertFalse(verify_bundle.verify_libs(self.libs)["ok"])
        path.unlink()
        self.assertFalse(verify_bundle.verify_libs(self.libs)["ok"])
        path.write_text("value = 1")
        (self.libs / "extra.py").write_text("x")
        self.assertFalse(verify_bundle.verify_libs(self.libs)["ok"])

    def test_windows_architecture_and_disguised_exe_rejected(self):
        for machine, dll in ((0x14c, True), (0x8664, False)):
            (self.libs / "native.dll").write_bytes(pe_bytes(machine, dll))
            with self.assertRaises(ValueError):
                self.seal()
            (self.libs / "manifest.json").unlink(missing_ok=True)

    def test_runtime_mismatch_does_not_pass(self):
        (self.libs / "module.py").write_text("x")
        self.seal()
        if sys.platform != "win32" or sys.version_info[:2] != (3, 11):
            self.assertFalse(verify_bundle.verify_libs(self.libs, check_runtime=True)["ok"])

    def test_only_authorized_python_exe_allowed(self):
        interpreter = self.root / "runtime/python311/python.exe"
        interpreter.parent.mkdir(parents=True)
        interpreter.write_bytes(pe_bytes(dll=False))
        self.assertTrue(verify_bundle.scan_executables(self.root)["ok"])
        (self.libs / "helper.exe").write_bytes(pe_bytes(dll=False))
        self.assertFalse(verify_bundle.scan_executables(self.root)["ok"])
        self.assertFalse(verify_bundle.verify_runtime(self.root)["ok"])

    def test_model_integrity(self):
        models = self.root / "models"
        models.mkdir()
        model = models / "test.gguf"
        model.write_bytes(b"GGUFtiny-test")
        spec = {"filename": model.name, "size": model.stat().st_size, "sha256": verify_bundle.sha256_file(model)}
        (models / "manifest.json").write_text(json.dumps({"models": {"fallback": spec}}))
        self.assertTrue(verify_bundle.verify_models(models, "fallback")["ok"])
        model.write_bytes(b"bad")
        self.assertFalse(verify_bundle.verify_models(models, "fallback")["ok"])

    def test_missing_manifests_are_errors(self):
        self.assertFalse(verify_bundle.verify_libs(self.libs)["ok"])
        self.assertFalse(verify_bundle.verify_models(self.root)["ok"])


class DownloadAndBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_resume_is_checked_before_final_promotion(self):
        target = self.root / "model.gguf"
        target.with_suffix(".gguf.part").write_bytes(b"GGUF")
        class Response(io.BytesIO):
            status = 206
            headers = {"Content-Range": "bytes 4-7/8"}
        with patch("download_models.urllib.request.urlopen", return_value=Response(b"data")), contextlib.redirect_stdout(io.StringIO()):
            download_models.download_verified("https://example.invalid/model", target, hashlib.sha256(b"GGUFdata").hexdigest(), 8)
        self.assertEqual(target.read_bytes(), b"GGUFdata")
        self.assertFalse(target.with_suffix(".gguf.part").exists())

    def test_wrong_download_hash_never_becomes_model(self):
        target = self.root / "model.gguf"
        class Response(io.BytesIO):
            status = 200
            headers = {}
        with patch("download_models.urllib.request.urlopen", return_value=Response(b"bad!")):
            with self.assertRaises(ValueError):
                download_models.download_verified("https://example.invalid/model", target, "0" * 64, 4)
        self.assertFalse(target.exists())

    def test_existing_verified_download_is_reused(self):
        target = self.root / "model.gguf"
        target.write_bytes(b"GGUF")
        with patch("download_models.urllib.request.urlopen", side_effect=AssertionError("network")), contextlib.redirect_stdout(io.StringIO()):
            download_models.download_verified("url", target, hashlib.sha256(b"GGUF").hexdigest(), 4)

    def test_bootstrap_strips_pythonw_and_configures_private_paths(self):
        archive = self.root / "python.zip"
        with zipfile.ZipFile(archive, "w") as out:
            for name in ("python.exe", "pythonw.exe", "python311.dll", "python311.zip", "python311._pth", "LICENSE.txt"):
                out.writestr(name, b"fixture")
        runtime = self.root / "bundle/runtime/python311"
        with patch("bootstrap_python.SHA256", verify_bundle.sha256_file(archive)):
            result = bootstrap_python.install_portable(archive, runtime)
        self.assertEqual(result["excluded"], ["pythonw.exe"])
        self.assertFalse((runtime / "pythonw.exe").exists())
        self.assertIn("..\\..\\libs", (runtime / "python311._pth").read_text())
        self.assertNotIn("import site", (runtime / "python311._pth").read_text())
        self.assertTrue(verify_bundle.verify_runtime(self.root / "bundle")["ok"])

    def test_bootstrap_refuses_unverified_zip(self):
        archive = self.root / "bad.zip"
        archive.write_bytes(b"bad")
        with self.assertRaises(ValueError):
            bootstrap_python.install_portable(archive, self.root / "runtime")

    def test_launcher_reads_unicode_interpreter_path_and_target_version(self):
        (self.root / "runtime").mkdir()
        selected = self.root / "中文路径" / "python.exe"
        (self.root / "runtime/python311.path").write_text(str(selected) + "\n", encoding="utf-8")
        self.assertEqual(launch.selected_interpreter(self.root), selected.resolve())
        (self.root / "libs").mkdir()
        (self.root / "libs/manifest.json").write_text('{"target":{"python_version":"3.12"}}')
        self.assertEqual(launch.required_version(self.root), (3, 12))


if __name__ == "__main__":
    unittest.main(verbosity=2)
