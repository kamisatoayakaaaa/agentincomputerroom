import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from support_kit import repair


class RepairTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve() / "桌面 with spaces"
        self.root.mkdir()
        self.kit = self.root / "python311-support"
        self.kit.mkdir()
        self.agent = self.root / "agentincomputerroom-0.5.0"
        self.agent.mkdir()
        for name in ("launch.py", "web_server.py"):
            (self.agent / name).write_text("original")
        repair.write_json(self.agent / "config.json", {"fallback_model_path": "models/test.gguf"})
        for name, data in {"models/test.gguf": b"GGUF-test", "runtime/jdk17/keep": b"jdk",
                           "workspace/chat.json": b"chat", "libs/old.dll": b"old",
                           "runtime/python311/python.exe": b"old python", "src/llm_engine.py": b"old source"}.items():
            p = self.agent / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        self.payload = {"runtime/python311/python.exe": b"new python",
                        "runtime/python311/python311.dll": b"new DLL",
                        "runtime/python311/python311._pth": b"python311.zip\n.\n../../libs\n../..\n",
                        "libs/manifest.json": b"{}", "libs/new.dll": b"AVX2",
                        "src/llm_engine.py": b"new source"}
        self.pack()

    def tearDown(self):
        self.temp.cleanup()

    def pack(self):
        import hashlib
        with zipfile.ZipFile(self.kit / "payload.zip", "w") as archive:
            for name, data in self.payload.items():
                archive.writestr(name, data)
        repair.write_json(self.kit / "kit-manifest.json", {
            "schema_version": 1, "files": {"payload.zip": repair.metadata(self.kit / "payload.zip")},
            "payload_files": {name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                              for name, data in self.payload.items()}})

    def test_relocated_install_preserves_user_data_and_updates_manifest(self):
        original = {name: (self.agent / name).read_bytes() for name in
                    ("config.json", "models/test.gguf", "runtime/jdk17/keep", "workspace/chat.json")}
        repair.write_json(self.agent / "DELIVERY-MANIFEST.json", {
            "files": {p.relative_to(self.agent).as_posix(): repair.metadata(p)
                      for p in self.agent.rglob("*") if p.is_file()}})
        self.assertEqual(repair.find_target(self.kit), self.agent)
        calls = []
        def probe(stage, model, kit):
            calls.append((stage, model, kit))
            self.assertEqual((self.agent / "libs/old.dll").read_bytes(), b"old")
            return {"ok": True}
        _, backup = repair.repair(self.kit, self.agent, probe_fn=probe)
        self.assertEqual(calls[0][1], self.agent / "models/test.gguf")
        self.assertTrue((backup / "libs/old.dll").is_file())
        self.assertFalse((self.agent / "libs/old.dll").exists())
        for name, data in original.items():
            self.assertEqual((self.agent / name).read_bytes(), data)
        manifest = repair.read_json(self.agent / "DELIVERY-MANIFEST.json")
        self.assertNotIn("libs/old.dll", manifest["files"])
        for name, value in manifest["files"].items():
            self.assertEqual(repair.metadata(self.agent / name), value)

    def test_failed_probe_leaves_existing_environment_intact(self):
        with self.assertRaisesRegex(RuntimeError, "illegal instruction"):
            repair.repair(self.kit, self.agent, probe_fn=lambda *a: (_ for _ in ()).throw(RuntimeError("illegal instruction")))
        self.assertEqual((self.agent / "libs/old.dll").read_bytes(), b"old")
        self.assertEqual((self.agent / "runtime/python311/python.exe").read_bytes(), b"old python")
        self.assertFalse(list(self.root.glob("*-backup-*")))

    def test_quick_install_does_not_require_or_test_model(self):
        (self.agent / "models/test.gguf").unlink()
        with patch.object(repair, "probe", side_effect=AssertionError("must not run model")):
            report, _ = repair.repair(self.kit, self.agent)
        self.assertTrue(report["probe"]["skipped"])
        self.assertIsNone(report["probe"]["ok"])
        self.assertEqual((self.agent / "libs/new.dll").read_bytes(), b"AVX2")

    def test_reject_tampered_payload_before_changes(self):
        with (self.kit / "payload.zip").open("ab") as stream:
            stream.write(b"tampered")
        with self.assertRaisesRegex(ValueError, "损坏"):
            repair.repair(self.kit, self.agent, probe_fn=lambda *a: self.fail("must not probe"))
        self.assertTrue((self.agent / "libs/old.dll").is_file())

    def test_reject_traversal_and_case_collisions(self):
        for name in ("../escape", "libs/../../escape", "libs/NEW.dll"):
            with self.subTest(name=name):
                self.payload[name] = b"bad"
                self.pack()
                with tempfile.TemporaryDirectory() as stage, self.assertRaises(ValueError):
                    repair.unpack(self.kit, Path(stage))
                del self.payload[name]

    def test_file_lock_rolls_back_previous_directory(self):
        stage = self.root / "staged"
        stage.mkdir()
        repair.unpack(self.kit, stage)
        rename = Path.rename
        def locked(path, target):
            if path == self.agent / "libs":
                raise PermissionError("open DLL")
            return rename(path, target)
        with patch.object(Path, "rename", locked), self.assertRaisesRegex(RuntimeError, "恢复"):
            repair.install(stage, self.agent, {"date": "test"})
        self.assertEqual((self.agent / "runtime/python311/python.exe").read_bytes(), b"old python")
        self.assertTrue((self.agent / "libs/old.dll").is_file())


if __name__ == "__main__":
    unittest.main()
