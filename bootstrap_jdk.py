#!/usr/bin/env python3
"""Prepare a pinned portable Temurin JDK for Windows; never run an installer."""

import argparse
import json
import shutil
import stat
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_BUNDLE = ROOT / "usb_dist" if (ROOT / "usb_dist").is_dir() else ROOT
sys.path.insert(0, str(DEFAULT_BUNDLE))
from verify_bundle import inspect_pe, safe_relative, sha256_file, verify_jdk
from download_models import download_verified

VERSION = "17.0.21.1+2"
FILENAME = "OpenJDK17U-jdk_x64_windows_hotspot_17.0.21.1_2.zip"
RELEASE = "https://github.com/adoptium/temurin17-binaries/releases/download/jdk-17.0.21.1%2B2/"
URL = RELEASE + FILENAME
SHA256 = "eafba0944f777abdc74d5aad16049c9b5a1275b6ce99e2939ba9f7f3e6f08c87"
SIZE = 191150540


def install_portable(archive_path, bundle):
    bundle = Path(bundle).resolve()
    if sha256_file(archive_path) != SHA256:
        raise ValueError("JDK ZIP 的 SHA-256 与固定的官方发布记录不一致")
    destination = bundle / "runtime/jdk17"
    if destination.exists():
        if destination.is_symlink() or not destination.is_dir():
            raise ValueError("拒绝覆盖非普通 JDK 目录")
        if any(destination.iterdir()):
            check = verify_jdk(bundle)
            if not check["ok"] or check.get("version") != VERSION:
                raise ValueError("已有 JDK 不是当前完整版本；请保留原目录后再重新准备")
            return json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".jdk-prepare-", dir=destination.parent) as temporary:
        stage_bundle = Path(temporary) / "bundle"
        stage = stage_bundle / "runtime/jdk17"
        stage.mkdir(parents=True)
        with zipfile.ZipFile(archive_path) as archive:
            entries = archive.infolist()
            if len(entries) > 10000 or sum(entry.file_size for entry in entries) > 2**31:
                raise ValueError("JDK ZIP 大小超出预期")
            seen, roots = set(), set()
            for entry in entries:
                relative = safe_relative(entry.filename.rstrip("/"))
                roots.add(relative.parts[0])
                if len(roots) != 1 or stat.S_ISLNK(entry.external_attr >> 16):
                    raise ValueError("JDK ZIP 根目录不唯一或包含符号链接")
                if len(relative.parts) == 1:
                    if not entry.is_dir():
                        raise ValueError("JDK ZIP 必须有单独的根目录")
                    continue
                name = "/".join(relative.parts[1:])
                if name.casefold() in seen:
                    raise ValueError("JDK ZIP 含重复路径或大小写冲突")
                seen.add(name.casefold())
                target = stage.joinpath(*relative.parts[1:])
                if entry.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output, 1024 * 1024)
        files, executables = {}, []
        for path in sorted(stage.rglob("*")):
            if not path.is_file():
                continue
            name = path.relative_to(stage).as_posix()
            files[name] = {"size": path.stat().st_size, "sha256": sha256_file(path)}
            if path.suffix.lower() == ".exe":
                pe = inspect_pe(path)
                if not pe or pe["machine"] != 0x8664 or pe["is_dll"]:
                    raise ValueError("JDK EXE 不是 Windows x64 程序: " + name)
                executables.append(name)
        manifest = {"schema_version": 1, "vendor": "Eclipse Adoptium", "version": VERSION,
                    "major": 17, "platform": "win_amd64", "source": URL,
                    "checksum_source": URL + ".sha256.txt", "archive_sha256": SHA256,
                    "files": files, "executables": executables}
        (stage / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        check = verify_jdk(stage_bundle)
        if not check["ok"]:
            raise ValueError("便携 JDK 校验失败: " + "; ".join(check["errors"]))
        if destination.exists():
            destination.rmdir()  # Only the empty directory accepted above.
        stage.rename(destination)
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description="准备免安装 Windows x64 JDK，不写注册表或修改系统环境变量")
    parser.add_argument("--bundle", type=Path, default=DEFAULT_BUNDLE)
    parser.add_argument("--archive", type=Path, help="已有官方 ZIP；离线验证并解包")
    args = parser.parse_args(argv)
    try:
        archive = args.archive or download_verified(URL, ROOT / ".build/downloads" / FILENAME, SHA256, SIZE)
        result = install_portable(archive, args.bundle)
        print(json.dumps({"jdk": str((args.bundle / "runtime/jdk17").resolve()), "version": result["version"],
                          "files": len(result["files"]), "executables": len(result["executables"]),
                          "installer_executed": False}, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        print("JDK 准备失败，已有运行目录保留: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
