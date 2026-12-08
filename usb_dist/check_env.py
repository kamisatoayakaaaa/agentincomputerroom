#!/usr/bin/env python3
"""Offline readiness probe, normally completing within a 10-second budget.

No package install, model load, privilege elevation, or network access occurs.
The native import runs in a child Python to contain crashes and timeouts.
"""

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
LIBS_DIR = BASE_DIR / "libs"
sys.path.insert(0, str(LIBS_DIR))
sys.path.insert(1, str(BASE_DIR))

import argparse
import ctypes
import json
import math
import os
import platform
import struct
import subprocess
import time
from typing import Optional, Tuple

from src.java_runner import JavaRunner, resolve_jdk_tool, run_command


# -I -S removes user PYTHONPATH and global/user site-packages so missing
# bundled dependencies cannot be masked by a system Python installation.
_LLAMA_PROBE = r'''
import importlib
import importlib.util
import json
import os
import sys
from pathlib import Path
libs = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(libs))
handles = []
if os.name == "nt" and hasattr(os, "add_dll_directory"):
    folders = [libs, libs / "bin", libs / "native", libs / "llama_cpp", libs / "llama_cpp" / "lib"]
    folders += list(libs.glob("*.libs"))
    for folder in folders:
        if folder.is_dir():
            handles.append(os.add_dll_directory(str(folder)))
spec = importlib.util.find_spec("llama_cpp")
if spec is None or not spec.origin:
    raise ImportError("libs/ 中没有可用的 llama_cpp")
try:
    Path(spec.origin).resolve().relative_to(libs)
except ValueError:
    raise ImportError("llama_cpp 来自全局环境，而不是随 U 盘携带的 libs/")
module = importlib.import_module("llama_cpp")
if not callable(getattr(module, "Llama", None)):
    raise ImportError("llama_cpp 缺少 Llama API，请检查依赖包完整性")
print("LLAMA_PROBE=" + json.dumps({"version": getattr(module, "__version__", "unknown"),
                                    "path": module.__file__}, ensure_ascii=True))
'''


def available_memory() -> Tuple[Optional[int], Optional[int]]:
    """Return available/total physical bytes without spawning utilities."""
    if os.name == "nt":
        class MemoryStatus(ctypes.Structure):
            _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
                (name, ctypes.c_uint64) for name in (
                    "total_phys", "avail_phys", "total_page", "avail_page",
                    "total_virtual", "avail_virtual", "avail_extended")
            ]
        status = MemoryStatus()
        status.length = ctypes.sizeof(status)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        query = kernel32.GlobalMemoryStatusEx
        query.argtypes = [ctypes.POINTER(MemoryStatus)]
        query.restype = ctypes.c_int
        if query(ctypes.byref(status)):
            return status.avail_phys, status.total_phys
        return None, None
    try:
        page = os.sysconf("SC_PAGE_SIZE")
        return page * os.sysconf("SC_AVPHYS_PAGES"), page * os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, OSError, ValueError):
        return None, None


def probe_llama(libs: Path, timeout: float) -> Tuple[bool, str]:
    try:
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", "-I", "-S", "-c", _LLAMA_PROBE, str(libs)],
                                stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=timeout, shell=False)
    except subprocess.TimeoutExpired:
        return False, "llama_cpp 导入超时；子 Python 已终止。"
    except OSError as exc:
        return False, "无法启动原生库探测: " + str(exc)
    stdout = result.stdout.decode("utf-8", errors="replace")
    if result.returncode == 0:
        for line in reversed(stdout.splitlines()):
            if line.startswith("LLAMA_PROBE="):
                try:
                    info = json.loads(line[len("LLAMA_PROBE="):])
                    return True, "llama_cpp {}，位置: {}".format(info["version"], info["path"])
                except (ValueError, KeyError, TypeError):
                    break
        return False, "原生库探测没有返回有效结果。"
    error = result.stderr.decode("utf-8", errors="replace").strip()
    detail = "\n".join(error.splitlines()[-6:])[-1600:]
    return False, "llama_cpp 导入失败，子进程返回码 {}\n{}".format(result.returncode, detail or stdout[-1600:])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="离线检查 Python / JDK / 内存 / llama_cpp 原生库")
    parser.add_argument("--config", type=Path, default=BASE_DIR / "config.json")
    parser.add_argument("--timeout", type=float, default=10, help="整体验机时间预算，默认 10 秒")
    parser.add_argument("--skip-llama", action="store_true", help="仅供开发：跳过原生库检查，不代表部署就绪")
    parser.add_argument("--java", action="store_true", help="额外检查可选 JDK；通用聊天不需要 Java")
    args = parser.parse_args(argv)
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout 必须是正数")
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    started = time.monotonic()
    deadline = started + args.timeout
    failures = []

    def report(ok, title, detail):
        print("[{}] {}: {}".format("OK" if ok else "FAIL", title, detail), flush=True)
        if not ok:
            failures.append(title)

    bits = struct.calcsize("P") * 8
    report(sys.version_info >= (3, 9) and bits == 64, "Python",
           "{} / {} 位 / {}\n     {}".format(platform.python_version(), bits, platform.machine(), sys.executable))
    print("[INFO] 系统: {} {}".format(platform.system(), platform.release()))
    if os.name != "nt":
        print("[WARN] 当前不是 Windows；此结果仅用于开发，不能代替目标机验机。")
    elif platform.machine().lower() not in ("amd64", "x86_64"):
        report(False, "CPU 架构", "部署要求 Windows x64；当前为 " + platform.machine())
    print("[INFO] CPU 逻辑核心数: {}；实际线程数从 config.json 读取。".format(os.cpu_count() or "未知"))
    try:
        available, total = available_memory()
    except (OSError, AttributeError):
        available = total = None
    if available is None:
        print("[WARN] 无法通过标准库查询可用物理内存；Windows 目标机会调用 GlobalMemoryStatusEx。")
    else:
        print("[INFO] 物理内存: 可用 {:.2f} GiB / 总计 {:.2f} GiB".format(available / 2**30, total / 2**30))
    try:
        config = json.loads(args.config.read_text(encoding="utf-8-sig"))
        print("[INFO] 配置: {}；n_threads={}；n_ctx={}".format(
            args.config.resolve(), config.get("n_threads"), config.get("n_ctx")))
    except (OSError, ValueError, TypeError) as exc:
        report(False, "配置", str(exc))
        return 1

    java_commands = []
    if args.java:
        try:
            runner = JavaRunner.from_config(args.config)
            java_commands = [("javac", runner.javac_path), ("java", runner.java_path)]
        except (OSError, ValueError) as exc:
            report(False, "可选 JDK", str(exc))
    else:
        print("[INFO] 通用聊天无需 JDK；需要时加 --java 单独检查。")
    for label, command in java_commands:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            report(False, label, "整体验机时间预算已耗尽")
            continue
        try:
            resolved = resolve_jdk_tool(command)
            result = run_command([resolved, "-version"], cwd=BASE_DIR,
                                 timeout=min(3, remaining), max_output_chars=2000)
            detail = (result.stdout + "\n" + result.stderr).strip()
            if result.timed_out:
                detail = "版本查询超时"
            report(result.ok, label, detail or result.error or "未返回版本")
            print("     路径: " + resolved)
        except (OSError, ValueError) as exc:
            report(False, label, str(exc))

    if args.skip_llama:
        print("[SKIP] llama_cpp: 开发模式主动跳过，未验证 DLL/PYD 加载。")
    else:
        remaining = deadline - time.monotonic()
        ok, detail = (probe_llama(LIBS_DIR, remaining) if remaining > 0
                      else (False, "整体验机时间预算已耗尽"))
        report(ok, "原生依赖", detail)
        if not ok:
            print("[INFO] 请核对 Windows x64 wheel、Python 主/次版本、依赖 DLL 和机房执行策略；"
                  "仅凭导入失败不能判定为策略拦截。")

    for key in ("model_path", "fallback_model_path"):
        value = config.get(key)
        if isinstance(value, str) and value:
            model = Path(value)
            if not model.is_absolute():
                model = args.config.resolve().parent / model
            print("[{}] {}: {}".format("INFO" if model.is_file() else "WARN", key,
                                      str(model) if model.is_file() else "文件尚未放入 " + str(model)))
        else:
            print("[WARN] {} 未配置".format(key))
    print("[INFO] 耗时 {:.2f} 秒；未加载 GGUF，未验证 AVX2 指令执行或实际推理。".format(time.monotonic() - started))
    if failures:
        print("检查未通过: " + "、".join(failures))
        return 1
    print("开发检查完成（已跳过原生库）。" if args.skip_llama else "环境基础检查通过；请另行验证模型加载和实际推理。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
