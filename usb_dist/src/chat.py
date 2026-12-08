"""General text chat. No extraction, automatic execution, or compiler dependency."""
from .prompts import build_chat_messages
from .llm_engine import ModelError


def answer(engine, message, history=(), *, on_token=None, on_status=None):
    emit = on_status or (lambda _: None)
    messages = build_chat_messages(message, history)
    emit("正在加载本地模型并阅读对话…")
    def trimmed(count):
        emit("上下文空间有限，本轮未带入最早 {} 轮对话；完整记录仍保存在本机。".format(count))
    generation = engine.generate(messages, on_token=on_token, fit_history=True, on_context_trim=trimmed)
    if not generation.text.strip():
        raise ModelError("模型没有返回文字，请缩短问题后重试。")
    return {"status": "truncated" if generation.finish_reason == "length" else "completed",
            "answer": generation.text, "finish_reason": generation.finish_reason,
            "prompt_tokens": generation.prompt_tokens, "completion_tokens": generation.completion_tokens,
            "history_turns_dropped": generation.history_turns_dropped,
            "diagnostics": ""}
