#!/usr/bin/env python3
"""Create a clean GitHub source ZIP and optional Windows portable ZIPs."""

import argparse
import hashlib
import json
import os
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "usb_dist"))
from verify_bundle import scan_executables, verify_libs, verify_models, verify_runtime, verify_jdk

SOURCE_FILES = ("AGENTS.md", "README.md", "README.en.md", "THIRD_PARTY_NOTICES.md", ".gitignore", ".gitattributes",
                "build_libs.py", "bootstrap_python.py", "bootstrap_jdk.py", "bootstrap_msvc.py", "build_support_kit.py",
                "download_models.py", "package_release.py", "assemble_portable.py", "Dockerfile", ".dockerignore")
SOURCE_DIRS = ("tests", "test_cases", "docs", ".github", "docker", "support_kit", "usb_dist/src", "usb_dist/web", "usb_dist/acceptance_cases")
EXCLUDED_PARTS = {".git", "__pycache__", ".build", ".pytest_cache", "workspace", "acceptance-reports"}


def source_files(root=ROOT):
    root = Path(root)
    files = [root / name for name in SOURCE_FILES if (root / name).is_file()]
    for name in SOURCE_DIRS:
        files.extend(path for path in (root / name).rglob("*") if path.is_file())
    files.extend(path for path in (root / "usb_dist").iterdir() if path.is_file() and (path.suffix in (".py", ".bat", ".json", ".md") or path.name == "VERSION"))
    for name in ("libs", "models", "workspace"):
        marker = root / "usb_dist" / name / ".gitkeep"
        if marker.exists():
            files.append(marker)
    result = {}
    for path in sorted(set(files)):
        relative = path.relative_to(root)
        if path.is_symlink() or any(part in EXCLUDED_PARTS for part in relative.parts) or path.name == ".DS_Store" or path.suffix in (".pyc", ".class"):
            continue
        path.resolve().relative_to(root.resolve())
        if path.suffix.lower() in (".gguf", ".dll", ".pyd", ".exe", ".whl", ".zip"):
            raise ValueError("源码包不允许二进制依赖: " + str(relative))
        result[relative.as_posix()] = path
    return result


def runtime_files(bundle, *, include_models=False):
    bundle = Path(bundle)
    result = {}
    for path in sorted(bundle.rglob("*")):
        if not path.is_file():
            continue
        name = path.relative_to(bundle)
        if path.is_symlink() or any(part in EXCLUDED_PARTS for part in name.parts) or path.name == ".DS_Store" or path.suffix == ".pyc":
            continue
        if name.parts[0] == "models" and not include_models:
            continue
        if name.as_posix() == "delivery-manifest.json" and not include_models:
            continue  # Full-folder inventory also includes weights absent from this ZIP.
        if name.as_posix() == "runtime/python311.path":
            continue
        if path.name.endswith((".part", ".tmp")):
            continue
        result[name.as_posix()] = path
    result["download_models.py"] = ROOT / "download_models.py"
    result["bootstrap_jdk.py"] = ROOT / "bootstrap_jdk.py"
    return result


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def docker_starter_files(root=ROOT):
    root = Path(root)
    files = {name:root / "usb_dist" / name for name in
             ("docker_bootstrap.py", "run_docker.bat", "config.json", "VERSION")}
    files["download_models.py"] = root / "download_models.py"
    files["README.md"] = root / "usb_dist/DOCKER.md"
    return files


def make_zip(destination, files, prefix):
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(".zip.part")
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as archive:
            for name, path in sorted(files.items()):
                if path.is_symlink():
                    raise ValueError("拒绝归档符号链接: " + str(path))
                # Quantized weights don't benefit enough from recompression.
                archive.write(path, prefix + "/" + name, compress_type=zipfile.ZIP_STORED if path.suffix == ".gguf" else zipfile.ZIP_DEFLATED)
        with zipfile.ZipFile(temporary) as archive:
            broken = archive.testzip()
            if broken:
                raise ValueError("ZIP CRC 校验失败: " + broken)
        os.replace(temporary, destination)
        return {"filename": destination.name, "bytes": destination.stat().st_size, "sha256": sha256(destination), "files": len(files)}
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description="打包 GitHub 源码和 Windows 离线 GUI，排除聊天记录与开发缓存")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--bundle", type=Path, default=ROOT / "usb_dist", help="已验收的 Windows 便携目录")
    parser.add_argument("--windows", action="store_true", help="额外生成无模型 Windows 包，可作为 GitHub Release 附件")
    parser.add_argument("--full", action="store_true", help="额外生成包含两款模型的本地 U 盘包（大于 GitHub 单附件限制）")
    parser.add_argument("--docker-starter", action="store_true", help="额外生成轻量 Docker 自动准备入口包（宿主已有 Python 3.9+）")
    args = parser.parse_args(argv)
    version = (ROOT / "usb_dist/VERSION").read_text().strip()
    prefix = "agentincomputerroom-" + version
    try:
        results = [make_zip(args.output / (prefix + "-source.zip"), source_files(), prefix)]
        if args.docker_starter:
            name = prefix + "-docker-starter"
            results.append(make_zip(args.output / (name + ".zip"), docker_starter_files(), name))
        if args.windows or args.full:
            bundle = args.bundle.resolve()
            if (bundle / "VERSION").read_text(encoding="utf-8").strip() != version:
                raise ValueError("便携目录版本与当前源码 VERSION 不一致")
            jdk = verify_jdk(bundle)
            if not jdk.get("bundled"):
                raise ValueError("请先运行 bootstrap_jdk.py，为 Windows 运行包准备便携 JDK。")
            checks = {"libs": verify_libs(bundle / "libs"), "runtime": verify_runtime(bundle),
                      "jdk": jdk, "exe": scan_executables(bundle, jdk_check=jdk)}
            if checks["libs"].get("target", {}).get("python_version") != "3.11" or checks["libs"].get("target", {}).get("platform") != "win_amd64":
                raise ValueError("此发行包要求 Windows x64 / Python 3.11 的 libs，请先按该目标重建。")
            if not (bundle / "runtime/python311/python.exe").is_file():
                raise ValueError("请先运行 bootstrap_python.py --portable 准备可复制的 Python。")
            if args.full:
                checks["models"] = verify_models(bundle / "models")
            if not all(value["ok"] for value in checks.values()):
                raise ValueError("Windows 运行目录校验失败: " + json.dumps(checks, ensure_ascii=False))
            if args.windows:
                name = prefix + "-windows-x64-py311"
                results.append(make_zip(args.output / (name + ".zip"), runtime_files(bundle), name))
            if args.full:
                name = prefix + "-windows-x64-py311-full"
                results.append(make_zip(args.output / (name + ".zip"), runtime_files(bundle, include_models=True), name))
        (args.output / "release-manifest.json").write_text(json.dumps({"version":version,"artifacts":results}, indent=2) + "\n", encoding="utf-8")
        (args.output / "SHA256SUMS.txt").write_text("\n".join(item["sha256"] + "  " + item["filename"] for item in results) + "\n", encoding="utf-8")
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        print("打包失败: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
