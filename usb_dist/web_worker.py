"""One isolated, CPU-only chat task. Only the local web server starts this file."""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import argparse
import json
import time
from dataclasses import asdict

from src.main import LLMEngine, OfflineJavaAgent, Task, load_config
from src.java_runner import JavaRunner
from src.chat import answer


def run_worker(bundle, job_dir):
    request = json.loads((job_dir / "request.json").read_text(encoding="utf-8"))
    config = load_config(bundle / "config.json")
    engine = LLMEngine(bundle, config)
    started = time.monotonic()
    with (job_dir / "events.jsonl").open("w", encoding="utf-8", buffering=1) as events:
        def emit(kind, text):
            events.write(json.dumps({"kind": kind, "text": text, "time": time.time()}, ensure_ascii=False) + "\n")

        def status(message):
            # The chat is the workspace; don't put internal directory paths in its flow.
            emit("status", "读取题目与代码" if message.startswith("任务目录:") else message)

        result = {"status": "error", "files": {}, "diagnostics": "", "seconds": 0}
        try:
            engine.switch_model(request["model"])
            if request.get("kind") == "chat":
                omitted = request.get("history_omitted", 0)
                if omitted:
                    status("本轮最多带入最近 20 轮；更早的完整记录仍保存在本机。")
                result = answer(engine, request["message"], request.get("history", []),
                                on_token=lambda value: emit("token", value), on_status=status)
                result["history_turns_dropped"] += omitted
                return 0
            runner = JavaRunner.from_config(bundle / "config.json")
            task = Task(**request["task"])
            agent = OfflineJavaAgent(engine, runner, job_dir / "tasks", max_retries=config["max_retries"],
                                     max_java_files=config["max_java_files"])
            outcome = agent.run(task, on_token=lambda value: emit("token", value), on_status=status)
            result = asdict(outcome)
            result["files"] = {}
            result["tests"] = task.tests
            folder = outcome.output_dir
            if folder is None:
                attempts = sorted((outcome.task_dir / "attempts").glob("*/src"))
                folder = attempts[-1] if attempts else None
            if folder:
                for path in sorted(folder.rglob("*.java")):
                    name = path.relative_to(folder).as_posix()
                    if name not in task.tests and not path.is_symlink():
                        result["files"][name] = path.read_text(encoding="utf-8")
        except Exception as exc:
            result["diagnostics"] = str(exc)
            emit("status", "任务失败：" + str(exc))
        finally:
            engine.close()
            result["seconds"] = round(time.monotonic() - started, 2)
            target = job_dir / "response.json"
            temporary = target.with_suffix(".tmp")
            temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
            temporary.replace(target)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--job", type=Path, required=True)
    args = parser.parse_args()
    raise SystemExit(run_worker(args.bundle.resolve(), args.job.resolve()))
