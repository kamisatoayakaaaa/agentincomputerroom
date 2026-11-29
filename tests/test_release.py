"""Source/release boundaries: no models, local history, or private paths in source ZIPs."""

import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from package_release import docker_starter_files, make_zip, runtime_files, source_files


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def write(self, name, content=b"fixture"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_source_allowlist_excludes_models_history_and_local_reports(self):
        for name in ("README.md", "usb_dist/web_server.py", "usb_dist/web/app.js", "tests/test_web.py",
                     "usb_dist/models/private.gguf", "usb_dist/libs/package.py", "usb_dist/runtime/python.exe",
                     "usb_dist/workspace/chat/private.json", "reports/private.log", ".build/token.txt",
                     "docs/__pycache__/x.pyc", "usb_dist/.DS_Store"):
            self.write(name)
        self.assertEqual(set(source_files(self.root)), {"README.md", "usb_dist/web_server.py", "usb_dist/web/app.js", "tests/test_web.py"})

    def test_runtime_model_selection_excludes_chats_and_interpreter_selection(self):
        for name in ("run.bat", "models/a.gguf", "libs/package.py", "workspace/chat/message.json",
                     "runtime/python311.path", "runtime/python311/python.exe", "models/b.gguf.part"):
            self.write(name)
        without = runtime_files(self.root)
        with_models = runtime_files(self.root, include_models=True)
        self.assertNotIn("models/a.gguf", without)
        self.assertIn("models/a.gguf", with_models)
        self.assertIn("runtime/python311/python.exe", without)
        for name in ("workspace/chat/message.json", "runtime/python311.path", "models/b.gguf.part"):
            self.assertNotIn(name, with_models)

    def test_zip_preserves_content_and_generates_digest(self):
        path = self.write("中文.java", "public class 示例 {}\n".encode())
        archive = self.root / "artifact.zip"
        metadata = make_zip(archive, {"中文.java":path}, "agent")
        self.assertEqual(len(metadata["sha256"]), 64)
        self.assertFalse(archive.with_suffix(".zip.part").exists())
        with zipfile.ZipFile(archive) as opened:
            self.assertEqual(opened.namelist(), ["agent/中文.java"])
            self.assertEqual(opened.read("agent/中文.java"), path.read_bytes())

    def test_binary_in_source_directory_is_rejected(self):
        self.write("usb_dist/web/tool.exe")
        with self.assertRaises(ValueError):
            source_files(self.root)

    def test_docker_starter_contains_only_bootstrap_and_docs(self):
        files = docker_starter_files(PROJECT)
        self.assertEqual(set(files), {"docker_bootstrap.py","run_docker.bat","config.json","VERSION","download_models.py","README.md"})
        archive = self.root / "starter.zip"
        make_zip(archive, files, "starter")
        with zipfile.ZipFile(archive) as opened:
            self.assertIn("starter/docker_bootstrap.py", opened.namelist())
            self.assertFalse(any(name.endswith((".exe",".gguf",".pyd")) for name in opened.namelist()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
