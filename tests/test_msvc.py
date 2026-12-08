import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bootstrap_msvc
from test_packaging import pe_bytes


class PrivateRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.extracted = self.root / "extracted"
        self.extracted.mkdir()
        self.expected = {}
        for name in bootstrap_msvc.DLLS:
            data = pe_bytes() + name.encode()
            (self.extracted / (name + "_amd64")).write_bytes(data)
            self.expected[name] = hashlib.sha256(data).hexdigest()
        self.license = self.root / "LICENSE.html"
        self.license.write_text("test license")
        self.output = self.root / "native"

    def tearDown(self):
        self.temp.cleanup()

    def test_validation_precedes_output_mutation(self):
        (self.extracted / "msvcp140.dll_amd64").write_bytes(b"wrong DLL")
        with patch.object(bootstrap_msvc, "DLLS", self.expected), self.assertRaises(ValueError):
            bootstrap_msvc.prepare(self.output, self.extracted, self.license)
        self.assertFalse(self.output.exists())

    def test_private_python_manifest_tracks_runtime_and_license(self):
        with patch.object(bootstrap_msvc, "DLLS", self.expected):
            bootstrap_msvc.prepare(self.output, self.extracted, self.license)
            bundle = self.root / "relocated 中文"
            python = bundle / "runtime/python311"
            python.mkdir(parents=True)
            (python / "manifest.json").write_text(json.dumps({"files": {}}))
            bootstrap_msvc.patch_python(bundle, self.output)
        manifest = json.loads((python / "manifest.json").read_text())
        self.assertEqual(manifest["msvc_runtime_update"]["version"], bootstrap_msvc.VERSION)
        for name, value in manifest["files"].items():
            self.assertEqual(hashlib.sha256((python / name).read_bytes()).hexdigest(), value["sha256"])
        self.assertFalse(list(python.glob("*.exe")))
        self.assertTrue((python / "MSVC-MICROSOFT-LICENSE.html").is_file())

    def test_unverified_installer_never_reaches_extractor(self):
        archive = self.root / "VC_redist.x64.exe"
        archive.write_bytes(b"not the pinned download")
        with patch("bootstrap_msvc.subprocess.run", side_effect=AssertionError("must not execute")), self.assertRaises(ValueError):
            bootstrap_msvc.extract_windows(archive, self.root)
