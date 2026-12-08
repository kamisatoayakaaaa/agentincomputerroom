"""Small, auditable real-model checks across text domains (not a benchmark)."""
import ast
import json
import re
import subprocess
import sys
import time
from .chat import answer
from .main import load_config
from .llm_engine import LLMEngine


def check_python(text):
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", text, re.S | re.I)
    code = blocks[0] if blocks else text.strip()
    try:
        tree = ast.parse(code)
        # This known test only needs a function, not imports or top-level actions.
        if not tree.body or any(not isinstance(node, ast.FunctionDef) for node in tree.body):
            return False
        forbidden = {"open", "exec", "eval", "compile", "__import__", "globals", "locals", "getattr", "setattr"}
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal)):
                return False
            if isinstance(node, ast.Name) and (node.id in forbidden or node.id.startswith("__")):
                return False
            if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
                return False
        tests = '\nassert unique([3, 1, 3, 2, 1]) == [3, 1, 2]\nassert unique([]) == []\nassert unique(["a", "b", "a"]) == ["a", "b"]\nprint("PYTHON OK")\n'
        result = subprocess.run([sys.executable, "-I", "-S", "-X", "utf8", "-c", code + tests],
                                capture_output=True, encoding="utf-8", timeout=5, shell=False)
        return result.returncode == 0 and result.stdout.strip() == "PYTHON OK"
    except (ValueError, SyntaxError, OSError, subprocess.TimeoutExpired):
        return False


def general_cases():
    return [
        ("arithmetic", "只回答这个算式的整数结果：17 × 23 = ?", [], lambda x: x.strip().strip("。.") == "391", "391"),
        ("knowledge", "法国首都是哪座城市？只回答中文城市名。", [], lambda x: "巴黎" in x, "巴黎"),
        ("translation", "将 The meeting is tomorrow. 翻译成中文，只输出译文。", [], lambda x: "明天" in x and "会" in x, "会议在明天举行。"),
        ("writing", "请写一句礼貌的中文邮件开场，请老师确认会议时间，不超过50字。", [],
         lambda x: len(x.strip()) <= 50 and "时间" in x and ("老师" in x or "您好" in x), "老师您好，请问您方便确认一下会议时间吗？"),
        ("python", "仅用一个 Python 代码块输出完整函数 unique(items)，去掉列表中重复的数字或字符串，保持首次出现顺序。不要写测试、调用或导入。", [], check_python,
         "def unique(items):\n    result = []\n    for item in items:\n        if item not in result:\n            result.append(item)\n    return result"),
        ("followup", "我的项目代号是什么？只回答代号。", [{"user": "我的项目代号是青竹47，请记住。", "assistant": "已记住。"}],
         lambda x: "青竹47" in re.sub(r"\s+", "", x), "青竹47"),
    ]


def run_general_worker(bundle, model_name, report_path):
    config = load_config(bundle / "config.json")
    # Keep acceptance replies short while using the actual shipped sampling settings.
    config["max_tokens"] = min(config["max_tokens"], 512)
    engine = LLMEngine(bundle, config)
    engine.switch_model(model_name)
    report = {"model": model_name, "model_file": engine.model_path.name, "kind": "general_text",
              "cpu_only": True, "n_threads": engine.n_threads, "n_ctx": engine.n_ctx,
              "cases": [], "ok": False, "quality_ok": False,
              "sampling": {key: config[key] for key in ("temperature", "top_p", "top_k", "min_p", "presence_penalty", "repeat_penalty")},
              "scope": "Six small content checks, not a comprehensive knowledge benchmark. Identifier comparison ignores whitespace."}
    started = time.monotonic()
    try:
        for name, prompt, history, validate, reference in general_cases():
            tick = time.monotonic()
            print("START " + model_name + " / " + name, flush=True)
            result = answer(engine, prompt, history)
            entry = {"name": name, "ok": result["status"] == "completed" and validate(result["answer"]),
                     "prompt": prompt, "reference_answer": reference, "answer": result["answer"],
                     "status": result["status"], "seconds": round(time.monotonic() - tick, 3),
                     "completion_tokens": result["completion_tokens"]}
            report["cases"].append(entry)
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print("RESULT " + json.dumps(entry, ensure_ascii=False), flush=True)
        report["ok"] = len(report["cases"]) == len(general_cases()) and all(case["status"] == "completed" for case in report["cases"])
        report["quality_ok"] = report["ok"] and all(case["ok"] for case in report["cases"])
    finally:
        engine.close()
        report["seconds"] = round(time.monotonic() - started, 3)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if report["ok"] else 1
