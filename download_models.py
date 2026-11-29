#!/usr/bin/env python3
"""Build-time only: download revision-pinned official Qwen GGUFs and verify SHA-256."""

import argparse
import hashlib
import json
import os
import time
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parent
MODELS = {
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
    parser = argparse.ArgumentParser(description="下载官方 Qwen2.5-Coder Q4_K_M；仅在联网打包机运行")
    parser.add_argument("--model", choices=["primary", "fallback", "all"], default="all")
    parser.add_argument("--output", type=Path, default=ROOT / "usb_dist/models")
    args = parser.parse_args(argv)
    args.output.mkdir(parents=True, exist_ok=True)
    manifest_path = args.output / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {"schema_version": 1, "models": {}}
    for name in MODELS if args.model == "all" else [args.model]:
        spec = MODELS[name]
        prefix = "https://huggingface.co/{}/resolve/{}/".format(spec["repo"], spec["revision"])
        download_verified(prefix + spec["filename"] + "?download=true", args.output / spec["filename"], spec["sha256"], spec["size"])
        with (args.output / spec["filename"]).open("rb") as stream:
            if stream.read(4) != b"GGUF":
                raise ValueError("模型头不是 GGUF")
        documents = {}
        for upstream, suffix in (("LICENSE", "LICENSE.txt"), ("README.md", "MODEL_CARD.md")):
            filename = name + "." + suffix
            path = download_verified(prefix + upstream, args.output / filename)
            documents[filename] = {"sha256": sha256_file(path), "size": path.stat().st_size}
        manifest["models"][name] = dict(spec, source=prefix + spec["filename"], documents=documents)
        temporary = manifest_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(temporary, manifest_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
