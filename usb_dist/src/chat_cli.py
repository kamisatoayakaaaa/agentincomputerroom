"""Small general chat CLI using the same offline engine as the web interface."""
import argparse
from pathlib import Path
from .chat import answer
from .llm_engine import LLMEngine, ModelError
from .main import load_config


def main(argv=None):
    parser = argparse.ArgumentParser(description="机房 Agent：离线通用聊天")
    parser.add_argument("--model", choices=("primary", "fallback"))
    parser.add_argument("--prompt", help="只回答这一条问题，然后退出")
    args = parser.parse_args(argv)
    bundle = Path(__file__).resolve().parents[1]
    config = load_config(bundle / "config.json")
    engine = LLMEngine(bundle, config)
    history = []
    try:
        engine.switch_model(args.model or config.get("default_model", "primary"))
        if not args.prompt:
            print("机房 Agent · 通用聊天\n/new 清空上下文；/model primary 或 fallback 切换模型；/exit 退出。")
        while True:
            message = args.prompt if args.prompt else input("\n你：").strip()
            if not message:
                continue
            if message == "/exit":
                return 0
            if message == "/new":
                history.clear()
                continue
            if message.startswith("/model "):
                engine.switch_model(message.split(maxsplit=1)[1])
                print("已切换模型。")
                continue
            try:
                result = answer(engine, message, history, on_token=lambda text: print(text, end="", flush=True),
                                on_status=lambda text: print(text))
                print()
                history.append({"user": message, "assistant": result["answer"]})
                if result["status"] == "truncated":
                    print("本轮达到输出上限，可继续提问补充。")
            except (ModelError, ValueError) as exc:
                print("回答失败：" + str(exc))
                if args.prompt:
                    return 1
            if args.prompt:
                return 0
    except (KeyboardInterrupt, EOFError):
        print("\n已退出。")
        return 0
    finally:
        engine.close()
