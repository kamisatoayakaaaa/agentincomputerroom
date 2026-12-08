"""Build and exercise the complete portable bundle on Windows, after relocation."""
import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(1, str(ROOT / "usb_dist"))
import bootstrap_jdk
import bootstrap_msvc
import bootstrap_python
import build_libs
import download_models
from verify_bundle import sha256_file

OUT = ROOT / "out"
ARTIFACT = ROOT / ".build/compat-artifact"
DEPENDENCIES = ["numpy==2.4.6", "diskcache==5.6.3", "jinja2==3.1.6",
                "MarkupSafe==3.0.4", "typing_extensions==4.16.0"]


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def prepare():
    if sys.platform != "win32" or sys.version_info[:2] != (3, 11):
        raise RuntimeError("This integration test requires Windows x64 CPython 3.11")
    OUT.mkdir(exist_ok=True)
    wheel = next(ARTIFACT.glob("*.whl"))
    proof = json.loads((ARTIFACT / "windows-smoke.json").read_text())
    assert proof["ok"] and sha256_file(wheel) == proof["wheel_sha256"]
    assert proof["wheel_sha256"] == build_libs.PINNED_WINDOWS_SHA256
    audit = json.loads((ARTIFACT / "instruction-audit.json").read_text())
    assert len(audit) == 5 and all(row["decoded_evex_or_avx512"] == 0 for row in audit)
    bundle = ROOT / "usb_dist"
    wheels = ROOT / ".build/portable-wheels"
    wheels.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(wheel, wheels / wheel.name)
    build_libs.pip_command(["download", "--no-deps", "--dest", str(wheels)] +
                           build_libs.target_flags(build_libs.target_info("3.11")) + DEPENDENCIES)
    assert bootstrap_python.main(["--portable", "--bundle", str(bundle)]) == 0
    assert bootstrap_jdk.main(["--bundle", str(bundle)]) == 0
    native = ROOT / ".build/portable-msvc"
    assert bootstrap_msvc.main(["--output", str(native), "--python-bundle", str(bundle)]) == 0
    manifest = build_libs.install_wheels(wheels, bundle / "libs", build_libs.target_info("3.11"), native)
    for name in ("source.json", "MICROSOFT-LICENSE.html"):
        shutil.copyfile(native / name, bundle / "libs/native" / name)
    shutil.copyfile(ARTIFACT / "windows-smoke.json", bundle / "libs/cpu-build.json")
    evidence = bundle / "libs/build-evidence"
    evidence.mkdir()
    for name in ("instruction-audit.json", "CMakeCache.txt", "llama-commit.txt", "upstream-commit.txt"):
        shutil.copyfile(ARTIFACT / name, evidence / name)
    (bundle / "libs/manifest.json").unlink()
    build_libs.seal_libraries(bundle / "libs", manifest["target"], manifest["packages"],
                              manifest["dependency_check"], manifest["excluded"])
    for folder, name in ((bundle / "libs", "validated-libs.zip"),
                         (bundle / "runtime/python311", "validated-python311.zip")):
        with zipfile.ZipFile(OUT / name, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as archive:
            for path in sorted(folder.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(folder).as_posix())
    assert download_models.main(["--output", str(bundle / "models"), "--model", "all"]) == 0
    relocated = ROOT / "Windows 桌面/Agent 便携验证"
    relocated.parent.mkdir(exist_ok=True)
    bundle.rename(relocated)
    return relocated, proof


def run_logged(command, filename, *, env, cwd, timeout):
    with (OUT / filename).open("wb") as stream:
        result = subprocess.run(command, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                                stdout=stream, stderr=subprocess.STDOUT, timeout=timeout, shell=False)
    if result.returncode:
        print((OUT / filename).read_text(encoding="utf-8", errors="replace"), flush=True)
        raise RuntimeError("Portable command failed: " + filename)


def gui_check(bundle, python, env):
    with socket.socket() as reserve:
        reserve.bind(("127.0.0.1", 0))
        port = reserve.getsockname()[1]
    def request(path, *, token=None, payload=None):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        headers = {"X-Agent-Token": token} if token else {}
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload).encode("utf-8")
        connection.request("POST" if payload is not None else "GET", path, body, headers)
        response = connection.getresponse()
        status, data = response.status, response.read()
        connection.close()
        return status, data
    with (OUT / "portable-gui.log").open("wb") as log:
        process = subprocess.Popen(python + [str(bundle / "launch.py"), "--no-browser", "--port", str(port)],
                                   cwd=str(bundle.parent), env=env, stdout=log, stderr=subprocess.STDOUT,
                                   stdin=subprocess.DEVNULL, shell=False)
        job, token = None, None
        try:
            deadline = time.monotonic() + 30
            while True:
                try:
                    status, body = request("/")
                    assert status == 200
                    break
                except OSError:
                    if process.poll() is not None or time.monotonic() > deadline:
                        raise RuntimeError("Portable GUI did not start")
                    time.sleep(0.2)
            token = re.search(rb'name="agent-token" content="([^"]+)"', body).group(1).decode()
            assert request("/api/state")[0] == 403
            state = json.loads(request("/api/state", token=token)[1])
            assert state["jdk_available"], state
            assert all(model["available"] for model in state["models"]), state
            message = "请记住我的项目代号是青竹47，只回复：已记住。"
            status, data = request("/api/chat", token=token,
                                   payload={"message": message, "model": "fallback"})
            assert status == 202, data
            job = json.loads(data)
            deadline = time.monotonic() + 900
            while True:
                detail = json.loads(request("/api/jobs/" + job["id"], token=token)[1])
                if detail["status"] != "running":
                    break
                if time.monotonic() > deadline:
                    raise TimeoutError("GUI model task timed out")
                time.sleep(1)
            write_json(OUT / "portable-gui.json", detail)
            assert detail["status"] == "completed", detail
            first_detail = detail
            status, data = request("/api/chat", token=token,
                                   payload={"message": "我的项目代号是什么？只回答代号。", "model": "fallback",
                                            "conversation_id": job["conversation_id"]})
            assert status == 202, data
            job = json.loads(data)
            deadline = time.monotonic() + 300
            while True:
                detail = json.loads(request("/api/jobs/" + job["id"], token=token)[1])
                if detail["status"] != "running":
                    break
                if time.monotonic() > deadline:
                    raise TimeoutError("GUI follow-up timed out")
                time.sleep(1)
            assert detail["status"] == "completed" and "青竹47" in re.sub(r"\s+", "", detail["result"]["answer"]), detail
            assert not list((bundle / "workspace/chat").rglob("*.java"))
            write_json(OUT / "portable-gui.json", {"first": first_detail, "followup": detail})
            return {"ok": True, "jdk_available": state["jdk_available"], "both_models_available": True,
                    "job_status": detail["status"], "followup_answer": detail["result"]["answer"],
                    "general_chat_without_generated_java_files": True}
        finally:
            if job and token:
                try:
                    request("/api/jobs/" + job["id"] + "/cancel", token=token, payload={})
                except OSError:
                    pass
            process.terminate()
            process.wait(timeout=15)


def main():
    bundle, proof = prepare()
    env = dict(os.environ)
    for name in ("JAVA_HOME", "JDK_HOME", "PYTHONHOME", "PYTHONPATH", "LLAMA_CPP_LIB_PATH", "MTMD_CPP_LIB"):
        env.pop(name, None)
    system_root = Path(os.environ["SystemRoot"])
    env["PATH"] = str(system_root / "System32")
    python = [str(bundle / "runtime/python311/python.exe"), "-B", "-X", "utf8", "-I", "-S"]
    run_logged([str(system_root / "System32/cmd.exe"), "/d", "/c", str(bundle / "run.bat"), "--help"],
               "portable-run-bat.log", env=env, cwd=bundle.parent, timeout=30)
    run_logged(python + [str(bundle / "check_env.py")], "portable-environment.log", env=env, cwd=bundle.parent, timeout=30)
    run_logged(python + [str(bundle / "acceptance.py"), "--model", "all", "--report-dir", str(OUT / "acceptance"),
                         "--timeout", "900"], "portable-models.log", env=env, cwd=bundle.parent, timeout=1900)
    report = json.loads((OUT / "acceptance/acceptance.json").read_text(encoding="utf-8"))
    assert report["windows_accepted"] and report["ok"], report
    assert next(model for model in report["models"] if model["model"] == "primary")["quality_ok"], report
    gui = gui_check(bundle, python, env)
    result = {"ok": True, "scope": "Windows CI, not the physical classroom computer", "source_commit": os.environ.get("GITHUB_SHA"),
              "wheel_sha256": proof["wheel_sha256"], "python": report["python"], "os": report["os"],
              "relocated_to_unicode_path": True, "machine_java_python_removed_from_path": True,
              "portable_batch_launcher": True, "gui": gui,
              "models": [{"model": m["model"], "ok": m["ok"], "quality_ok": m["quality_ok"], "cases": m["cases"]} for m in report["models"]],
              "application_files": {p.relative_to(bundle).as_posix(): sha256_file(p) for p in bundle.rglob("*")
                                    if p.is_file() and p.suffix != ".pyc" and
                                    (p.relative_to(bundle).parts[0] in ("src", "web") or
                                     (len(p.relative_to(bundle).parts) == 1 and (p.suffix in (".py", ".bat", ".json") or p.name == "VERSION")))},
              "components": {p.name: {"size": p.stat().st_size, "sha256": sha256_file(p)} for p in OUT.glob("validated-*.zip")}}
    write_json(OUT / "windows-portable.json", result)
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
