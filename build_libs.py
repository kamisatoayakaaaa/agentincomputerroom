#!/usr/bin/env python3
"""Build Windows x64 libs on a networked machine; never build native code.

Uses only the current Python + pip on the build machine. Target wheels are
validated before installation and never imported on a foreign host.
"""

import argparse
import base64
import csv
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile
from email.parser import BytesParser
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "usb_dist"))
from verify_bundle import inspect_pe, native_dependencies, safe_relative, sha256_file, verify_libs
from download_models import download_verified

# pip supplies packaging on the build host. It is not shipped in usb_dist/libs.
from pip._vendor.packaging.markers import default_environment
from pip._vendor.packaging.requirements import Requirement
from pip._vendor.packaging.specifiers import SpecifierSet
from pip._vendor.packaging.tags import compatible_tags, cpython_tags
from pip._vendor.packaging.utils import canonicalize_name, parse_wheel_filename
from pip._vendor.packaging.version import Version

CPU_INDEX = "https://abetlen.github.io/llama-cpp-python/whl/cpu/llama-cpp-python/"
PINNED_LLAMA = "0.3.38"
PINNED_WINDOWS_SHA256 = "9525ca755de5d6cdd1a5694b4d3c7224deeae3c303df8d7470ca7a60e63563f5"
COMPAT_WHEEL = "llama_cpp_python-0.3.38-py3-none-win_amd64.whl"
COMPAT_URL = "https://github.com/kamisatoayakaaaa/agentincomputerroom/releases/download/v0.6.0/" + COMPAT_WHEEL


def target_info(python_version, platform_tag="win_amd64"):
    if not re.fullmatch(r"3\.(?:9|1[0-9])", python_version):
        raise ValueError("--python-version 需要主次版本，例如 3.11（最低 3.9）")
    return {"python_version": python_version, "platform": platform_tag, "implementation": "CPython"}


def supported_tags(target):
    version = tuple(map(int, target["python_version"].split(".")))
    return set(cpython_tags(version, platforms=[target["platform"]])) | set(
        compatible_tags(version, interpreter="cp{}{}".format(*version), platforms=[target["platform"]]))


def marker_environment(target):
    env = default_environment()
    win = target["platform"] == "win_amd64"
    env.update(python_version=target["python_version"], python_full_version=target["python_version"] + ".0",
               implementation_name="cpython", implementation_version=target["python_version"] + ".0",
               platform_python_implementation="CPython", os_name="nt" if win else "posix",
               sys_platform="win32" if win else "darwin", platform_system="Windows" if win else "Darwin",
               platform_machine="AMD64" if win else "arm64", platform_release="11" if win else "",
               platform_version="", extra="")
    return env


def inspect_wheel(path, target):
    path = Path(path)
    name, version, _, tags = parse_wheel_filename(path.name)
    if not supported_tags(target).intersection(tags):
        raise ValueError("wheel 与目标 Python/平台不匹配: " + path.name)
    with zipfile.ZipFile(path) as archive:
        entries = {entry.filename: entry for entry in archive.infolist() if not entry.is_dir()}
        if len(entries) != len([entry for entry in archive.infolist() if not entry.is_dir()]):
            raise ValueError("wheel 含重复 ZIP 路径: " + path.name)
        seen = set()
        for filename, entry in entries.items():
            safe_relative(filename)
            if filename.casefold() in seen or stat.S_ISLNK(entry.external_attr >> 16):
                raise ValueError("wheel 含路径冲突/符号链接: " + filename)
            seen.add(filename.casefold())
        metadata_names = [value for value in entries if value.endswith(".dist-info/METADATA")]
        if len(metadata_names) != 1:
            raise ValueError("wheel 必须包含一个 METADATA: " + path.name)
        metadata_name = metadata_names[0]
        prefix = metadata_name.rsplit("/", 1)[0]
        metadata = BytesParser().parsebytes(archive.read(metadata_name))
        if canonicalize_name(metadata["Name"]) != name or Version(metadata["Version"]) != version:
            raise ValueError("wheel 文件名与 METADATA 不一致")
        requires_python = metadata.get("Requires-Python", "")
        if requires_python and Version(target["python_version"] + ".0") not in SpecifierSet(requires_python):
            raise ValueError("目标 Python 不满足 Requires-Python: " + path.name + " " + requires_python)
        wheel_metadata = BytesParser().parsebytes(archive.read(prefix + "/WHEEL"))
        if not wheel_metadata.get("Wheel-Version", "").startswith("1."):
            raise ValueError("不支持该 Wheel-Version")
        records = list(csv.reader(io.StringIO(archive.read(prefix + "/RECORD").decode("utf-8"))))
        recorded = set()
        for filename, checksum, size in records:
            safe_relative(filename)
            recorded.add(filename)
            if filename not in entries:
                raise ValueError("wheel RECORD 中的文件缺失: " + filename)
            if filename == prefix + "/RECORD":
                continue
            data = archive.read(filename)
            algorithm, separator, encoded = checksum.partition("=")
            if not separator or algorithm not in ("sha256", "sha384", "sha512"):
                raise ValueError("wheel 文件缺少可靠 RECORD 校验: " + filename)
            digest = base64.urlsafe_b64encode(hashlib.new(algorithm, data).digest()).rstrip(b"=").decode("ascii")
            if digest != encoded or len(data) != int(size):
                raise ValueError("wheel RECORD 校验失败: " + filename)
        unrecorded = set(entries) - recorded - {prefix + "/RECORD.jws", prefix + "/RECORD.p7s"}
        if unrecorded:
            raise ValueError("wheel 有未登记文件: " + str(sorted(unrecorded)))
    return {"name": str(name), "version": str(version), "wheel": path.name,
            "sha256": sha256_file(path), "size": path.stat().st_size,
            "requires_python": requires_python, "requires_dist": metadata.get_all("Requires-Dist", [])}


def check_dependencies(packages, target):
    installed = {package["name"]: package for package in packages}
    if len(installed) != len(packages):
        raise ValueError("wheelhouse 同一包存在多个版本；请使用独立目标缓存")
    if "llama-cpp-python" not in installed:
        raise ValueError("缺少 llama-cpp-python wheel")
    errors = []
    env = marker_environment(target)
    for package in packages:
        for text in package["requires_dist"]:
            requirement = Requirement(text)
            if requirement.marker and not requirement.marker.evaluate(env):
                continue
            dependency = installed.get(str(canonicalize_name(requirement.name)))
            if requirement.url or requirement.extras:
                errors.append("暂不支持直接 URL/extra 运行依赖: " + text)
            elif dependency is None or Version(dependency["version"]) not in requirement.specifier:
                errors.append("{} 缺少兼容依赖 {}".format(package["name"], text))
    if errors:
        raise ValueError("目标环境依赖闭包不完整:\n" + "\n".join(errors))
    return {"ok": True, "environment": env, "checked_packages": len(packages)}


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.urls.extend(value for key, value in attrs if key == "href")


def find_cpu_wheel(version, target):
    with urllib.request.urlopen(CPU_INDEX, timeout=30) as response:
        parser = _Links()
        parser.feed(response.read().decode("utf-8"))
    candidates = []
    for url in parser.urls:
        filename = urllib.parse.unquote(urllib.parse.urlparse(url).path.rsplit("/", 1)[-1])
        if not filename.endswith(".whl"):
            continue
        name, found_version, _, tags = parse_wheel_filename(filename)
        if name == "llama-cpp-python" and found_version == Version(version) and tags & supported_tags(target):
            candidates.append((url, filename))
    if not candidates:
        raise ValueError("官方 CPU 索引没有 {} / {} / Python {} 的 wheel；禁止回退源码编译。".format(version, target["platform"], target["python_version"]))
    return sorted(candidates)[0]


def pip_command(arguments):
    command = [sys.executable, "-m", "pip", "--isolated", "--disable-pip-version-check", "--no-cache-dir"] + list(arguments)
    subprocess.run(command, check=True, shell=False)


def target_flags(target):
    abi = "cp" + target["python_version"].replace(".", "")
    return ["--platform", target["platform"], "--python-version", target["python_version"],
            "--implementation", "cp", "--abi", abi, "--abi", "abi3", "--abi", "none", "--only-binary=:all:"]


def remove_entrypoints(stage):
    excluded = []
    for path in sorted(Path(stage).rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(stage).as_posix()
        reason = ""
        if relative.split("/")[0].lower() in ("bin", "scripts") and path.suffix.lower() not in (".dll", ".pyd", ".so", ".dylib"):
            reason = "未使用的命令行入口"
        elif path.suffix.lower() in (".exe", ".com", ".bat", ".cmd", ".ps1"):
            reason = "禁止携带额外可执行文件"
        elif path.name == "direct_url.json":
            reason = "不携带构建机绝对路径"
        else:
            pe = inspect_pe(path)
            if pe and not pe["is_dll"]:
                reason = "PE 程序而非 DLL"
        if reason:
            excluded.append({"path": relative, "sha256": sha256_file(path), "reason": reason})
            path.unlink()
    for path in sorted(Path(stage).rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if path.is_dir() and not any(path.iterdir()):
            path.rmdir()
    # Reflect intentionally removed entrypoints in installed RECORDs; the
    # original wheels and their original RECORD hashes are retained separately.
    for record in Path(stage).glob("*.dist-info/RECORD"):
        rows = []
        for name, _, _ in csv.reader(io.StringIO(record.read_text(encoding="utf-8"))):
            path = (Path(stage) / name).resolve()
            if not path.is_relative_to(Path(stage).resolve()) or not path.is_file():
                continue
            if path == record.resolve():
                rows.append([record.relative_to(stage).as_posix(), "", ""])
            else:
                checksum = base64.urlsafe_b64encode(bytes.fromhex(sha256_file(path))).rstrip(b"=").decode("ascii")
                rows.append([path.relative_to(stage).as_posix(), "sha256=" + checksum, str(path.stat().st_size)])
        with record.open("w", encoding="utf-8", newline="") as stream:
            csv.writer(stream, lineterminator="\n").writerows(rows)
    return excluded


def seal_libraries(stage, target, packages, dependency_check, excluded):
    stage = Path(stage)
    files, native = {}, []
    for path in sorted(stage.rglob("*")):
        if path.is_file():
            name = path.relative_to(stage).as_posix()
            files[name] = {"size": path.stat().st_size, "sha256": sha256_file(path)}
            pe = inspect_pe(path)
            if pe:
                native.append(dict(pe, path=name))
    external, optional = native_dependencies(native)
    manifest = {"schema_version": 1, "target": target, "packages": packages, "dependency_check": dependency_check,
                "excluded": excluded, "external_dlls": external, "unused_native_helpers": optional, "files": files}
    (stage / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    result = verify_libs(stage)
    if not result["ok"]:
        raise ValueError("打包校验失败: " + "\n".join(result["errors"]))
    return manifest


def install_wheels(wheelhouse, output, target, runtime_dll_dir=None):
    wheelhouse, output = Path(wheelhouse).resolve(), Path(output).resolve()
    wheels = sorted(wheelhouse.glob("*.whl"))
    if not wheels:
        raise ValueError("wheelhouse 为空")
    packages = [inspect_wheel(path, target) for path in wheels]
    dependencies = check_dependencies(packages, target)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() and any(path.name != ".gitkeep" for path in output.iterdir()) and not (output / "manifest.json").is_file():
        raise ValueError("拒绝覆盖非本脚本管理的目录: " + str(output))
    with tempfile.TemporaryDirectory(prefix=".libs-build-", dir=output.parent) as temporary:
        stage = Path(temporary) / "stage"
        pip_command(["install", "--no-index", "--no-deps", "--no-compile", "--target", str(stage)] + target_flags(target) + [str(path) for path in wheels])
        excluded = remove_entrypoints(stage)
        if runtime_dll_dir is not None:
            directory = Path(runtime_dll_dir).resolve()
            dlls = sorted(path for path in directory.glob("*.dll") if path.is_file())
            if not dlls:
                raise ValueError("--runtime-dll-dir 没有 DLL；应指向已准备好的 x64 运行库目录")
            native_dir = stage / "native"
            native_dir.mkdir()
            seen = set()
            for dll in dlls:
                pe = inspect_pe(dll)
                if not pe or not pe["is_dll"] or pe["machine"] != 0x8664 or dll.name.casefold() in seen:
                    raise ValueError("运行库不是有效且唯一的 AMD64 DLL: " + str(dll))
                seen.add(dll.name.casefold())
                shutil.copy2(dll, native_dir / dll.name)
            for name in ("source.json", "MICROSOFT-LICENSE.html"):
                if (directory / name).is_file():
                    shutil.copy2(directory / name, native_dir / name)
        manifest = seal_libraries(stage, target, packages, dependencies, excluded)
        backup = Path(temporary) / "previous"
        if output.exists():
            output.rename(backup)
        try:
            stage.rename(output)
        except OSError:
            if backup.exists():
                backup.rename(output)
            raise
    lock = "\n".join("{}=={} --hash=sha256:{}".format(package["name"], package["version"], package["sha256"]) for package in packages)
    (wheelhouse / "requirements.lock").write_text(lock + "\n", encoding="utf-8")
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description="跨平台打包 Windows x64 离线 libs，不编译源码，不携带额外 EXE")
    parser.add_argument("--python-version", required=True, help="目标 CPython 主次版本，例如 3.11")
    parser.add_argument("--llama-version", default=PINNED_LLAMA)
    parser.add_argument("--llama-wheel", type=Path, help="已构建的 AVX2 兼容 wheel；未指定时下载本项目固定的兼容构建")
    parser.add_argument("--llama-sha256", help="自定义 wheel 的预期 SHA-256；必须与 --llama-wheel 一起使用")
    parser.add_argument("--output", type=Path, default=ROOT / "usb_dist/libs")
    parser.add_argument("--wheelhouse", type=Path, help="独立于 usb_dist 的目标 wheel 缓存")
    parser.add_argument("--offline", action="store_true", help="仅使用已下载 wheels，不联网")
    parser.add_argument("--runtime-dll-dir", type=Path, help="可选：已合法取得的微软 x64 运行库 DLL 目录，只复制 DLL")
    args = parser.parse_args(argv)
    try:
        target = target_info(args.python_version)
        wheelhouse = (args.wheelhouse or ROOT / ".build" / ("cp" + args.python_version.replace(".", "") + "-win_amd64") / "wheels").resolve()
        if not args.offline:
            wheelhouse.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=".download-", dir=wheelhouse.parent) as temporary:
                incoming = Path(temporary)
                if args.llama_wheel:
                    if not args.llama_sha256 or not re.fullmatch(r"[0-9a-fA-F]{64}", args.llama_sha256):
                        raise ValueError("自定义 wheel 需要 --llama-sha256，且必须经过目标 CPU 的实际验证")
                    if sha256_file(args.llama_wheel) != args.llama_sha256.lower():
                        raise ValueError("自定义 AVX2 wheel SHA-256 不匹配")
                    root_wheel = incoming / args.llama_wheel.name
                    shutil.copyfile(args.llama_wheel, root_wheel)
                    url = "local-verified-wheel:" + args.llama_wheel.name
                else:
                    if args.llama_sha256 or args.llama_version != PINNED_LLAMA:
                        raise ValueError("自定义版本请提供 --llama-wheel 与 --llama-sha256")
                    url = COMPAT_URL
                    root_wheel = download_verified(url, incoming / COMPAT_WHEEL, PINNED_WINDOWS_SHA256)
                pip_command(["download", "--dest", str(incoming), "--index-url", "https://pypi.org/simple"] + target_flags(target) + [str(root_wheel)])
                packages = [inspect_wheel(path, target) for path in sorted(incoming.glob("*.whl"))]
                check_dependencies(packages, target)
                wheelhouse.mkdir(parents=True, exist_ok=True)
                for old in wheelhouse.glob("*.whl"):
                    old.unlink()
                for path in incoming.glob("*.whl"):
                    shutil.copy2(path, wheelhouse / path.name)
                (wheelhouse / "source.json").write_text(json.dumps({"cpu_profile": "AVX2, no AVX-512, no native tuning", "llama_wheel": url, "target": target}, indent=2) + "\n")
        manifest = install_wheels(wheelhouse, args.output, target, args.runtime_dll_dir)
        print(json.dumps({"output": str(args.output.resolve()), "target": target, "packages": len(manifest["packages"]),
                          "files": len(manifest["files"]), "removed_entrypoints": manifest["excluded"],
                          "external_dlls_to_check_on_windows": manifest["external_dlls"]}, indent=2, ensure_ascii=False))
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        print("打包失败，原 libs 保留: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
