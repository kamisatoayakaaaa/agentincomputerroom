"""Verified component extraction must fail closed before shipping a portable folder."""
import hashlib
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from assemble_portable import extract_component, verified_application_bytes


class AssemblyTests(unittest.TestCase):
    def test_checkout_line_endings_restore_exact_tested_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'config.json'
            lf = '{"name":"青竹47"}\n'.encode('utf-8')
            windows = lf.replace(b'\n', b'\r\n')
            source.write_bytes(lf)
            self.assertEqual(verified_application_bytes(source, hashlib.sha256(windows).hexdigest()), windows)
            source.write_bytes(windows)
            self.assertEqual(verified_application_bytes(source, hashlib.sha256(lf).hexdigest()), lf)
            with self.assertRaises(ValueError):
                verified_application_bytes(source, hashlib.sha256(b'{"different":true}\n').hexdigest())

    def test_hash_and_archive_paths_are_checked(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ('../outside.txt', '/outside.txt', 'a/../../outside.txt'):
                archive = root / 'component.zip'
                with zipfile.ZipFile(archive, 'w') as target:
                    target.writestr(name, 'bad')
                expected = {'size': archive.stat().st_size, 'sha256': hashlib.sha256(archive.read_bytes()).hexdigest()}
                with self.subTest(name=name), self.assertRaises(ValueError):
                    extract_component(archive, root / 'out', expected)
                self.assertFalse((root / 'outside.txt').exists())
            with zipfile.ZipFile(archive, 'w') as target:
                target.writestr('module/data.txt', 'good')
            with self.assertRaises(ValueError):
                extract_component(archive, root / 'out', expected)
            expected = {'size': archive.stat().st_size, 'sha256': hashlib.sha256(archive.read_bytes()).hexdigest()}
            extract_component(archive, root / 'out', expected)
            self.assertEqual((root / 'out/module/data.txt').read_text(), 'good')

    def test_case_collisions_are_rejected_for_windows(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); archive = root / 'component.zip'
            with zipfile.ZipFile(archive, 'w') as target:
                target.writestr('module.py', 'a')
                target.writestr('MODULE.py', 'b')
            expected = {'size': archive.stat().st_size, 'sha256': hashlib.sha256(archive.read_bytes()).hexdigest()}
            with self.assertRaises(ValueError):
                extract_component(archive, root / 'out', expected)


if __name__ == '__main__':
    unittest.main()
