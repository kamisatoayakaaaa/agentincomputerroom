"""Model-free chat, real local HTTP and worker-lifecycle regression tests."""

import http.client
import json
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "usb_dist"))
from web_server import ChatStore, MAX_BODY, create_server, legacy_examples, prepare_task

FAKE_WORKER = '''
import json, sys, time
from pathlib import Path
job = Path(sys.argv[-1])
request = json.loads((job / "request.json").read_text(encoding="utf-8"))
message = request["message"]
if "slow" in message:
    time.sleep(30)
if "crash" in message:
    raise SystemExit(7)
with (job / "events.jsonl").open("w", encoding="utf-8") as output:
    for event in [{"kind":"status","text":"正在回答"}, {"kind":"token","text":"这是一段通用回答。"}]:
        output.write(json.dumps(event, ensure_ascii=False) + "\\n")
(job / "response.json").write_text(json.dumps({"status":"completed", "answer":"这是一段通用回答。", "seconds":0.1}), encoding="utf-8")
'''


class ChatPreparationTests(unittest.TestCase):
    def test_examples_preserve_tests_and_select_three_modes(self):
        for mode, example in legacy_examples().items():
            with self.subTest(mode=mode):
                task = prepare_task(example["message"], example=example)
                self.assertEqual(task.mode, mode)
                self.assertTrue(task.tests)
                self.assertTrue(task.run_tests)

    def test_fenced_code_keeps_instructions_without_duplicating_source(self):
        task = prepare_task("返回 42。\n```java\npublic class A { int f() { /* TODO */ return 0; } }\n```")
        self.assertEqual(task.mode, "fill")
        self.assertIn("A.java", task.sources)
        self.assertEqual(task.requirement, "返回 42。")

    def test_raw_java_retains_user_instruction(self):
        task = prepare_task("将返回值改成 42。\npublic class A { public int f() { return 0; } }")
        self.assertIn("42", task.requirement)
        self.assertIn("A.java", task.sources)

    def test_fragment_can_be_completed_as_chat(self):
        task = prepare_task("补全这个方法并加上类声明：\n```java\nint sum(int a, int b) { /* TODO */ }\n```")
        self.assertEqual(task.mode, "generate")
        self.assertIn("sum", task.requirement)

    def test_followup_keeps_latest_files_and_tests(self):
        previous = {"files":{"A.java":"public class A {}"},"tests":{"Test.java":"public class Test {}"},"requirement":"实现 A"}
        task = prepare_task("再增加 B 类，并让 A 调用它", previous=previous)
        self.assertEqual(task.mode, "generate")
        self.assertEqual(task.sources, previous["files"])
        self.assertEqual(task.tests, previous["tests"])
        self.assertIn("实现 A", task.requirement)

    def test_explicit_modes_require_sources_and_reject_invalid_input(self):
        for message, mode in (("", "auto"), ([], "auto"), ("x"*30001, "auto"), ("fix", "fill"), ("hello", "bad")):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                prepare_task(message, mode)


class StoreFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        shutil.copy2(PROJECT / "usb_dist/config.json", self.root / "config.json")
        config = json.loads((self.root / "config.json").read_text(encoding="utf-8"))
        (self.root / "models").mkdir()
        for key in ("model_path", "fallback_model_path"):
            (self.root / config[key]).write_bytes(b"GGUF-test-fixture")
        worker = self.root / "fake_worker.py"
        worker.write_text(FAKE_WORKER, encoding="utf-8")
        self.store = ChatStore(self.root, worker_command=[sys.executable, "-I", "-S", str(worker)])

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def finish(self):
        self.store.thread.join(timeout=6)
        self.assertFalse(self.store.thread.is_alive(), "worker did not finish")


class ChatStoreTests(StoreFixture):
    def test_real_worker_lifecycle_persistence_and_event_cursor(self):
        job = self.store.submit({"message":"实现 Answer"})
        self.finish()
        result = self.store.detail(job["id"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["cursor"], 2)
        self.assertEqual("这是一段通用回答。", result["result"]["answer"])
        self.assertEqual(self.store.detail(job["id"], 1)["events"][0]["kind"], "token")
        next_job = self.store.submit({"message":"增加一个方法", "conversation_id":job["conversation_id"]})
        self.finish()
        request = json.loads((self.store.root / next_job["id"] / "request.json").read_text(encoding="utf-8"))
        self.assertEqual(request["kind"], "chat")
        self.assertNotIn("task", request)
        self.assertEqual(request["history"], [{"user":"实现 Answer", "assistant":"这是一段通用回答。"}])
        self.assertEqual(len(self.store.conversations()), 1)

    def test_busy_job_is_rejected_and_cancelled_worker_is_reaped(self):
        job = self.store.submit({"message":"slow"})
        with self.assertRaises(RuntimeError):
            self.store.submit({"message":"another job"})
        self.store.cancel(job["id"])
        self.finish()
        self.assertIsNone(self.store.active)
        self.assertEqual(self.store.detail(job["id"])["status"], "cancelled")

    def test_cancel_before_spawn_does_not_launch_model(self):
        with patch("web_server.ProcessTree") as process:
            with self.store.lock:
                job = self.store.submit({"message":"slow"})
                self.store.cancel(job["id"])
            self.finish()
            process.assert_not_called()

    def test_native_crash_is_failure_not_success(self):
        job = self.store.submit({"message":"crash"})
        self.finish()
        self.assertEqual(self.store.detail(job["id"])["status"], "error")
        self.assertIsNone(self.store.active)

    def test_worker_timeout_reaps_process(self):
        self.store.timeout = 0.15
        job = self.store.submit({"message":"slow"})
        self.finish()
        result = self.store.detail(job["id"])
        self.assertEqual(result["status"], "error")
        self.assertIn("时间限制", result["error"])

    def test_unknown_conversation_and_path_are_rejected(self):
        for payload in ({"message":"x","conversation_id":"../outside"}, {"message":"x","conversation_id":"a"*24}, {"message":"x","model":"../model.gguf"}):
            with self.assertRaises(ValueError):
                self.store.submit(payload)
        with self.assertRaises(ValueError):
            self.store.detail("../config.json")

    def test_edited_example_does_not_silently_attach_tests(self):
        job = self.store.submit({"message":"做一个不同的练习", "example":"learn"})
        self.finish()
        request = json.loads((self.store.root/job["id"]/"request.json").read_text(encoding="utf-8"))
        self.assertNotIn("task", request)
        self.assertIsNone(request["example"])


class ChatHTTPTests(StoreFixture):
    def setUp(self):
        super().setUp()
        self.server = create_server(self.store, 0)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval":0.01}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        super().tearDown()

    def request(self, path, *, method="GET", body=None, headers=None, auth=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        values = {"X-Agent-Token":self.store.token} if auth else {}
        values.update(headers or {})
        if body is not None:
            body = json.dumps(body).encode("utf-8")
            values.setdefault("Content-Type", "application/json")
        conn.request(method, path, body, values)
        response = conn.getresponse()
        status, response_headers, content = response.status, dict(response.getheaders()), response.read()
        conn.close()
        return status, response_headers, content

    def test_static_chat_assets_and_no_directory_browsing(self):
        status, headers, content = self.request("/", auth=False)
        self.assertEqual(status, 200)
        self.assertIn(self.store.token.encode(), content)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["Cache-Control"], "no-store")
        for path in ("/models/test.gguf", "/config.json", "/../config.json", "/%2e%2e/config.json", "/workspace/"):
            self.assertEqual(self.request(path, auth=False)[0], 404)
        self.assertEqual(self.request("/app.js", auth=False)[0], 200)

    def test_host_origin_and_token_are_enforced(self):
        self.assertEqual(self.request("/api/state", auth=False)[0], 403)
        self.assertEqual(self.request("/api/state", headers={"Host":"evil.example"})[0], 403)
        self.assertEqual(self.request("/api/state", headers={"Origin":"https://evil.example"})[0], 403)
        self.assertEqual(self.request("/api/state", headers={"Sec-Fetch-Site":"cross-site"})[0], 403)
        self.assertEqual(self.request("/api/state")[0], 200)
        self.assertEqual(self.request("/", auth=False, headers={"Sec-Fetch-Site":"cross-site", "Sec-Fetch-Mode":"navigate"})[0], 200)

    def test_status_detects_bundled_jdk_without_machine_java(self):
        from unittest.mock import patch
        from src.java_runner import JavaRunner
        runner = JavaRunner(javac_path="portable/javac.exe", java_path="portable/java.exe")
        with patch("web_server.JavaRunner.from_config", return_value=runner), \
                patch("web_server.resolve_jdk_tool", side_effect=lambda name: name):
            self.assertTrue(json.loads(self.request("/api/state")[2])["jdk_available"])
        with patch("web_server.JavaRunner.from_config", side_effect=ValueError("broken bundled JDK")):
            self.assertFalse(json.loads(self.request("/api/state")[2])["jdk_available"])

    def test_http_submit_poll_and_history(self):
        status, _, body = self.request("/api/chat", method="POST", body={"message":"实现 Answer"})
        self.assertEqual(status, 202)
        job = json.loads(body)
        self.finish()
        status, _, body = self.request("/api/jobs/"+job["id"])
        self.assertEqual(json.loads(body)["status"], "completed")
        status, _, body = self.request("/api/conversations/"+job["conversation_id"])
        self.assertEqual(len(json.loads(body)["jobs"]), 1)

    def test_invalid_payload_size_type_and_cursor(self):
        self.assertEqual(self.request("/api/chat", method="POST", body={"message":"x"}, headers={"Content-Type":"text/plain"})[0], 415)
        self.assertEqual(self.request("/api/chat", method="POST", headers={"Content-Type":"application/json", "Content-Length":str(MAX_BODY+1)})[0], 413)
        self.assertEqual(self.request("/api/chat", method="POST", body=[])[0], 400)
        self.assertEqual(self.request("/api/jobs/"+"a"*24+"?after=-1")[0], 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)
