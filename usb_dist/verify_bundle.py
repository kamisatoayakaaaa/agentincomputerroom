#!/usr/bin/env python3
"""Offline bundle integrity checks; no third-party imports or executables."""

import argparse
import hashlib
import json
import os
import platform
import struct
import sys
from pathlib import Path, PurePosixPath


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_relative(name):
    if not isinstance(name, str) or not name or "\\" in name or ":" in name or "\x00" in name:
        raise ValueError("非法清单路径: " + repr(name))
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in ("", ".", "..") for part in name.split("/")):
        raise ValueError("清单路径越界: " + name)
    return path


def inspect_pe(path):
    """Read PE machine/DLL flags and normal/delay imports without loading it."""
    with Path(path).open("rb") as stream:
        if stream.read(2) != b"MZ":
            return None
        stream.seek(0)
        data = stream.read()
    try:
        pe = struct.unpack_from("<I", data, 0x3c)[0]
        if data[pe:pe + 4] != b"PE\0\0":
            raise ValueError("MZ 文件缺少 PE 头")
        machine, count = struct.unpack_from("<HH", data, pe + 4)
        optional_size, flags = struct.unpack_from("<HH", data, pe + 20)
        optional = pe + 24
        magic = struct.unpack_from("<H", data, optional)[0]
        directory = optional + (112 if magic == 0x20b else 96 if magic == 0x10b else 0)
        if directory == optional:
            raise ValueError("未知 PE OptionalHeader")
        image_base = struct.unpack_from("<Q" if magic == 0x20b else "<I", data, optional + (24 if magic == 0x20b else 28))[0]
        sections = []
        for index in range(count):
            section = optional + optional_size + index * 40
            virtual_size, rva, raw_size, raw_offset = struct.unpack_from("<IIII", data, section + 8)
            sections.append((rva, max(virtual_size, raw_size), raw_offset, raw_size))

        def offset(rva):
            for start, size, raw, raw_size in sections:
                if start <= rva < start + size and rva - start < raw_size:
                    value = raw + rva - start
                    if value < len(data):
                        return value
            raise ValueError("PE RVA 无法映射")

        def name_at(rva):
            start = offset(rva)
            end = data.find(b"\0", start, start + 512)
            if end < 0:
                raise ValueError("非法 PE DLL 名称")
            return data[start:end].decode("ascii")

        imports = set()
        for index, stride, name_index in ((1, 20, 3), (13, 32, 1)):
            if directory + index * 8 + 8 > optional + optional_size:
                continue
            rva, length = struct.unpack_from("<II", data, directory + index * 8)
            if not rva:
                continue
            start = offset(rva)
            for step in range(min(2048, length // stride + 1)):
                values = struct.unpack_from("<" + "I" * (stride // 4), data, start + step * stride)
                if not any(values):
                    break
                name_rva = values[name_index]
                if index == 13 and not values[0] & 1:
                    name_rva -= image_base
                imports.add(name_at(name_rva))
        return {"machine": machine, "is_dll": bool(flags & 0x2000), "imports": sorted(imports)}
    except (IndexError, struct.error, UnicodeDecodeError) as exc:
        raise ValueError("损坏的 PE 文件: " + str(path)) from exc


def verify_files(root, files, *, ignored=()):
    root = Path(root).resolve()
    errors, seen = [], set()
    for name, expected in files.items():
        try:
            rel = safe_relative(name)
            if name.casefold() in seen:
                raise ValueError("清单大小写冲突: " + name)
            seen.add(name.casefold())
            path = root.joinpath(*rel.parts)
            path.resolve().relative_to(root)
            if not path.is_file() or path.is_symlink():
                raise ValueError("文件缺失或不是普通文件: " + name)
            if path.stat().st_size != expected["size"] or sha256_file(path) != expected["sha256"]:
                raise ValueError("文件校验不匹配: " + name)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            errors.append(str(exc))
    for path in root.rglob("*"):
        if path.is_file() or path.is_symlink():
            name = path.relative_to(root).as_posix()
            if "__pycache__" in path.parts and path.suffix == ".pyc":
                continue
            if name not in files and name not in ignored:
                errors.append("未登记文件: " + name)
    return errors


def native_dependencies(native):
    """Trace Python extension/package DLLs; bin-only CLI helpers aren't roots."""
    by_name = {}
    for item in native:
        by_name.setdefault(Path(item["path"]).name.lower(), []).append(item)
    pending = [item for item in native if item["path"].split("/")[0].lower() not in ("bin", "scripts")]
    visited, external = set(), set()
    while pending:
        item = pending.pop()
        if item["path"] in visited:
            continue
        visited.add(item["path"])
        for name in item["imports"]:
            providers = by_name.get(name.lower())
            if providers:
                pending.extend(providers)
            else:
                external.add(name)
    return sorted(external), sorted(item["path"] for item in native if item["path"] not in visited)


def verify_libs(libs, *, check_runtime=False):
    libs = Path(libs)
    errors = []
    manifest_path = libs / "manifest.json"
    if not manifest_path.is_file():
        return {"ok": False, "errors": ["缺少 libs/manifest.json，请先运行 build_libs.py"]}
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("schema_version") != 1 or not manifest.get("files"):
            raise ValueError("依赖清单为空或格式不支持")
        errors += verify_files(libs, manifest["files"], ignored=("manifest.json", ".gitkeep"))
        target = manifest["target"]
        native = []
        for path in libs.rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            if path.suffix.lower() in (".exe", ".com", ".bat", ".cmd", ".ps1"):
                errors.append("依赖含禁止的可执行文件: " + str(path.relative_to(libs)))
            pe = inspect_pe(path)
            if pe:
                native.append(dict(pe, path=path.relative_to(libs).as_posix()))
                if not pe["is_dll"]:
                    errors.append("依赖含 PE 可执行程序: " + str(path.relative_to(libs)))
                if target["platform"] == "win_amd64" and pe["machine"] != 0x8664:
                    errors.append("原生库不是 AMD64: " + str(path.relative_to(libs)))
            elif target["platform"] == "win_amd64" and path.suffix.lower() in (".dll", ".pyd", ".so", ".dylib"):
                errors.append("原生库不符合 Windows PE 格式: " + str(path.relative_to(libs)))
        if not manifest.get("dependency_check", {}).get("ok"):
            errors.append("构建时依赖闭包检查未通过")
        if check_runtime:
            actual = "{}.{}".format(*sys.version_info[:2])
            if actual != target["python_version"] or platform.python_implementation() != "CPython" or struct.calcsize("P") != 8:
                errors.append("解释器不匹配，目标 CPython x64 " + target["python_version"] + "，当前 " + actual)
            if target["platform"] == "win_amd64" and (os.name != "nt" or platform.machine().lower() not in ("amd64", "x86_64")):
                errors.append("目标要求 Windows x64，当前系统不匹配")
        external, optional = native_dependencies(native)
        return {"ok": not errors, "errors": errors, "target": target,
                "package_count": len(manifest.get("packages", [])), "file_count": len(manifest["files"]),
                "native_files": native, "external_dlls": external, "unused_native_helpers": optional,
                "excluded": manifest.get("excluded", [])}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {"ok": False, "errors": [str(exc)]}


def verify_models(models, selection="all"):
    models = Path(models)
    try:
        manifest = json.loads((models / "manifest.json").read_text(encoding="utf-8"))
        names = ["primary", "fallback"] if selection == "all" else [selection]
        errors, checked = [], []
        for name in names:
            spec = manifest["models"][name]
            safe_relative(spec["filename"])
            path = models / spec["filename"]
            path.resolve().relative_to(models.resolve())
            if path.stat().st_size != spec["size"] or sha256_file(path) != spec["sha256"]:
                errors.append("模型大小或 SHA-256 不匹配: " + name)
            with path.open("rb") as stream:
                if stream.read(4) != b"GGUF":
                    errors.append("不是 GGUF: " + name)
            for filename, expected in spec.get("documents", {}).items():
                safe_relative(filename)
                document = models / filename
                if document.stat().st_size != expected["size"] or sha256_file(document) != expected["sha256"]:
                    errors.append("模型附属文档校验失败: " + filename)
            checked.append(name)
        return {"ok": not errors, "errors": errors, "checked": checked}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {"ok": False, "errors": [str(exc)]}


def verify_jdk(bundle):
    """Validate the optional, explicitly authorized Windows x64 portable JDK."""
    folder = Path(bundle) / "runtime/jdk17"
    if not folder.exists() and not folder.is_symlink():
        return {"ok": True, "bundled": False, "status": "没有随包 JDK，使用配置或系统中的 Java"}
    try:
        if folder.is_symlink():
            raise ValueError("随包 JDK 不能是符号链接")
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        files = manifest["files"]
        if (manifest.get("schema_version") != 1 or manifest.get("platform") != "win_amd64"
                or manifest.get("major") != 17 or not isinstance(files, dict)):
            raise ValueError("JDK 清单格式或目标版本不正确")
        required = {"bin/java.exe", "bin/javac.exe", "bin/server/jvm.dll", "lib/modules", "release", "legal/java.base/LICENSE"}
        if not required <= set(files):
            raise ValueError("JDK 清单缺少编译器、运行库、模块或许可证")
        errors = verify_files(folder, files, ignored=("manifest.json",))
        if errors:
            raise ValueError("; ".join(errors[:12]))
        declared_exes = manifest.get("executables", [])
        if not isinstance(declared_exes, list) or not all(isinstance(name, str) for name in declared_exes):
            raise ValueError("JDK 可执行文件清单不正确")
        exes = sorted(name for name in files if Path(name).suffix.lower() == ".exe")
        if sorted(declared_exes) != exes:
            errors.append("JDK EXE 清单与文件清单不一致")
        for name in files:
            if Path(name).suffix.lower() in (".exe", ".dll"):
                safe_relative(name)
                pe = inspect_pe(folder / name)
                if not pe or pe["machine"] != 0x8664 or pe["is_dll"] != name.lower().endswith(".dll"):
                    errors.append("JDK 原生文件不是预期的 Windows x64 PE: " + name)
        return {"ok": not errors, "bundled": True, "errors": errors, "version": manifest["version"],
                "platform": manifest["platform"], "file_count": len(files), "executables": exes}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {"ok": False, "bundled": True, "errors": [str(exc)]}


def scan_executables(bundle, *, jdk_check=None):
    """Allow portable Python and only the verified official JDK's listed EXEs."""
    bundle = Path(bundle)
    allowed = {"runtime/python311/python.exe"}
    jdk_check = verify_jdk(bundle) if jdk_check is None else jdk_check
    if jdk_check["ok"]:
        allowed.update("runtime/jdk17/" + name for name in jdk_check.get("executables", []))
    unexpected, present = [], []
    for path in bundle.rglob("*"):
        if path.is_file() and path.suffix.lower() in (".exe", ".com"):
            name = path.relative_to(bundle).as_posix()
            present.append(name)
            if name not in allowed:
                unexpected.append(name)
    return {"ok": not unexpected and jdk_check["ok"], "executables": sorted(present), "unexpected": unexpected}


def verify_runtime(bundle):
    folder = Path(bundle) / "runtime/python311"
    if not folder.exists():
        return {"ok": True, "status": "使用预装解释器，没有携带便携 Python"}
    try:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        errors = verify_files(folder, manifest["files"], ignored=("manifest.json",))
        if "python.exe" not in manifest["files"] or manifest.get("platform") != "win_amd64":
            errors.append("便携 Python 清单不完整或目标不是 Windows x64")
        return {"ok": not errors, "errors": errors, "version": manifest["version"], "platform": manifest["platform"]}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {"ok": False, "errors": [str(exc)]}


def main(argv=None):
    parser = argparse.ArgumentParser(description="离线核对依赖及模型的 SHA-256、目标版本和原生库架构")
    parser.add_argument("--bundle", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--models", choices=["none", "primary", "fallback", "all"], default="all")
    parser.add_argument("--check-runtime", action="store_true")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(argv)
    jdk = verify_jdk(args.bundle)
    report = {"libraries": verify_libs(args.bundle / "libs", check_runtime=args.check_runtime),
              "executables": scan_executables(args.bundle, jdk_check=jdk),
              "python_runtime": verify_runtime(args.bundle), "jdk_runtime": jdk}
    if args.models != "none":
        report["models"] = verify_models(args.bundle / "models", args.models)
    report["ok"] = all(value["ok"] for value in report.values())
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text + "\n", encoding="utf-8")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
