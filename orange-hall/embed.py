"""Optional local semantic embeddings for Hybrid RAG (BM25 + Vector RRF).

Supports two lightweight backends without breaking zero-dependency operation:
1. Board-local ONNX (`BAAI/bge-small-zh-v1.5`) via `onnxruntime` + pure-Python
   WordPiece tokenizer (~30 MB INT8 model, ~20-40 ms/query on Orange Pi ARM64).
2. Optional Ollama `/api/embeddings` when `ORANGE_HALL_EMBED_MODEL` is set.

Document embeddings are cached to disk keyed by a SHA-256 fingerprint of the
corpus so restarts load vectors in milliseconds. When no backend is installed,
every call degrades cleanly and `kb.py` falls back to pure BM25.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import sys
import threading
from urllib.parse import urlsplit

EMBED_DIR = Path(os.environ.get("ORANGE_HALL_EMBED_DIR")
                 or Path.home() / ".local/share/orange-speech/embed")
ASR_LIB = Path.home() / ".local/share/orange-speech/asr-plus/lib"
CACHE_PATH = Path(os.environ.get("ORANGE_HALL_EMBED_CACHE")
                  or Path.home() / ".local/share/orange-hall/embed_cache.json")
BGE_QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："
MAX_SEQ_LEN = 128


def _ensure_ort():
    if ASR_LIB.is_dir() and str(ASR_LIB) not in sys.path:
        sys.path.append(str(ASR_LIB))
    import numpy as np
    import onnxruntime as ort
    return np, ort


def _is_cjk(cp: int) -> bool:
    return (
        0x4E00 <= cp <= 0x9FFF
        or 0x3400 <= cp <= 0x4DBF
        or 0x20000 <= cp <= 0x2A6DF
        or 0xF900 <= cp <= 0xFAFF
    )


def _is_punct(ch: str) -> bool:
    cp = ord(ch)
    if (33 <= cp <= 47) or (58 <= cp <= 64) or (91 <= cp <= 96) or (123 <= cp <= 126):
        return True
    return ch in "，。！？、；：（）【】《》“”‘’—…·"


class WordPiece:
    """Minimal BERT/BGE Chinese WordPiece tokenizer using only stdlib."""

    def __init__(self, vocab_path: Path):
        self.vocab: dict[str, int] = {}
        with open(vocab_path, "r", encoding="utf-8") as fh:
            for idx, line in enumerate(fh):
                token = line.rstrip("\r\n")
                if token:
                    self.vocab[token] = idx
        self.cls_id = self.vocab.get("[CLS]", 101)
        self.sep_id = self.vocab.get("[SEP]", 102)
        self.unk_id = self.vocab.get("[UNK]", 100)

    def _basic_tokens(self, text: str) -> list[str]:
        out: list[str] = []
        buf: list[str] = []
        for ch in str(text or "").strip().lower():
            if ch.isspace():
                if buf:
                    out.append("".join(buf))
                    buf.clear()
            elif _is_cjk(ord(ch)) or _is_punct(ch):
                if buf:
                    out.append("".join(buf))
                    buf.clear()
                out.append(ch)
            else:
                buf.append(ch)
        if buf:
            out.append("".join(buf))
        return out

    def encode(self, text: str, max_len: int = MAX_SEQ_LEN) -> tuple[list[int], list[int]]:
        ids = [self.cls_id]
        for token in self._basic_tokens(text):
            if len(ids) >= max_len - 1:
                break
            if token in self.vocab:
                ids.append(self.vocab[token])
                continue
            start = 0
            sub: list[int] = []
            bad = False
            while start < len(token):
                end = len(token)
                found = None
                while start < end:
                    piece = token[start:end]
                    if start > 0:
                        piece = "##" + piece
                    if piece in self.vocab:
                        found = self.vocab[piece]
                        break
                    end -= 1
                if found is None:
                    bad = True
                    break
                sub.append(found)
                start = end
            if bad:
                ids.append(self.unk_id)
            else:
                ids.extend(sub[: max(0, max_len - 1 - len(ids))])
        ids.append(self.sep_id)
        mask = [1] * len(ids)
        return ids, mask


class OnnxEmbedder:
    """Runs BAAI/bge-small-zh-v1.5 (INT8 or FP32) locally on CPU."""

    def __init__(self, folder: Path = EMBED_DIR):
        np, ort = _ensure_ort()
        vocab = folder / "vocab.txt"
        model = next(
            (folder / name for name in ("model_quantized.onnx", "model_int8.onnx", "model.onnx")
             if (folder / name).is_file()),
            None,
        )
        if not vocab.is_file() or model is None:
            raise FileNotFoundError(f"embedding model missing in {folder}")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = int(os.environ.get("ORANGE_HALL_EMBED_THREADS", "2"))
        opts.inter_op_num_threads = 1
        self.np = np
        self.tok = WordPiece(vocab)
        self.sess = ort.InferenceSession(str(model), sess_options=opts,
                                         providers=["CPUExecutionProvider"])
        self.inputs = {inp.name for inp in self.sess.get_inputs()}
        self.name = f"onnx:{model.name}"

    def encode_one(self, text: str) -> list[float]:
        ids, mask = self.tok.encode(text)
        np = self.np
        feed = {
            "input_ids": np.asarray([ids], dtype=np.int64),
            "attention_mask": np.asarray([mask], dtype=np.int64),
        }
        if "token_type_ids" in self.inputs:
            feed["token_type_ids"] = np.zeros((1, len(ids)), dtype=np.int64)
        out = self.sess.run(None, feed)[0]
        # BGE uses CLS token pooling (index 0) + L2 normalization
        vec = out[0, 0] if out.ndim == 3 else out[0]
        norm = float(np.linalg.norm(vec))
        if norm > 1e-12:
            vec = vec / norm
        return [round(float(x), 6) for x in vec]


class OllamaEmbedder:
    """Optional Ollama /api/embeddings fallback when ORANGE_HALL_EMBED_MODEL is set."""

    def __init__(self, base_url: str, model: str):
        parts = urlsplit(base_url.rstrip("/"))
        self.host = parts.hostname or "127.0.0.1"
        self.port = parts.port or 11434
        self.path = (parts.path or "").rstrip("/") + "/api/embeddings"
        self.model = model
        self.name = f"ollama:{model}"

    def encode_one(self, text: str) -> list[float]:
        body = json.dumps({"model": self.model, "prompt": text}, ensure_ascii=False).encode("utf-8")
        conn = http.client.HTTPConnection(self.host, self.port, timeout=4.0)
        try:
            conn.request("POST", self.path, body=body, headers={"Content-Type": "application/json"})
            res = conn.getresponse()
            raw = res.read(1 << 20)
            if res.status != 200:
                raise RuntimeError(f"ollama embed HTTP {res.status}")
            vec = json.loads(raw.decode("utf-8")).get("embedding") or []
        finally:
            conn.close()
        norm = math.sqrt(sum(x * x for x in vec))
        if norm > 1e-12:
            vec = [round(x / norm, 6) for x in vec]
        return vec


class VectorIndex:
    """Thread-safe vector store with disk caching and silent degradation."""

    def __init__(self):
        self._lock = threading.Lock()
        self._backend = None
        self._ids: list[str] = []
        self._vecs: list[list[float]] = []
        self._fingerprint = ""

    def setup(self) -> str | None:
        backend = None
        try:
            backend = OnnxEmbedder(EMBED_DIR)
        except Exception:
            model = (os.environ.get("ORANGE_HALL_EMBED_MODEL") or "").strip()
            if model:
                base = os.environ.get("ORANGE_HALL_LLM", "http://127.0.0.1:11434")
                backend = OllamaEmbedder(base, model)
        with self._lock:
            self._backend = backend
        return backend.name if backend else None

    def available(self) -> bool:
        with self._lock:
            return self._backend is not None

    def name(self) -> str:
        with self._lock:
            return self._backend.name if self._backend else ""

    def ready(self) -> bool:
        with self._lock:
            return self._backend is not None and bool(self._ids)

    def _digest(self, backend_name: str, docs: list[tuple[str, str]]) -> str:
        h = hashlib.sha256(backend_name.encode("utf-8"))
        for doc_id, text in docs:
            h.update(doc_id.encode("utf-8"))
            h.update(b"\0")
            h.update(text.encode("utf-8"))
            h.update(b"\n")
        return h.hexdigest()

    def build(self, docs: list[tuple[str, str]]) -> bool:
        with self._lock:
            backend = self._backend
        if backend is None or not docs:
            return False
        fp = self._digest(backend.name, docs)
        with self._lock:
            if fp == self._fingerprint and self._ids:
                return True
        # Try loading cached vectors from disk
        try:
            if CACHE_PATH.is_file():
                cached = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
                if cached.get("fingerprint") == fp and len(cached.get("ids", [])) == len(docs):
                    with self._lock:
                        self._ids = cached["ids"]
                        self._vecs = cached["vecs"]
                        self._fingerprint = fp
                    return True
        except Exception:
            pass
        ids, vecs = [], []
        try:
            for doc_id, text in docs:
                vec = backend.encode_one(text[:260])
                if not vec:
                    return False
                ids.append(doc_id)
                vecs.append(vec)
        except Exception:
            return False
        with self._lock:
            self._ids = ids
            self._vecs = vecs
            self._fingerprint = fp
        try:
            CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = CACHE_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps({"fingerprint": fp, "ids": ids, "vecs": vecs}), encoding="utf-8")
            os.replace(tmp, CACHE_PATH)
        except OSError:
            pass
        return True

    def search(self, query: str, k: int = 6, min_sim: float = 0.52) -> list[tuple[str, float]]:
        with self._lock:
            backend = self._backend
            ids = self._ids
            vecs = self._vecs
        if backend is None or not ids or not query.strip():
            return []
        prompt = BGE_QUERY_PREFIX + query.strip() if isinstance(backend, OnnxEmbedder) else query.strip()
        try:
            qvec = backend.encode_one(prompt)
        except Exception:
            return []
        if not qvec:
            return []
        scored = []
        for doc_id, dvec in zip(ids, vecs):
            if len(dvec) != len(qvec):
                continue
            sim = sum(a * b for a, b in zip(qvec, dvec))
            if sim >= min_sim:
                scored.append((doc_id, round(sim, 4)))
        scored.sort(key=lambda pair: pair[1], reverse=True)
        return scored[: max(1, int(k))]


INDEX = VectorIndex()
