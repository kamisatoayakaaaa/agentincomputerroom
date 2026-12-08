#!/usr/bin/env python3
"""Offline real-model acceptance, isolated by model in child Python processes.

Development runs can establish model/Java behavior but never claim Windows
deployment acceptance. A child timeout/crash is reported rather than hidden.
"""

import argparse
import ctypes
import json
import os
import platform
import struct
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
from verify_bundle import scan_executables, verify_libs, verify_models, verify_runtime, verify_jdk


def native_prerequisites(libs, external_dlls):
    if os.name != "nt":
        return {"ok": False, "status": "not_windows", "errors": ["需要在 Windows 目标机执行 DLL/AVX2 检查"]}
    handles, missing = [], []
    try:
        for folder in [libs, libs / "bin", libs / "native", libs / "llama_cpp/lib"] + list(libs.glob("*.libs")):
            if folder.is_dir():
                handles.append(os.add_dll_directory(str(folder.resolve())))
        for name in external_dlls:
            try:
                ctypes.WinDLL(name)
            except OSError as exc:
                missing.append({"dll": name, "error": str(exc)})
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.IsProcessorFeaturePresent.argtypes = [ctypes.c_uint32]
        kernel.IsProcessorFeaturePresent.restype = ctypes.c_int
        avx2 = bool(kernel.IsProcessorFeaturePresent(40))
        return {"ok": not missing and avx2, "avx2": avx2, "missing_dlls": missing}
    finally:
        for handle in handles:
            handle.close()


def acceptance_tasks():
    from src.main import Task
    cases = BASE / "acceptance_cases"
    def read(name):
        return (cases / name).read_text(encoding="utf-8")
    return [
        ("fill", Task("fill", "完成 deposit：amount <= 0 时抛出 IllegalArgumentException，否则增加余额。",
                      {"BankAccount.java": read("bank/BankAccount.java")}, {"Client.java": read("bank/Client.java")}, "Client"), "BANK OK"),
        ("generate", Task("generate", "创建四个无 package 文件：Animal.java 为抽象类，声明 public abstract String speak()；Swimmer.java 为接口，声明 String swim()；Lion.java 继承 Animal，speak 返回 roar；Fish.java 继承 Animal 并实现 Swimmer，speak 返回 blub，swim 返回 swim。Lion 和 Fish 都有公开无参构造方法。不要生成测试类。",
                          tests={"OopTest.java": read("oop/OopTest.java")}, main_class="OopTest"), "OOP OK"),
        ("repair", Task("repair", "Counter.increment(int value) 返回 value + 1，修复现有编译错误。",
                        {"Counter.java": read("repair/Counter.java")}, {"CounterTest.java": read("repair/CounterTest.java")}, "CounterTest"), "REPAIR OK"),
    ]


def run_worker(bundle, model_name, report_path):
    from src.main import OfflineJavaAgent, load_config
    from src.java_runner import JavaRunner
    from src.llm_engine import LLMEngine
    config = load_config(bundle / "config.json")
    if config.get("chat_template") == "qwen3.5":
        from src.chat_acceptance import run_general_worker
        return run_general_worker(bundle, model_name, report_path)
    config["java"]["auto_run_main"] = True
    runner = JavaRunner.from_config(bundle / "config.json")
    engine = LLMEngine(bundle, config)
    engine.switch_model(model_name)
    started = time.monotonic()
    report = {"model": model_name, "model_file": str(engine.model_path), "cases": [], "ok": False,
              "cpu_only": True, "n_threads": engine.n_threads, "n_ctx": engine.n_ctx}
    try:
        workspace = report_path.parent / (model_name + "-tasks")
        agent = OfflineJavaAgent(engine, runner, workspace, max_retries=config["max_retries"], max_java_files=config["max_java_files"])
        for name, task, expected in acceptance_tasks():
            task.run_tests = True
            tick = time.monotonic()
            print("START " + model_name + " / " + name, flush=True)
            result = agent.run(task, on_status=lambda message: print(message, flush=True))
            stdout = ""
            if result.validation and task.main_class in result.validation.runs:
                stdout = result.validation.runs[task.main_class].stdout.strip()
            accepted = result.ok and result.status == "passed" and stdout == expected
            entry = {"mode": name, "ok": accepted, "status": result.status, "seconds": round(time.monotonic() - tick, 3),
                     "generations": result.generation_count, "repairs": result.repairs_used, "task_dir": str(result.task_dir),
                     "stdout": stdout, "diagnostics": result.diagnostics}
            report["cases"].append(entry)
            report["seconds"] = round(time.monotonic() - started, 3)
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print("RESULT " + json.dumps(entry, ensure_ascii=False), flush=True)
            if result.status in ("error", "cancelled"):
                break
        report["ok"] = len(report["cases"]) == 3 and all(case["ok"] for case in report["cases"])
    finally:
        engine.close()
        report["seconds"] = round(time.monotonic() - started, 3)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if report["ok"] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description="离线验收：完整性、DLL/AVX2、真实通用模型与多轮对话")
    parser.add_argument("--bundle", type=Path, default=BASE)
    parser.add_argument("--model", choices=("fallback", "primary", "all"), default="fallback")
    parser.add_argument("--development", action="store_true", help="开发机测试，结果不算 Windows 部署验收")
    parser.add_argument("--timeout", type=float, default=900, help="每个模型子进程的总超时秒数")
    parser.add_argument("--report-dir", type=Path)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--worker-report", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    bundle = args.bundle.resolve()
    if args.timeout <= 0 or not args.timeout < float("inf"):
        parser.error("--timeout 必须为有限正数")
    if args.worker:
        if not args.worker_report or args.model == "all":
            parser.error("worker 需要单个模型和结果路径")
        return run_worker(bundle, args.model, args.worker_report.resolve())
    report_dir = args.report_dir or bundle / "acceptance-reports" / datetime.now().strftime("%Y%m%d-%H%M%S")
    report_dir = report_dir.resolve()
    report_dir.mkdir(parents=True, exist_ok=False)
    report = {"scope": "development" if args.development else "windows_deployment", "utc": datetime.now(timezone.utc).isoformat(),
              "python": sys.version, "executable": sys.executable, "os": platform.platform(), "machine": platform.machine(),
              "checks": {}, "models": [], "ok": False, "windows_accepted": False}
    checks = report["checks"]
    print("检查依赖文件与模型校验值……", flush=True)
    checks["libraries"] = verify_libs(bundle / "libs", check_runtime=True)
    checks["models"] = verify_models(bundle / "models", args.model)
    checks["portable_jdk"] = verify_jdk(bundle)
    checks["executables"] = scan_executables(bundle, jdk_check=checks["portable_jdk"])
    checks["portable_python"] = verify_runtime(bundle)
    if not args.development:
        checks["windows_python"] = {"ok": os.name == "nt" and sys.version_info[:2] == (3, 11) and struct.calcsize("P") == 8}
        checks["native_prerequisites"] = native_prerequisites(bundle / "libs", checks["libraries"].get("external_dlls", []))
    if all(check["ok"] for check in checks.values()):
        for model in ("fallback", "primary") if args.model == "all" else [args.model]:
            output = report_dir / (model + ".json")
            log = report_dir / (model + ".log")
            command = [sys.executable, "-B", "-X", "utf8", "-I", "-S", str(Path(__file__).resolve()), "--worker", "--bundle", str(bundle),
                       "--model", model, "--worker-report", str(output)]
            print("开始真实模型测试: {}，日志 {}".format(model, log), flush=True)
            timed_out = False
            with log.open("wb") as stream:
                process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT, shell=False)
                try:
                    process.wait(timeout=args.timeout)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    process.kill()
                    process.wait()
                except BaseException:
                    process.kill()
                    process.wait()
                    raise
            result = json.loads(output.read_text(encoding="utf-8")) if output.is_file() else {"ok": False, "model": model, "error": "子进程未生成结果，请检查日志"}
            result.update(returncode=process.returncode, timed_out=timed_out, log=str(log))
            result["ok"] = result["ok"] and process.returncode == 0 and not timed_out
            report["models"].append(result)
            print("模型 {}: {}".format(model, "PASS" if result["ok"] else "FAIL"), flush=True)
        report["ok"] = bool(report["models"]) and all(model["ok"] for model in report["models"])
        report["quality_ok"] = report["ok"] and all(model.get("quality_ok", model["ok"]) for model in report["models"])
        report["windows_accepted"] = report["ok"] and not args.development
    path = report_dir / "acceptance.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("验收记录: " + str(path), flush=True)
    if not report["ok"]:
        print("验收未通过；请查看记录中的具体失败项。")
    elif args.development:
        print("开发机真实模型测试通过；Windows 机房验收仍待执行。")
    else:
        print("所选模型的 Windows 加载与运行验收通过。")
    if report["ok"] and not report.get("quality_ok", True):
        print("部分回答未通过内容检查；失败样例保留在记录中，运行成功不代表回答正确。")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
