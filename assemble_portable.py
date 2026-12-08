#!/usr/bin/env python3
"""Assemble a clean portable folder from a successful Windows validation artifact."""
import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "usb_dist"))
from verify_bundle import safe_relative, sha256_file, verify_libs, verify_runtime, verify_jdk, verify_models, scan_executables
from package_release import source_files


def verified_application_bytes(path, expected):
    """Preserve the exact Windows-tested bytes despite Git's checkout EOL rules."""
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() == expected:
        return data
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("应用文件与验收记录不一致: " + str(path)) from None
    lf = data.replace(b"\r\n", b"\n")
    for candidate in (lf, lf.replace(b"\n", b"\r\n")):
        if hashlib.sha256(candidate).hexdigest() == expected:
            return candidate
    raise ValueError("应用文件与验收记录不一致: " + str(path))


def extract_component(archive, destination, expected):
    if archive.stat().st_size != expected["size"] or sha256_file(archive) != expected["sha256"]:
        raise ValueError("验证组件与验收记录不一致: " + archive.name)
    with zipfile.ZipFile(archive) as stream:
        seen = set()
        for info in stream.infolist():
            if info.is_dir():
                continue
            name = safe_relative(info.filename).as_posix()
            if name.casefold() in seen or (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError("组件内有重复路径或符号链接")
            seen.add(name.casefold())
            path = destination / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with stream.open(info) as source, path.open("wb") as target:
                shutil.copyfileobj(source, target)


def assemble(validation, jdk_bundle, output, models=None):
    validation, output = Path(validation).resolve(), Path(output).resolve()
    proof = json.loads((validation / "windows-portable.json").read_text(encoding="utf-8"))
    if not proof.get("ok") or not proof.get("application_files"):
        raise ValueError("需要成功且含应用哈希的 Windows 便携验收记录")
    application = {}
    for name, digest in proof["application_files"].items():
        path = ROOT / "usb_dist" / safe_relative(name)
        application[name] = verified_application_bytes(path, digest)
    jdk_check = verify_jdk(jdk_bundle)
    if not jdk_check.get("ok") or not jdk_check.get("bundled"):
        raise ValueError("便携 JDK 校验失败")
    if models and not verify_models(models, "all")["ok"]:
        raise ValueError("模型目录校验失败")
    if output.exists():
        raise ValueError("输出目录已存在，拒绝覆盖: " + str(output))
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".assemble-", dir=output.parent) as temporary:
        stage = Path(temporary) / "bundle"
        stage.mkdir()
        for name, source in source_files().items():
            if name.startswith("usb_dist/"):
                target = stage / name[len("usb_dist/"):]
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
        for name, data in application.items():
            (stage / safe_relative(name)).write_bytes(data)
        for name in ("download_models.py", "bootstrap_jdk.py", "THIRD_PARTY_NOTICES.md"):
            shutil.copy2(ROOT / name, stage / name)
        (stage / "docs").mkdir(exist_ok=True)
        shutil.copy2(ROOT / "docs/MODELS.md", stage / "docs/MODELS.md")
        for component, folder in (("validated-libs.zip", "libs"), ("validated-python311.zip", "runtime/python311")):
            extract_component(validation / component, stage / folder, proof["components"][component])
        shutil.copytree(Path(jdk_bundle) / "runtime/jdk17", stage / "runtime/jdk17")
        if models:
            metadata = json.loads((Path(models) / "manifest.json").read_text(encoding="utf-8"))
            names = {"manifest.json"}
            for spec in metadata["models"].values():
                names.add(spec["filename"])
                names.update(spec.get("documents", {}))
            for name in sorted(names):
                source, target = Path(models) / safe_relative(name), stage / "models" / safe_relative(name)
                target.parent.mkdir(parents=True, exist_ok=True)
                # Immutable verified weights may share an inode on the preparation disk.
                try:
                    if source.suffix == ".gguf":
                        os.link(source, target)
                    else:
                        shutil.copy2(source, target)
                except OSError:
                    shutil.copy2(source, target)
        evidence = stage / "validation"
        evidence.mkdir()
        for name in ("windows-portable.json", "portable-gui.json", "portable-environment.log", "portable-run-bat.log"):
            if (validation / name).is_file():
                shutil.copy2(validation / name, evidence / name)
        if (validation / "acceptance").is_dir():
            shutil.copytree(validation / "acceptance", evidence / "acceptance")
        checks = {"libraries": verify_libs(stage / "libs"), "python": verify_runtime(stage), "jdk": verify_jdk(stage)}
        checks["executables"] = scan_executables(stage, jdk_check=checks["jdk"])
        if models:
            checks["models"] = verify_models(stage / "models", "all")
        if not all(value["ok"] for value in checks.values()):
            raise ValueError("组装后校验失败: " + json.dumps(checks, ensure_ascii=False))
        (evidence / "assembly-integrity.json").write_text(json.dumps(checks, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        inventory = {p.relative_to(stage).as_posix(): {"size": p.stat().st_size, "sha256": sha256_file(p)}
                     for p in sorted(stage.rglob("*")) if p.is_file()}
        (stage / "delivery-manifest.json").write_text(json.dumps({"version": (stage / "VERSION").read_text().strip(),
               "source_commit": proof["source_commit"], "windows_ci_scope": proof["scope"], "files": inventory},
               ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        stage.rename(output)
    return {"output": str(output), "files": len(inventory), "bytes": sum(value["size"] for value in inventory.values()),
            "models_included": bool(models), "source_commit": proof["source_commit"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validation-dir", type=Path, required=True)
    parser.add_argument("--jdk-bundle", type=Path, default=ROOT / "usb_dist")
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(assemble(args.validation_dir, args.jdk_bundle, args.output, args.model_dir), indent=2))
        return 0
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        print("组装失败：" + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
