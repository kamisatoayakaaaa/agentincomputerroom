"""Assemble a small offline repair kit from verified Windows payloads."""
import argparse
import json
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "usb_dist"))
from verify_bundle import verify_libs, verify_runtime
from support_kit.repair import metadata, write_json


def build(bundle, libs, evidence, output):
    bundle, libs, evidence, output = map(lambda p: Path(p).resolve(), (bundle, libs, evidence, output))
    for report in (verify_runtime(bundle), verify_libs(libs)):
        if not report["ok"]:
            raise ValueError(str(report["errors"]))
    report_name = "windows-smoke.json" if (evidence / "windows-smoke.json").is_file() else "build-report.json"
    smoke = json.loads((evidence / report_name).read_text())
    manifest = json.loads((libs / "manifest.json").read_text())
    wheel = next(p for p in manifest["packages"] if p["name"].replace("_", "-").lower() == "llama-cpp-python")
    if smoke["wheel_sha256"] != wheel["sha256"]:
        raise ValueError("构建记录与待打包 wheel 不匹配")
    output.mkdir(parents=True, exist_ok=False)
    shutil.copytree(bundle / "runtime/python311", output / "python311")
    (output / "python311/python311._pth").write_text("python311.zip\n.\n..\n", encoding="ascii")
    boot_manifest = json.loads((output / "python311/manifest.json").read_text())
    boot_manifest["files"]["python311._pth"] = metadata(output / "python311/python311._pth")
    write_json(output / "python311/manifest.json", boot_manifest)
    for name in ("repair.py", "probe.py"):
        shutil.copyfile(ROOT / "support_kit" / name, output / name)
    for name, flags in (("repair_and_start.bat", "--launch"), ("diagnose.bat", "--diagnose")):
        body = ('@echo off\nsetlocal\nchcp 65001 >nul\n'
                '"%~dp0python311\\python.exe" -B -I -S "%~dp0repair.py" ' + flags + ' %*\n'
                'set "REPAIR_EXIT=%ERRORLEVEL%"\npause\nexit /b %REPAIR_EXIT%\n')
        (output / name).write_bytes(body.replace("\n", "\r\n").encode("ascii"))
    payload = {}
    with zipfile.ZipFile(output / "payload.zip", "w", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as archive:
        for source, prefix in ((bundle / "runtime/python311", "runtime/python311"), (libs, "libs")):
            for path in sorted(source.rglob("*")):
                if path.is_file():
                    name = prefix + "/" + path.relative_to(source).as_posix()
                    payload[name] = metadata(path)
                    archive.write(path, name)
        source = ROOT / "usb_dist/src/llm_engine.py"
        name = "src/llm_engine.py"
        payload[name] = metadata(source)
        archive.write(source, name)
    readme = '''Python 3.11 + 八代酷睿 i5 AVX2 修复补充包

修复 Windows 0xC000001D / -1073741795 非法指令错误。
内含 Python 3.11.9 x64、AVX2 推理库及所需运行库。不需要安装、联网或管理员权限。

操作：
1. 关闭旧 Agent 的终端窗口。
2. 把原 Agent 和本补充包完整复制到 Windows 桌面，同一层放置：
   桌面/
     agentincomputerroom-0.5.0/
     python311-support/
3. 双击 python311-support/repair_and_start.bat。
   校验文件后直接备份并替换 Python、libs，然后启动聊天界面。
   按用户要求，快速安装不执行模型推理测试。
4. 修复后，以后只需双击 Agent 文件夹中的 run.bat。
   此时可以拔掉 U 盘；也不再需要补充包。请勿仅复制快捷方式。

不要把补充包放进 Agent 内部。如旁边有多个 Agent，可以把目标 Agent 文件夹拖到
repair_and_start.bat 上。原来的模型、JDK、配置、聊天记录均保留。
旧环境备份在 Agent 旁边的 *-backup-* 文件夹。

遇到问题：双击 diagnose.bat；查看 last-error.txt、last-probe.log、last-result.json。
0xC000001D 属于 CPU 非法指令，不等于没有安装 Python。
Windows 构建验证情况见 build-evidence；机房模型测试默认跳过。
需要测试时可双击 diagnose.bat，它会运行真实模型并保存结果。
请完整保留各目录中的许可证与来源记录。
'''
    (output / "README.txt").write_text(readme, encoding="utf-8-sig")
    for name in (report_name, "CMakeCache.txt", "upstream-commit.txt", "llama-commit.txt"):
        if not (evidence / name).is_file():
            continue
        destination = output / "build-evidence" / name
        destination.parent.mkdir(exist_ok=True)
        shutil.copyfile(evidence / name, destination)
    files = {p.relative_to(output).as_posix(): metadata(p) for p in sorted(output.rglob("*")) if p.is_file()}
    write_json(output / "kit-manifest.json", {"schema_version": 1, "files": files,
                                              "payload_files": payload, "build": smoke})
    print(json.dumps({"output": str(output), "files": len(files) + 1,
                      "bytes": sum(p.stat().st_size for p in output.rglob("*") if p.is_file())}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("bundle", "libs", "evidence", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    build(**vars(parser.parse_args()))
