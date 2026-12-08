"""Lazy CPU-only GGUF inference from bundle-local llama-cpp-python.

Qwen3.5 text-only/non-thinking and legacy ChatML are supported. A factory can be
injected by tests; importing this module never imports llama_cpp or a model.
"""

import gc
import importlib
import importlib.util
import math
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional

try:
    from .prompts import render_chatml
except ImportError:
    from prompts import render_chatml


class ModelError(RuntimeError):
    """Local dependency, model, or inference failure; not a Java repair error."""


class ContextWindowError(ModelError):
    """The complete input cannot fit with a useful output budget."""


@dataclass(frozen=True)
class Generation:
    text: str
    finish_reason: str = "stop"
    prompt_tokens: int = 0
    completion_tokens: int = 0
    history_turns_dropped: int = 0


def _integer(config, key, default, minimum=1, maximum=None):
    value = config.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum or (maximum is not None and value > maximum):
        raise ValueError("{} 必须是 {} 到 {} 的整数".format(key, minimum, maximum or "合理上限"))
    return value


class LLMEngine:
    def __init__(self, base_dir: Path, config: Mapping, *, llama_factory: Optional[Callable] = None):
        self.base_dir = Path(base_dir).resolve()
        self.models_dir = (self.base_dir / "models").resolve()
        self.libs_dir = (self.base_dir / "libs").resolve()
        self.n_ctx = _integer(config, "n_ctx", 4096, 512)
        self.n_threads = _integer(config, "n_threads", 4)
        self.max_tokens = _integer(config, "max_tokens", 2048, 1, self.n_ctx - 1)
        self.seed = _integer(config, "seed", 42, 0)
        self.temperature = config.get("temperature", 0.1)
        if isinstance(self.temperature, bool) or not isinstance(self.temperature, (int, float)) or not math.isfinite(self.temperature) or not 0 <= self.temperature <= 2:
            raise ValueError("temperature 必须在 0–2 之间")
        self.chat_template = config.get("chat_template", "chatml")
        if self.chat_template not in ("chatml", "qwen3.5"):
            raise ValueError("chat_template 必须是 chatml 或 qwen3.5")
        self.sampling = {"top_p": config.get("top_p", 0.95), "min_p": config.get("min_p", 0.05),
                         "repeat_penalty": config.get("repeat_penalty", 1.1),
                         "presence_penalty": config.get("presence_penalty", 0.0)}
        for key, value in self.sampling.items():
            upper = 1 if key in ("top_p", "min_p") else 2
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= upper:
                raise ValueError(key + " 参数无效")
        self.sampling["top_k"] = _integer(config, "top_k", 40, 0)
        if config.get("n_gpu_layers", 0) != 0:
            raise ValueError("此项目只支持 CPU 推理，n_gpu_layers 必须为 0")
        self.primary = config.get("model_path", "models/qwen2.5-coder-3b-instruct-q4_k_m.gguf")
        self.fallback = config.get("fallback_model_path", "models/qwen2.5-coder-1.5b-instruct-q4_k_m.gguf")
        self.model_path = self._model_path(self.primary, require_file=False)
        self._factory = llama_factory
        self._model = None
        self._dll_handles = []

    def _model_path(self, value, *, require_file=True) -> Path:
        if not isinstance(value, (str, Path)) or not str(value).strip():
            raise ModelError("模型路径不能为空")
        path = Path(value)
        if not path.is_absolute():
            path = self.base_dir / path
        path = path.resolve()
        try:
            path.relative_to(self.models_dir)
        except ValueError:
            raise ModelError("只允许加载本地 models/ 内的 GGUF: " + str(path)) from None
        if path.suffix.lower() != ".gguf":
            raise ModelError("模型必须是 .gguf 文件")
        if require_file:
            if not path.is_file():
                raise ModelError("本地模型不存在: {}。请放入 GGUF，或选择已下载的模型。".format(path))
            with path.open("rb") as stream:
                if stream.read(4) != b"GGUF":
                    raise ModelError("文件缺少 GGUF 标识，请检查下载是否完整: " + str(path))
        return path

    def list_models(self) -> List[Path]:
        return sorted(path for path in self.models_dir.rglob("*")
                      if path.is_file() and path.suffix.lower() == ".gguf"
                      and self.models_dir in path.resolve().parents)

    def switch_model(self, selection: str) -> Path:
        aliases = {"primary": self.primary, "fallback": self.fallback}
        aliases.update({"4b": self.primary, "2b": self.fallback} if self.chat_template == "qwen3.5"
                       else {"3b": self.primary, "1.5b": self.fallback})
        value = aliases.get(selection.lower(), selection)
        path = self._model_path(value)
        if path != self.model_path:
            # Release the old model BEFORE loading the next on 8 GB machines.
            self._unload()
            self.model_path = path
        return path

    def _load_factory(self):
        if str(self.libs_dir) in sys.path:
            sys.path.remove(str(self.libs_dir))
        sys.path.insert(0, str(self.libs_dir))
        if os.name == "nt" and hasattr(os, "add_dll_directory") and not self._dll_handles:
            for folder in [self.libs_dir, self.libs_dir / "bin", self.libs_dir / "native", self.libs_dir / "llama_cpp", self.libs_dir / "llama_cpp/lib"] + list(self.libs_dir.glob("*.libs")):
                if folder.is_dir():
                    self._dll_handles.append(os.add_dll_directory(str(folder)))
        importlib.invalidate_caches()
        spec = importlib.util.find_spec("llama_cpp")
        if spec is None or not spec.origin:
            raise ModelError("libs/ 中没有 llama_cpp；请先准备匹配 Windows x64 和 Python 版本的离线依赖。")
        try:
            Path(spec.origin).resolve().relative_to(self.libs_dir)
        except ValueError:
            raise ModelError("拒绝使用全局 llama_cpp；依赖必须来自本项目 libs/。") from None
        return importlib.import_module("llama_cpp").Llama

    def _ensure_loaded(self):
        if self._model is not None:
            return self._model
        try:
            self._model_path(self.model_path)
            factory = self._factory or self._load_factory()
            self._model = factory(model_path=str(self.model_path), n_ctx=self.n_ctx,
                                  n_threads=self.n_threads, n_threads_batch=self.n_threads,
                                  n_gpu_layers=0, split_mode=0, main_gpu=-1, offload_kqv=False,
                                  op_offload=False, n_batch=min(128, self.n_ctx),
                                  use_mmap=True, use_mlock=False, seed=self.seed, verbose=False)
        except ModelError:
            raise
        except Exception as exc:
            details = str(exc).lower()
            if any(code in details for code in ("0xc000001d", "-1073741795", "3221225501")):
                raise ModelError("本地推理库触发 CPU 非法指令 (0xC000001D)。请使用与此 CPU 匹配的 AVX2 兼容依赖修复包；只重装 Python 无法修复此问题。原始错误: " + str(exc)) from exc
            raise ModelError("本地模型加载失败: {}。请检查 DLL/PYD 与 Python 版本；内存不足时切换较小模型或降低 n_ctx。".format(exc)) from exc
        return self._model

    def generate(self, messages: List[Dict[str, str]], *, on_token: Optional[Callable[[str], None]] = None,
                 fit_history=False, on_context_trim=None) -> Generation:
        model = self._ensure_loaded()
        stream = None
        try:
            # Passing the same token list to completion avoids a second,
            # different template/tokenization path and silent input truncation.
            kept, dropped = list(messages), 0
            while True:
                tokens = model.tokenize(render_chatml(kept, template=self.chat_template).encode("utf-8"), add_bos=False, special=True)
                if not fit_history or self.n_ctx - len(tokens) - 8 >= self.max_tokens or len(kept) < 4:
                    break
                if [m["role"] for m in kept[:3]] != ["system", "user", "assistant"]:
                    raise ModelError("无法安全缩减非成对的对话历史。")
                del kept[1:3]
                dropped += 1
            if dropped and on_context_trim:
                on_context_trim(dropped)
            budget = min(self.max_tokens, self.n_ctx - len(tokens) - 8)
            if budget < min(256, self.max_tokens):
                raise ContextWindowError("当前输入占 {} tokens，n_ctx={}，剩余输出空间不足。请缩短输入或调整 n_ctx；本轮输入未被截断。".format(len(tokens), self.n_ctx))
            stream = model.create_completion(prompt=tokens, max_tokens=budget, temperature=self.temperature,
                                             seed=self.seed, stop=["<|im_end|>", "<|endoftext|>", "<|im_start|>"], stream=True,
                                             **self.sampling)
            parts = []
            finish = "stop"
            for chunk in stream:
                choice = chunk["choices"][0]
                piece = choice.get("text", "")
                if piece:
                    parts.append(piece)
                    if on_token:
                        on_token(piece)
                if choice.get("finish_reason"):
                    finish = choice["finish_reason"]
            text = "".join(parts)
            completion_tokens = len(model.tokenize(text.encode("utf-8"), add_bos=False, special=True)) if text else 0
            return Generation(text, finish, len(tokens), completion_tokens, dropped)
        except ModelError:
            raise
        except Exception as exc:
            raise ModelError("本地推理失败: " + str(exc)) from exc
        finally:
            if stream is not None and hasattr(stream, "close"):
                stream.close()

    def _unload(self):
        model, self._model = self._model, None
        if model is not None:
            try:
                model.close()
            finally:
                del model
                gc.collect()

    def close(self):
        try:
            self._unload()
        finally:
            for handle in self._dll_handles:
                handle.close()
            self._dll_handles.clear()
