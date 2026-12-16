#!/usr/bin/env python3
"""Download and verify local Chinese embedding model (BAAI/bge-small-zh-v1.5 ONNX).

Installs into ~/.local/share/orange-speech/embed so the Orange Pi can run
offline semantic Hybrid RAG (~30 MB quantized model, ~20-40 ms per query).
Usage:
    python3 setup_embed.py
    HF_ENDPOINT=https://hf-mirror.com python3 setup_embed.py
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
import urllib.request

from embed import EMBED_DIR

MIRROR = os.environ.get("HF_ENDPOINT", "https://hf-mirror.com").rstrip("/")
REPO = "Xenova/bge-small-zh-v1.5"
FILES = (
    ("onnx/model_quantized.onnx", "model_quantized.onnx"),
    ("vocab.txt", "vocab.txt"),
)


def download(url: str, dest: Path) -> None:
    print("downloading", url, "->", dest, flush=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "orange-hall/1.0"})
    with urllib.request.urlopen(req, timeout=120) as res, open(tmp, "wb") as out:
        total = 0
        while True:
            chunk = res.read(1 << 16)
            if not chunk:
                break
            out.write(chunk)
            total += len(chunk)
    os.replace(tmp, dest)
    print(f"saved {dest.name} ({total / (1024 * 1024):.2f} MB)", flush=True)


def main() -> int:
    EMBED_DIR.mkdir(parents=True, exist_ok=True)
    for remote, local in FILES:
        dest = EMBED_DIR / local
        if dest.is_file() and dest.stat().st_size > 1024:
            print("exists:", dest, flush=True)
            continue
        url = f"{MIRROR}/{REPO}/resolve/main/{remote}"
        download(url, dest)
    try:
        from embed import OnnxEmbedder
        emb = OnnxEmbedder(EMBED_DIR)
        vec = emb.encode_one("立德楼有哪些办事处")
        print(f"OK {emb.name}: dim={len(vec)}", flush=True)
        return 0
    except Exception as ex:
        print("model downloaded, but onnxruntime self-test failed:", type(ex).__name__, ex, flush=True)
        print("install dependency: pip3 install onnxruntime numpy", flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
