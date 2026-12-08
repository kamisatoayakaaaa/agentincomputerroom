#!/usr/bin/env python3
"""Build-time only: pinned Qwen general models, with verified GGUF quantizations."""

import argparse
import hashlib
import json
import os
import time
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parent
LEGACY_MODELS = {
    "fallback": {
        "repo": "Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF",
        "revision": "f86cb2c1fa58255f8052cc32aeede1b7482d4361",
        "filename": "qwen2.5-coder-1.5b-instruct-q4_k_m.gguf",
        "size": 1117320768,
        "sha256": "cc324af070c2ecbfd324a30884d2f951a7ff756aba85cb811a6ec436933bb046",
    },
    "primary": {
        "repo": "Qwen/Qwen2.5-Coder-3B-Instruct-GGUF",
        "revision": "f74adce6aa16316c625447af059dbebe4983757c",
        "filename": "qwen2.5-coder-3b-instruct-q4_k_m.gguf",
        "size": 2104932800,
        "sha256": "724fb256bec1ff062b2f65e4569e871ad2e95ab2a3989723d1769c54294730b7",
    },
}

MODELS = {
    "fallback": {
        "repo": "unsloth/Qwen3.5-2B-GGUF",
        "revision": "f6d5376be1edb4d416d56da11e5397a961aca8ae",
        "filename": "Qwen3.5-2B-Q4_K_M.gguf", "size": 1280835840,
        "sha256": "aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223",
        "base_repo": "Qwen/Qwen3.5-2B", "base_revision": "15852e8c16360a2fea060d615a32b45270f8a8fc",
    },
    "primary": {
        "repo": "ggml-org/Qwen3.5-4B-GGUF",
        "revision": "8d43d974efc48399cb58957ad49c8b26bf5a109c",
        "filename": "Qwen3.5-4B-Q4_K_M.gguf", "size": 3032091584,
        "sha256": "217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14",
        "base_repo": "Qwen/Qwen3.5-4B", "base_revision": "851bf6e806efd8d0a36b00ddf55e13ccb7b8cd0a",
    },
}


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_verified(url, destination, expected_sha256=None, expected_size=None):
    """Resume a partial file; promote it only after complete length/hash checks."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if expected_sha256 and sha256_file(destination) == expected_sha256 and (expected_size is None or destination.stat().st_size == expected_size):
            print("已校验，跳过下载: " + destination.name, flush=True)
            return destination
        if not expected_sha256:
            return destination
        raise ValueError("已有文件校验失败，请保留排查后移走再下载: " + str(destination))
    partial = destination.with_name(destination.name + ".part")
    for attempt in range(3):
        try:
            offset = partial.stat().st_size if partial.exists() else 0
            if expected_size is not None and offset == expected_size:
                break
            headers = {"User-Agent": "cuhk-java-agent-build/1", "Accept-Encoding": "identity"}
            if offset:
                headers["Range"] = "bytes={}-".format(offset)
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as response:
                if response.status == 206:
                    if not response.headers.get("Content-Range", "").startswith("bytes {}-".format(offset)):
                        raise ValueError("服务器返回的续传区间不匹配")
                    mode = "ab"
                else:
                    offset, mode = 0, "wb"
                total = offset
                last = time.monotonic()
                with partial.open(mode) as stream:
                    for chunk in iter(lambda: response.read(1024 * 1024), b""):
                        stream.write(chunk)
                        total += len(chunk)
                        if expected_size is not None and total > expected_size:
                            raise ValueError("下载长度超过官方记录")
                        if time.monotonic() - last >= 10:
                            print("{}: {:.1f} MiB{}".format(destination.name, total / 2**20,
                                  " / {:.1f} MiB".format(expected_size / 2**20) if expected_size else ""), flush=True)
                            last = time.monotonic()
            if expected_size is not None and partial.stat().st_size != expected_size:
                raise OSError("下载尚未完整，将重试续传")
            break
        except (OSError, ValueError) as exc:
            if attempt == 2:
                raise
            print("下载重试 {}: {}".format(attempt + 1, exc), flush=True)
            time.sleep(1)
    if expected_sha256 and sha256_file(partial) != expected_sha256:
        raise ValueError("SHA-256 不匹配，保留 .part，未写入最终模型: " + str(partial))
    os.replace(partial, destination)
    print("下载校验完成: " + destination.name, flush=True)
    return destination


def main(argv=None):
    parser = argparse.ArgumentParser(description="下载 Qwen3.5 通用模型 Q4_K_M；仅在联网准备机运行")
    parser.add_argument("--model", choices=["primary", "fallback", "all"], default="all")
    parser.add_argument("--profile", choices=["general", "legacy-java"], default="general")
    parser.add_argument("--output", type=Path, default=ROOT / "usb_dist/models")
    args = parser.parse_args(argv)
    args.output.mkdir(parents=True, exist_ok=True)
    manifest_path = args.output / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {"schema_version": 1, "models": {}}
    selected = MODELS if args.profile == "general" else LEGACY_MODELS
    for name in selected if args.model == "all" else [args.model]:
        spec = selected[name]
        prefix = "https://huggingface.co/{}/resolve/{}/".format(spec["repo"], spec["revision"])
        download_verified(prefix + spec["filename"] + "?download=true", args.output / spec["filename"], spec["sha256"], spec["size"])
        with (args.output / spec["filename"]).open("rb") as stream:
            if stream.read(4) != b"GGUF":
                raise ValueError("模型头不是 GGUF")
        documents = {}
        base_prefix = "https://huggingface.co/{}/resolve/{}/".format(spec.get("base_repo", spec["repo"]), spec.get("base_revision", spec["revision"]))
        for url, suffix in ((base_prefix + "LICENSE", "LICENSE.txt"), (base_prefix + "README.md", "MODEL_CARD.md"),
                            (prefix + "README.md", "QUANTIZATION.md")):
            filename = Path(spec["filename"]).stem + "." + suffix
            path = download_verified(url, args.output / filename)
            documents[filename] = {"sha256": sha256_file(path), "size": path.stat().st_size, "source": url}
        manifest["models"][name] = dict(spec, source=prefix + spec["filename"], documents=documents)
        temporary = manifest_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(temporary, manifest_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
