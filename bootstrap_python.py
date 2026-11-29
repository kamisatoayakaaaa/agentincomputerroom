#!/usr/bin/env python3
"""Online preparation: reuse Windows CPython 3.11 x64 or prepare its portable ZIP.

No installer, registry write, administrator privilege, pip, or global PATH
modification is used. This is the user's explicit exception to zero EXEs.
"""

import argparse
import base64
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "usb_dist"))
from verify_bundle import safe_relative, sha256_file, verify_files
from download_models import download_verified

VERSION = "3.11.9"
URL = "https://www.python.org/ftp/python/3.11.9/python-3.11.9-embed-amd64.zip"
# SHA-256 in the release's official .sigstore messageDigest, pinned locally.
SHA256 = base64.b64decode("AJ1r9+Oy3co9eE+gn5D+VDNtW2Dw4PMFw39AC/g8/Ts=").hex()
SIZE = 11249023


def probe_python(executable):
    try:
        command = [str(executable), "-I", "-S", "-c",
                   "import sys,struct,platform,json;print(json.dumps({'version':list(sys.version_info[:3]),'bits':struct.calcsize('P')*8,'platform':sys.platform,'machine':platform.machine(),'executable':sys.executable}))"]
        result = subprocess.run(command, capture_output=True, timeout=10, shell=False)
        data = json.loads(result.stdout.decode("utf-8"))
        if result.returncode == 0 and data["version"][:2] == [3, 11] and data["bits"] == 64 and data["platform"] == "win32" and data["machine"].lower() in ("amd64", "x86_64"):
            return data
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        pass
    return None


def install_portable(archive_path, destination):
    destination = Path(destination).resolve()
    if sha256_file(archive_path) != SHA256:
        raise ValueError("Python ZIP SHA-256 与官方发布记录不匹配")
    if destination.exists() and any(destination.iterdir()):
        manifest = destination / "manifest.json"
        if not manifest.is_file():
            raise ValueError("拒绝覆盖未知 runtime 目录")
        old = json.loads(manifest.read_text(encoding="utf-8"))
        errors = verify_files(destination, old["files"], ignored=("manifest.json",))
        if errors:
            raise ValueError("已有便携 Python 完整性检查失败: " + "; ".join(errors))
        return old
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".python-prepare-", dir=destination.parent) as temporary:
        stage = Path(temporary) / "stage"
        stage.mkdir()
        excluded = []
        with zipfile.ZipFile(archive_path) as archive:
            seen = set()
            for entry in archive.infolist():
                if entry.is_dir():
                    continue
                name = entry.filename
                rel = safe_relative(name)
                if name.casefold() in seen or stat.S_ISLNK(entry.external_attr >> 16):
                    raise ValueError("Python ZIP 含重复路径或符号链接")
                seen.add(name.casefold())
                if name.lower().endswith(".exe") and name != "python.exe":
                    excluded.append(name)
                    continue
                target = stage.joinpath(*rel.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.read(entry))
        for required in ("python.exe", "python311.dll", "python311.zip", "python311._pth", "LICENSE.txt"):
            if not (stage / required).is_file():
                raise ValueError("便携包缺少 " + required)
        # Keep site disabled. Absolute app paths are also injected by entrypoints.
        (stage / "python311._pth").write_text("python311.zip\n.\n..\\..\\libs\n..\\..\n", encoding="ascii")
        files = {path.relative_to(stage).as_posix(): {"size": path.stat().st_size, "sha256": sha256_file(path)}
                 for path in sorted(stage.rglob("*")) if path.is_file()}
        manifest = {"schema_version": 1, "version": VERSION, "platform": "win_amd64", "source": URL,
                    "archive_sha256": SHA256, "excluded": excluded, "files": files}
        (stage / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if destination.exists():
            destination.rmdir()
        stage.rename(destination)
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description="准备 Windows CPython 3.11 x64；已有则复用，否则下载官方便携包")
    parser.add_argument("--bundle", type=Path, default=ROOT / "usb_dist")
    parser.add_argument("--python", help="优先检查的已有 Python 完整路径")
    parser.add_argument("--portable", action="store_true", help="即使已有 3.11，也准备可拷贝的便携解释器")
    parser.add_argument("--prepare-only", action="store_true", help="跨平台打包：下载并配置，不运行 Windows 解释器")
    parser.add_argument("--archive", type=Path, help="使用事先下载的官方 ZIP；仍校验固定 SHA-256")
    args = parser.parse_args(argv)
    runtime = args.bundle.resolve() / "runtime"
    try:
        if os.name == "nt" and not args.portable and not args.prepare_only:
            candidates = [args.python, sys.executable, shutil.which("python3.11"), shutil.which("python"),
                          runtime / "python311/python.exe"]
            for candidate in candidates:
                if not candidate:
                    continue
                existing = probe_python(candidate)
                if existing:
                    runtime.mkdir(parents=True, exist_ok=True)
                    (runtime / "python311.path").write_text(existing["executable"] + "\n", encoding="utf-8")
                    print("已配置已有 Python 3.11 x64: " + existing["executable"])
                    return 0
        archive = args.archive or ROOT / ".build/downloads/python-3.11.9-embed-amd64.zip"
        if args.archive is None:
            download_verified(URL, archive, SHA256, SIZE)
        manifest = install_portable(archive, runtime / "python311")
        if os.name == "nt" and not args.prepare_only:
            if probe_python(runtime / "python311/python.exe") is None:
                raise ValueError("已下载，但 Windows 未能运行 Python 3.11 x64；请检查执行策略及系统运行库")
            print("已下载、配置并验证 Python " + manifest["version"])
        else:
            print("已准备 Windows Python " + manifest["version"] + "；当前未执行 Windows 解释器，需目标机验证。")
        return 0
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        print("Python 准备失败: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
