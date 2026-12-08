"""Offline portable Python + AVX2 repair. No system Python or drive letters."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path, PurePosixPath

KIT = Path(__file__).resolve().parent


def digest(path):
    sha = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def metadata(path):
    return {"size": Path(path).stat().st_size, "sha256": digest(path)}


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def safe_name(name):
    path = PurePosixPath(name)
    if (not name or "\\" in name or ":" in name or path.is_absolute()
            or any(p in ("", ".", "..") or p.endswith((" ", ".")) for p in name.split("/"))):
        raise ValueError("不安全的补充包路径: " + name)
    return path


def find_target(kit, explicit=None):
    def is_agent(p):
        return all((p / name).is_file() for name in ("config.json", "launch.py", "web_server.py"))
    kit = Path(kit).resolve()
    if explicit:
        target = Path(explicit).resolve()
    else:
        candidates = [p for p in kit.parent.iterdir() if p.is_dir() and is_agent(p)]
        # Windows "Extract All" can add a wrapper with the archive's name.
        if not candidates and kit.parent.name == kit.name:
            candidates = [p for p in kit.parent.parent.iterdir() if p.is_dir() and is_agent(p)]
        if len(candidates) != 1:
            raise ValueError("请把补充包与唯一的 Agent 文件夹放在桌面同一层；也可将 Agent 文件夹拖到 repair_and_start.bat 上。")
        target = candidates[0].resolve()
    if not is_agent(target):
        raise ValueError("所选目录不是 Agent 文件夹: " + str(target))
    if target == kit or target in kit.parents or kit in target.parents:
        raise ValueError("补充包必须放在 Agent 文件夹旁边，不能放进 Agent 内。")
    for name in ("runtime", "runtime/python311", "libs", "src", "src/llm_engine.py",
                 "DELIVERY-MANIFEST.json", "DELIVERY-VERIFICATION.json", "CPU-REPAIR.json"):
        if (target / name).is_symlink():
            raise ValueError("修复目标不能是符号链接: " + name)
    return target


def unpack(kit, stage):
    manifest = read_json(kit / "kit-manifest.json")
    if manifest.get("schema_version") != 1:
        raise ValueError("补充包清单版本不支持")
    for name, expected in manifest["files"].items():
        safe_name(name)
        if metadata(kit / name) != expected:
            raise ValueError("补充包文件损坏，请重新复制: " + name)
    expected = manifest["payload_files"]
    required = {"runtime/python311/python.exe", "runtime/python311/python311.dll",
                "runtime/python311/python311._pth", "libs/manifest.json", "src/llm_engine.py"}
    if not required <= set(expected):
        raise ValueError("补充包缺少必要文件")
    with zipfile.ZipFile(kit / "payload.zip") as archive:
        seen = set()
        members = archive.infolist()
        for member in members:
            name = member.filename
            safe_name(name)
            if (name.casefold() in seen or name not in expected
                    or not (name.startswith(("libs/", "runtime/python311/")) or name == "src/llm_engine.py")
                    or (member.external_attr >> 16) & 0o170000 == 0o120000
                    or member.file_size != expected[name]["size"]):
                raise ValueError("补充包内容不符合清单: " + name)
            seen.add(name.casefold())
        if len(members) != len(expected):
            raise ValueError("补充包文件数量不符")
        for member in members:
            destination = stage / member.filename
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, destination.open("wb") as output:
                shutil.copyfileobj(source, output)
            if metadata(destination) != expected[member.filename]:
                raise ValueError("补充包解压校验失败: " + member.filename)
    return manifest


def model_path(target):
    target = Path(target).resolve()
    config = read_json(target / "config.json")
    for key in ("fallback_model_path", "model_path"):
        value = config.get(key)
        if value:
            path = (target / value).resolve()
            if target / "models" not in path.parents:
                continue
            if path.is_file():
                with path.open("rb") as stream:
                    if stream.read(4) == b"GGUF":
                        return path
    raise ValueError("Agent 的 models/ 中缺少配置指定的 GGUF，请完整复制原 Agent 文件夹。")


def cpu_info():
    result = {"logical_cpus": os.cpu_count()}
    if os.name == "nt":
        import ctypes
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            result["name"] = winreg.QueryValueEx(key, "ProcessorNameString")[0]
        function = ctypes.windll.kernel32.IsProcessorFeaturePresent
        result["avx2_os_reported"] = bool(function(40))
        result["avx512_os_reported"] = bool(function(41))
    return result


def probe(root, model, kit=KIT):
    env = dict(os.environ)
    # Upstream accepts these overrides; never inherit another installation's DLL.
    for name in ("LLAMA_CPP_LIB_PATH", "MTMD_CPP_LIB", "PYTHONPATH", "PYTHONHOME"):
        env.pop(name, None)
    env["PYTHONIOENCODING"] = "utf-8"
    command = [str(root / "runtime/python311/python.exe"), "-B", "-I", "-S",
               str(kit / "probe.py"), str(root), str(model)]
    try:
        process = subprocess.run(command, cwd=str(root), env=env, shell=False,
                                 capture_output=True, timeout=180)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("模型验证超过 180 秒，原文件未替换。请关闭旧 Agent 后重试。") from exc
    stdout, stderr = (value.decode("utf-8", errors="replace") for value in (process.stdout, process.stderr))
    (kit / "last-probe.log").write_text(stdout + "\n" + stderr, encoding="utf-8")
    if process.returncode:
        code = process.returncode & 0xffffffff
        hint = "CPU 非法指令，当前依赖仍不兼容。" if code == 0xc000001d else "原生库或模型验证失败。"
        raise RuntimeError("{} 返回码 {} (0x{:08X})，详见 last-probe.log。\n{}".format(
            hint, process.returncode, code, stderr[-1500:]))
    for line in reversed(stdout.splitlines()):
        if line.startswith("PROBE_RESULT="):
            report = json.loads(line[len("PROBE_RESULT="):])
            if report.get("ok"):
                return report
    raise RuntimeError("模型验证没有成功报告，请查看 last-probe.log。")


def install(stage, target, report):
    """Replace complete DLL trees, preserving models/JDK/config/chats; rollback on error."""
    write_json(stage / "CPU-REPAIR.json", report)
    replacements = ["runtime/python311", "libs", "src/llm_engine.py", "CPU-REPAIR.json"]
    verification = target / "DELIVERY-VERIFICATION.json"
    if verification.is_file():
        updated = read_json(verification)
        updated["cpu_repair"] = report
        write_json(stage / verification.name, updated)
        replacements.append(verification.name)
    manifest_path = target / "DELIVERY-MANIFEST.json"
    if manifest_path.is_file():
        manifest = read_json(manifest_path)
        files = manifest["files"]
        for name in list(files):
            if name.startswith(("runtime/python311/", "libs/")) or name in replacements:
                del files[name]
        for path in stage.rglob("*"):
            if path.is_file():
                files[path.relative_to(stage).as_posix()] = metadata(path)
        manifest["cpu_repair"] = {"cpu_profile": "AVX2", "date": report["date"]}
        write_json(stage / manifest_path.name, manifest)
        replacements.append(manifest_path.name)
    backup = Path(tempfile.mkdtemp(prefix=target.name + "-backup-", dir=str(target.parent)))
    moved, installed = [], []
    try:
        for name in replacements:
            destination = target / name
            saved = backup / name
            saved.parent.mkdir(parents=True, exist_ok=True)
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                destination.rename(saved)
                moved.append(name)
            (stage / name).rename(destination)
            installed.append(name)
    except OSError:
        for name in reversed(installed):
            (target / name).rename(stage / name)
        for name in reversed(moved):
            (backup / name).rename(target / name)
        raise RuntimeError("无法替换文件，已恢复旧文件。请关闭旧 Agent 的终端窗口后重试。备份目录: " + str(backup)) from None
    return backup


def repair(kit, target, *, probe_fn=None):
    kit, target = Path(kit).resolve(), Path(target).resolve()
    print("[1/3] 校验并解压独立 Python 与 AVX2 依赖……", flush=True)
    with tempfile.TemporaryDirectory(prefix=".agent-repair-", dir=str(target.parent)) as folder:
        stage = Path(folder)
        manifest = unpack(kit, stage)
        if probe_fn is not None:
            print("[2/3] 用新环境运行真实模型，请稍候……", flush=True)
            result = probe_fn(stage, model_path(target), kit)
        else:
            print("[2/3] 按要求跳过模型测试，直接安装。", flush=True)
            result = {"ok": None, "skipped": True, "reason": "用户选择快速安装，不进行模型测试"}
        report = {"date": time.strftime("%Y-%m-%d %H:%M:%S"), "cpu_profile": "AVX2",
                  "cpu": cpu_info(), "probe": result, "build": manifest.get("build", {})}
        print("[3/3] 文件校验通过，备份并替换 Python 和依赖……", flush=True)
        backup = install(stage, target, report)
    return report, backup


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("target", nargs="?")
    parser.add_argument("--diagnose", action="store_true")
    parser.add_argument("--launch", action="store_true")
    parser.add_argument("--test-model", action="store_true")
    args = parser.parse_args(argv)
    try:
        if sys.platform != "win32":
            raise RuntimeError("此补充包用于 Windows x64，请在机房 Windows 电脑运行。")
        target = find_target(KIT, args.target)
        print("Agent: " + str(target), flush=True)
        if args.diagnose:
            report = {"cpu": cpu_info(), "probe": probe(target, model_path(target))}
        else:
            report, backup = repair(KIT, target, probe_fn=probe if args.test_model else None)
            print("修复完成。旧环境备份: " + str(backup), flush=True)
            print("以后双击 Agent 内的 run.bat 即可；不再需要 U 盘或补充包。", flush=True)
        write_json(KIT / "last-result.json", report)
        if args.launch:
            subprocess.Popen([str(target / "runtime/python311/python.exe"), "-B", "-I", "-S",
                              str(target / "launch.py")], cwd=str(target), shell=False,
                             creationflags=subprocess.CREATE_NEW_CONSOLE)
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, zipfile.BadZipFile) as exc:
        message = "操作未完成: " + str(exc)
        print(message, flush=True)
        (KIT / "last-error.txt").write_text(message + "\n", encoding="utf-8")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
