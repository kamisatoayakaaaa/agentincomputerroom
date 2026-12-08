"""Offline chatbot GUI: stdlib HTTP, local static assets and isolated workers."""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import argparse
import ctypes
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import threading
import time
import webbrowser
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from src.extractor import ExtractionError, extract_java_files
from src.main import OfflineJavaAgent, Task, load_config
from src.java_runner import JavaRunner, resolve_jdk_tool
from src.prompts import build_chat_messages

MAX_BODY = 128 * 1024
ID = re.compile(r"^[0-9a-f]{24}$")
ASSETS = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8"),
          "/icon.svg": ("icon.svg", "image/svg+xml")}


def write_json(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def legacy_examples():
    from acceptance import acceptance_tasks
    labels = {"fill": "补全一段代码", "generate": "生成 OOP 程序", "repair": "修复编译错误"}
    return {name: {"label": labels[name], "message": task.requirement + (
        "\n\n" + "\n\n".join("```java\n// File: " + filename + "\n" + code.rstrip() + "\n```"
                               for filename, code in task.sources.items()) if task.sources else ""),
        "task": asdict(task)} for name, task, _ in acceptance_tasks()}


def examples():
    return {
        "learn": {"label": "理解一个概念", "message": "用日常生活中的例子解释什么是概率，并给出一个简单计算和答案。"},
        "write": {"label": "润色与翻译", "message": "把这句话改成礼貌的英文邮件，包含主题和正文：老师您好，我想预约周三下午讨论课程项目，请问您方便吗？"},
        "code": {"label": "写一段程序", "message": "用 Python 写一个函数，去除列表中的重复元素并保持原来的顺序，给出完整代码、示例和预期输出。"},
    }


def prepare_task(message, mode="auto", previous=None, example=None):
    if not isinstance(message, str) or not message.strip() or len(message) > 30000:
        raise ValueError("请输入题目或 Java 代码（最多 30000 字符）。")
    if mode not in ("auto", "fill", "generate", "repair"):
        raise ValueError("任务模式无效。")
    sources, tests = {}, {}
    requirement = message.strip()
    if "```" in message or re.search(r"\b(?:class|interface|enum)\s+\w+[^;]*\{", message):
        try:
            sources = extract_java_files(message, max_files=4)
            if "```" in message:
                requirement = re.sub(r"```[^\n]*\n.*?```", "", message, flags=re.S).strip()
            else:
                for code in sources.values():
                    requirement = requirement.replace(code.strip(), "").strip()
        except ExtractionError:
            # A method fragment is still a valid chat request; let the model complete a class.
            sources = {}
    has_pasted_sources = bool(sources)
    if previous:
        sources = dict(previous.get("files", {}), **sources)
        tests = previous.get("tests", {})
    if example:
        tests = dict(example["task"]["tests"])
    if mode == "auto":
        if sources and re.search(r"修复|报错|编译失败|\berror\b|\bexception\b", message, re.I):
            mode = "repair"
        elif sources and (has_pasted_sources or re.search(r"补全|填空|MISSING_PART|TODO", message)):
            mode = "fill"
        else:
            mode = "generate"
    if mode in ("fill", "repair") and not sources:
        raise ValueError("请粘贴包含类声明的完整 Java 源码，或选择“自动”处理代码片段。")
    task = Task(mode, requirement or "完成提供的 Java 代码。", sources, tests, run_tests=True)
    if previous and previous.get("requirement"):
        task.requirement = "前一轮要求（延续现有代码）：\n" + previous["requirement"][-2000:] + "\n\n本轮要求：\n" + task.requirement
    OfflineJavaAgent(None, None, Path("."))._check_task(task)
    return task


class ProcessTree:
    """Own only this task's child processes; no external process-management tools."""
    def __init__(self, command, log):
        self.job = None
        self.kernel = None
        if os.name == "nt":
            from ctypes import wintypes
            class BasicLimits(ctypes.Structure):
                _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
                            ("flags", wintypes.DWORD), ("min_working", ctypes.c_size_t),
                            ("max_working", ctypes.c_size_t), ("active", wintypes.DWORD),
                            ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD)]
            class IO(ctypes.Structure):
                _fields_ = [(name, ctypes.c_uint64) for name in ("read_ops", "write_ops", "other_ops", "read_bytes", "write_bytes", "other_bytes")]
            class Limits(ctypes.Structure):
                _fields_ = [("basic", BasicLimits), ("io", IO), ("process_memory", ctypes.c_size_t),
                            ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t)]
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
            kernel.CreateJobObjectW.restype = wintypes.HANDLE
            kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
            kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            kernel.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
            kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            self.kernel, self.job = kernel, kernel.CreateJobObjectW(None, None)
            limits = Limits()
            limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not self.job or not kernel.SetInformationJobObject(self.job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                self.close()
                raise OSError("无法建立 Windows 任务进程组。")
        try:
            self.process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                            shell=False, start_new_session=os.name != "nt")
            if self.job and not self.kernel.AssignProcessToJobObject(self.job, int(self.process._handle)):
                self.process.kill()
                self.process.wait()
                raise OSError("Windows 不允许将任务加入进程组。")
        except BaseException:
            self.close()
            raise

    def stop(self):
        if self.job:
            self.kernel.TerminateJobObject(self.job, 1)
        elif hasattr(self, "process"):
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if hasattr(self, "process"):
            self.process.wait(timeout=10)

    def close(self):
        if self.job:
            self.kernel.CloseHandle(self.job)
            self.job = None


class ChatStore:
    def __init__(self, bundle, *, worker_command=None, timeout=900):
        self.bundle = Path(bundle).resolve()
        self.config = load_config(self.bundle / "config.json")
        workspace = Path(self.config["workspace_dir"])
        self.root = (workspace if workspace.is_absolute() else self.bundle / workspace) / "chat"
        self.root.mkdir(parents=True, exist_ok=True)
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.RLock()
        self.active = None
        self.worker = None
        self.thread = None
        self.timeout = timeout
        self.worker_command = worker_command or [sys.executable, "-B", "-X", "utf8", "-I", "-S", str(BASE / "web_worker.py")]
        self.catalog = examples()
        for path in self.root.glob("*/job.json"):
            value = read_json(path)
            if value and value["status"] == "running":
                value.update(status="interrupted", error="服务已重启，上次任务未完成。")
                write_json(path, value)

    def jdk_available(self):
        try:
            runner = JavaRunner.from_config(self.bundle / "config.json")
            return all(resolve_jdk_tool(value) for value in (runner.javac_path, runner.java_path))
        except (OSError, ValueError):
            return False

    def job_path(self, job_id):
        if not isinstance(job_id, str) or not ID.fullmatch(job_id):
            raise ValueError("任务编号无效。")
        path = self.root / job_id
        if path.is_symlink() or not (path / "job.json").is_file():
            raise FileNotFoundError("任务不存在。")
        return path

    def history(self):
        jobs = [read_json(path) for path in self.root.glob("*/job.json") if not path.parent.is_symlink()]
        return sorted([value for value in jobs if value], key=lambda value: value["created"], reverse=True)[:200]

    def conversations(self):
        grouped = {}
        for job in self.history():
            cid = job["conversation_id"]
            if cid not in grouped:
                grouped[cid] = {"id": cid, "title": job["title"], "updated": job["created"], "status": job["status"]}
        return list(grouped.values())

    def detail(self, job_id, after=0):
        path = self.job_path(job_id)
        value = read_json(path / "job.json", {})
        request = read_json(path / "request.json", {})
        value.update(message=request.get("message", ""), example=request.get("example"), result=read_json(path / "response.json"))
        events = []
        try:
            with (path / "events.jsonl").open(encoding="utf-8") as stream:
                for line in stream:
                    try:
                        events.append(json.loads(line))
                    except ValueError:
                        break  # A worker may still be writing the last line.
        except FileNotFoundError:
            pass
        value.update(events=events[after:], cursor=len(events))
        return value

    def submit(self, payload):
        if not isinstance(payload, dict):
            raise ValueError("请求必须是 JSON 对象。")
        message, model = payload.get("message"), payload.get("model", self.config.get("default_model", "fallback"))
        build_chat_messages(message)  # Validate before creating any task files.
        if model not in ("primary", "fallback"):
            raise ValueError("请选择本地模型。")
        model_key = "model_path" if model == "primary" else "fallback_model_path"
        model_file = (self.bundle / self.config[model_key]).resolve()
        if not model_file.is_file():
            raise ValueError("尚未准备所选 GGUF 模型，请先运行 download_models.py。")
        cid = payload.get("conversation_id")
        if cid is not None and (not isinstance(cid, str) or not ID.fullmatch(cid)):
            raise ValueError("对话编号无效。")
        if payload.get("example") and payload["example"] not in self.catalog:
            raise ValueError("示例不存在。")
        with self.lock:
            if self.active:
                raise RuntimeError("已有任务正在运行，请完成或停止后再发送。")
            title = None
            history = [job for job in self.history() if job["conversation_id"] == cid] if cid else []
            if cid and not history:
                raise ValueError("对话不存在，请新建对话。")
            if history:
                title = history[-1]["title"]
            pairs = []
            for old in reversed(history):
                detail = self.detail(old["id"])
                result = detail.get("result") or {}
                if detail["status"] not in ("completed", "truncated", "passed", "compiled_only"):
                    continue
                answer = result.get("answer") or "\n\n".join("```java\n// File: {}\n{}\n```".format(name, code)
                                                          for name, code in result.get("files", {}).items())
                if answer and detail.get("message"):
                    pairs.append({"user": detail["message"], "assistant": answer})
            example = self.catalog.get(payload.get("example"))
            if example and message != example["message"]:
                example = None
            job_id, cid = secrets.token_hex(12), cid or secrets.token_hex(12)
            path = self.root / job_id
            path.mkdir()
            title = title or re.sub(r"\s+", " ", message.strip()).replace("```", "")[:36]
            job = {"id": job_id, "conversation_id": cid, "title": title, "created": time.time(),
                   "model": model, "model_label": self.config.get("model_labels", {}).get(model, model),
                   "mode": "chat", "status": "running"}
            write_json(path / "request.json", {"kind": "chat", "message": message, "model": model,
                                              "history": pairs[-20:], "history_omitted": max(0, len(pairs) - 20),
                                              "example": payload.get("example") if example else None})
            write_json(path / "job.json", job)
            self.active = job_id
            self.thread = threading.Thread(target=self._run, args=(job_id,), daemon=True)
            self.thread.start()
            return job

    def _run(self, job_id):
        path = self.root / job_id
        error, timed_out, returncode = "", False, None
        try:
            with (path / "worker.log").open("wb") as log:
                with self.lock:
                    if read_json(path / "job.json", {}).get("status") == "cancelled":
                        return
                    self.worker = ProcessTree(self.worker_command + ["--bundle", str(self.bundle), "--job", str(path)], log)
                    worker = self.worker
                try:
                    returncode = worker.process.wait(timeout=self.timeout)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    worker.stop()
                finally:
                    # Also close any descendants left by a completed task.
                    if os.name != "nt":
                        worker.stop()
                    worker.close()
        except Exception as exc:
            error = str(exc)
        finally:
            with self.lock:
                job = read_json(path / "job.json", {})
                response = read_json(path / "response.json")
                if job.get("status") != "cancelled":
                    if error or timed_out or returncode != 0 or not response:
                        native_error = "模型进程异常退出，请检查本地依赖与可用内存。"
                        if returncode is not None and returncode & 0xffffffff == 0xc000001d:
                            native_error = "推理库触发 CPU 非法指令 (0xC000001D)，请使用随完整包提供的 AVX2 兼容依赖。"
                        job.update(status="error", error=error or ("任务超过时间限制，请切换较小模型或缩短问题。" if timed_out else native_error))
                    else:
                        job["status"] = response["status"]
                job["finished"] = time.time()
                write_json(path / "job.json", job)
                self.worker = self.active = None

    def cancel(self, job_id):
        with self.lock:
            path = self.job_path(job_id)
            if self.active != job_id:
                raise ValueError("任务已结束。")
            job = read_json(path / "job.json")
            job["status"] = "cancelled"
            write_json(path / "job.json", job)
            if self.worker:
                self.worker.stop()
        return {"ok": True}

    def close(self):
        if self.active:
            try:
                self.cancel(self.active)
            except (OSError, ValueError):
                pass
        if self.thread:
            self.thread.join(timeout=12)


class Handler(BaseHTTPRequestHandler):
    server_version = "LocalChat/0.6"

    def log_message(self, *_):
        pass

    def respond(self, status, body, mime="application/json; charset=utf-8"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def authorized(self, api=False):
        port = self.server.server_port
        hosts = {"127.0.0.1:" + str(port), "localhost:" + str(port)}
        host = self.headers.get("Host", "").lower()
        origin = self.headers.get("Origin")
        if host not in hosts or (origin and origin != "http://" + host) or (api and self.headers.get("Sec-Fetch-Site") == "cross-site"):
            self.respond(403, {"error": "仅接受本机页面的请求。"})
            return False
        if api and not secrets.compare_digest(self.headers.get("X-Agent-Token", ""), self.server.store.token):
            self.respond(403, {"error": "页面会话已失效，请刷新。"})
            return False
        return True

    def do_GET(self):
        url = urlsplit(self.path)
        if not self.authorized(api=url.path.startswith("/api/")):
            return
        store = self.server.store
        try:
            if url.path in ASSETS:
                name, mime = ASSETS[url.path]
                content = (BASE / "web" / name).read_bytes()
                if name == "index.html":
                    content = content.replace(b"__SESSION_TOKEN__", store.token.encode("ascii"))
                self.respond(200, content, mime)
            elif url.path == "/api/state":
                models = [{"id": name, "label": store.config.get("model_labels", {}).get(name, label),
                           "available": (store.bundle / store.config[key]).is_file()}
                          for name, label, key in (("fallback", "轻量模型", "fallback_model_path"), ("primary", "较大模型", "model_path"))]
                self.respond(200, {"version": (BASE / "VERSION").read_text().strip(), "models": models,
                                   "conversations": store.conversations(), "active_job": store.active,
                                   "examples": {key: {"label": item["label"], "message": item["message"]} for key, item in store.catalog.items()},
                                   "threads": store.config["n_threads"], "default_model": store.config.get("default_model", "fallback"),
                                   "jdk_available": bool(store.jdk_available())})
            elif url.path.startswith("/api/conversations/"):
                cid = url.path.rsplit("/", 1)[-1]
                if not ID.fullmatch(cid):
                    raise ValueError("对话编号无效。")
                jobs = sorted([job for job in store.history() if job["conversation_id"] == cid], key=lambda job: job["created"])
                self.respond(200, {"jobs": [store.detail(job["id"]) for job in jobs]})
            elif url.path.startswith("/api/jobs/"):
                after = int(parse_qs(url.query).get("after", ["0"])[0])
                if after < 0 or after > 100000:
                    raise ValueError("事件位置无效。")
                self.respond(200, store.detail(url.path.rsplit("/", 1)[-1], after))
            else:
                self.respond(404, {"error": "页面不存在。"})
        except FileNotFoundError as exc:
            self.respond(404, {"error": str(exc)})
        except (ValueError, OSError) as exc:
            self.respond(400, {"error": str(exc)})

    def do_POST(self):
        if not self.authorized(api=True):
            return
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json" or self.headers.get("Transfer-Encoding"):
            self.respond(415, {"error": "需要 JSON 请求。"})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= MAX_BODY:
                self.respond(413, {"error": "消息过长，请缩短后重试。"})
                return
            data = json.loads(self.rfile.read(size).decode("utf-8"))
            path = urlsplit(self.path).path
            if path == "/api/chat":
                self.respond(202, self.server.store.submit(data))
            elif re.fullmatch(r"/api/jobs/[0-9a-f]{24}/cancel", path):
                self.respond(200, self.server.store.cancel(path.split("/")[3]))
            else:
                self.respond(404, {"error": "接口不存在。"})
        except RuntimeError as exc:
            self.respond(409, {"error": str(exc)})
        except FileNotFoundError as exc:
            self.respond(404, {"error": str(exc)})
        except (ValueError, TypeError, OSError) as exc:
            self.respond(400, {"error": str(exc)})

    def do_OPTIONS(self):
        self.respond(403, {"error": "不支持跨站请求。"})


def create_server(store, port=8765, *, container=False):
    if container and (os.environ.get("JAVA_AGENT_CONTAINER") != "1" or not Path("/.dockerenv").is_file()):
        raise ValueError("容器监听模式仅可在本项目 Docker 镜像内启用。")
    server = ThreadingHTTPServer(("0.0.0.0" if container else "127.0.0.1", port), Handler)
    server.daemon_threads = True
    server.store = store
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description="启动离线 Java 聊天界面（只监听本机）")
    parser.add_argument("--bundle", type=Path, default=BASE, help="本机平台的依赖、模型与 config.json 目录")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--container", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("端口需为 0–65535。")
    store = ChatStore(args.bundle)
    try:
        server = create_server(store, args.port, container=args.container)
    except (OSError, ValueError) as exc:
        store.close()
        print("无法启动本地服务：{}。可使用 --port 8766 更换端口。".format(exc), file=sys.stderr)
        return 1
    url = "http://127.0.0.1:" + str(server.server_port)
    print("Java Agent 聊天界面：" + url, flush=True)
    print("关闭此窗口或按 Ctrl+C 停止服务。", flush=True)
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
