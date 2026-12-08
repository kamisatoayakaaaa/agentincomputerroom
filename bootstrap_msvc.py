"""Extract pinned Microsoft runtime DLLs without executing its installer.

Windows preparation uses the OS expand.exe, not an additional bundled program.
Other preparation hosts may provide already extracted, checksum-matched DLLs.
"""
import argparse
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "usb_dist"))
from download_models import download_verified
from verify_bundle import inspect_pe, sha256_file

VERSION = "14.52.37029"
URL = "https://download.visualstudio.microsoft.com/download/pr/78d061c5-9ef3-42ab-98ed-3309d1095dc4/9C02C9ED120F671B900E6B9471D890E3B2414117A7E53F4AE2E855466FA2B7C9/VC_redist.x64.exe"
SHA256 = "9c02c9ed120f671b900e6b9471d890e3b2414117a7e53f4ae2e855466fa2b7c9"
SIZE = 18863624
LICENSE_URL = "https://visualstudio.microsoft.com/license-terms/vs2026-ga-visualcpp-v14-redist-runtime/"
DLLS = {
    "msvcp140.dll": "59d325227321d52b9a523ea401ce6787a5d59f78229a0ff3a6f124e5d3445685",
    "vcomp140.dll": "294397f642d824a97de354aa625f993a97f34d729eca1bde56d5a897ae574888",
    "vcruntime140.dll": "eb1ee979bf02324712346e5bdbfc59c785388bc50d18cc2688aae4b0734915a0",
    "vcruntime140_1.dll": "a14b4a42a2c6df04d6d53a8340816023d953406f7f3d94996c7cab30c414ff63",
}


def save_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def verified_dlls(directory):
    found = {}
    for name, expected in DLLS.items():
        candidates = [directory / name, directory / (name + "_amd64")]
        path = next((p for p in candidates if p.is_file()), None)
        if path is None or path.is_symlink() or sha256_file(path) != expected:
            raise ValueError("Microsoft 运行库缺失或 SHA-256 不匹配: " + name)
        pe = inspect_pe(path)
        if not pe or pe["machine"] != 0x8664 or not pe["is_dll"]:
            raise ValueError("Microsoft 运行库不是 AMD64 DLL: " + name)
        found[name] = path
    return found


def extract_windows(archive, destination):
    if sha256_file(archive) != SHA256:
        raise ValueError("Microsoft 下载文件 SHA-256 不符")
    if os.name != "nt":
        raise ValueError("自动解包在 Windows 准备机执行；其他平台请使用 --extracted-dir")
    raw = archive.read_bytes()
    # Offsets are tied to this exact pinned, verified Burn container.
    offset = 629952
    size = struct.unpack_from("<I", raw, offset + 8)[0]
    if raw[offset:offset + 4] != b"MSCF" or size != 18223522 or offset + size > len(raw):
        raise ValueError("Microsoft CAB 布局不符合固定版本")
    cabinet = destination / "payload.cab"
    cabinet.write_bytes(raw[offset:offset + size])
    payload, dlls = destination / "payload", destination / "dlls"
    payload.mkdir(); dlls.mkdir()
    expand = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/expand.exe"
    for source, target in ((cabinet, payload), (payload / "a4", dlls)):
        subprocess.run([str(expand), "-F:*", str(source), str(target)], check=True,
                       capture_output=True, shell=False, timeout=60)
    verified_dlls(dlls)
    return dlls


def prepare(output, directory, license_file):
    files = verified_dlls(directory)
    if output.exists() and any(output.iterdir()):
        raise ValueError("输出目录必须为空，避免覆盖其他运行库")
    output.mkdir(parents=True, exist_ok=True)
    for name, source in files.items():
        shutil.copyfile(source, output / name)
    shutil.copyfile(license_file, output / "MICROSOFT-LICENSE.html")
    report = {"version": VERSION, "platform": "win_amd64", "source": URL,
              "archive_sha256": SHA256, "license_url": LICENSE_URL,
              "method": "Extracted AMD64 DLLs from official Microsoft cabinet; installer was not executed or included.",
              "files": {name: {"size": (output / name).stat().st_size, "sha256": digest} for name, digest in DLLS.items()}}
    save_json(output / "source.json", report)
    return report


def patch_python(bundle, native):
    files = verified_dlls(native)
    root = bundle / "runtime/python311"
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    previous = {name: manifest["files"].get(name) for name in files}
    for name, source in files.items():
        shutil.copyfile(source, root / name)
        manifest["files"][name] = {"size": source.stat().st_size, "sha256": DLLS[name]}
    for name in ("MICROSOFT-LICENSE.html", "source.json"):
        target = root / ("MSVC-" + name)
        shutil.copyfile(native / name, target)
        manifest["files"][target.name] = {"size": target.stat().st_size, "sha256": sha256_file(target)}
    manifest["msvc_runtime_update"] = {"version": VERSION, "archive_sha256": SHA256, "previous": previous}
    save_json(root / "manifest.json", manifest)


def main(argv=None):
    parser = argparse.ArgumentParser(description="准备私有 Microsoft x64 DLL，不运行安装器")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--extracted-dir", type=Path)
    parser.add_argument("--license-file", type=Path)
    parser.add_argument("--python-bundle", type=Path)
    args = parser.parse_args(argv)
    try:
        with tempfile.TemporaryDirectory(prefix="msvc-extract-") as temporary:
            work = Path(temporary)
            directory = args.extracted_dir
            if directory is None:
                archive = args.archive or download_verified(URL, ROOT / ".build/downloads/VC_redist.x64.exe", SHA256, SIZE)
                directory = extract_windows(archive, work)
            license_file = args.license_file or work / "LICENSE.html"
            if args.license_file is None:
                with urllib.request.urlopen(LICENSE_URL, timeout=30) as response:
                    license_file.write_bytes(response.read())
            report = prepare(args.output.resolve(), directory.resolve(), license_file)
            if args.python_bundle:
                patch_python(args.python_bundle.resolve(), args.output.resolve())
            print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print("Microsoft 运行库准备失败: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
