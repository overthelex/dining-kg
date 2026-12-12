"""Text embeddings from an Azure deployment, stored so that a text is embedded once.

Vectors are kept in ``.cache/emb.sqlite`` as float32 blobs under (model, text hash) and returned
L2-normalised, so a dot product is the cosine similarity.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import ssl
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import certifi
import numpy as np

from .llm import load_env

# deployment -> (resource, USD per 1M tokens)
EMBED_MODELS = {
    "text-embedding-3-large": ("LEXAI", 0.13),
    "text-embedding-3-small": ("LEXAI", 0.02),
}


class Embedder:
    def __init__(self, model: str = "text-embedding-3-large", cache_path: str | Path = ".cache/emb.sqlite"):
        load_env()
        self.model = model
        self.resource, self.price = EMBED_MODELS[model]
        Path(cache_path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(cache_path, check_same_thread=False)
        self.db.execute("create table if not exists emb (model text, k text, v blob, primary key (model, k))")
        self.lock = threading.Lock()
        self.ssl = ssl.create_default_context(cafile=certifi.where())
        self.tokens = 0            # tokens paid for in this run (stored vectors cost nothing)
        self.calls = 0
        self.latency_ms: list[float] = []

    @staticmethod
    def _key(text: str) -> str:
        return hashlib.sha256(text.encode()).hexdigest()

    def _call(self, texts: list[str]) -> list[np.ndarray]:
        url = os.environ[f"AZURE_{self.resource}_ENDPOINT"].rstrip("/") + "/openai/v1/embeddings"
        req = urllib.request.Request(url, json.dumps({"model": self.model, "input": texts}).encode(), {
            "api-key": os.environ[f"AZURE_{self.resource}_KEY"], "content-type": "application/json"})
        err = None
        for attempt in range(8):
            t0 = time.perf_counter()
            try:
                with urllib.request.urlopen(req, timeout=120, context=self.ssl) as r:
                    j = json.loads(r.read())
                with self.lock:
                    self.tokens += j.get("usage", {}).get("total_tokens", 0)
                    self.calls += 1
                    self.latency_ms.append((time.perf_counter() - t0) * 1000)
                out = [None] * len(texts)
                for d in j["data"]:
                    v = np.asarray(d["embedding"], np.float32)
                    out[d["index"]] = v / (np.linalg.norm(v) or 1.0)
                return out
            except urllib.error.HTTPError as e:
                err = f"http {e.code}: {e.read()[:200].decode(errors='replace')}"
                if e.code not in (408, 429, 500, 502, 503, 504):
                    break
                time.sleep(min(60, 10 * (attempt + 1)) if e.code == 429 else 2 ** attempt)
            except Exception as e:
                err = f"{type(e).__name__}: {e}"
                time.sleep(min(30, 2 ** attempt))
        raise RuntimeError(f"embedding call failed: {err}")

    def get(self, texts: list[str], batch: int = 256, workers: int = 4) -> np.ndarray:
        """-> array (len(texts), dim), rows L2-normalised, in the order given."""
        keys = [self._key(t) for t in texts]
        have: dict[str, np.ndarray] = {}
        uniq = list(dict.fromkeys(keys))
        with self.lock:
            for i in range(0, len(uniq), 500):
                part = uniq[i:i + 500]
                for k, v in self.db.execute(f"select k, v from emb where model = ? and k in ({','.join('?' * len(part))})",
                                            (self.model, *part)):
                    have[k] = np.frombuffer(v, np.float32)
        todo = {}
        for k, t in zip(keys, texts):
            if k not in have:
                todo.setdefault(k, t)
        items = list(todo.items())
        chunks = [items[i:i + batch] for i in range(0, len(items), batch)]

        def run(chunk):
            vs = self._call([t for _, t in chunk])
            with self.lock:
                self.db.executemany("insert or replace into emb values (?,?,?)",
                                    [(self.model, k, v.tobytes()) for (k, _), v in zip(chunk, vs)])
                self.db.commit()
            return [(k, v) for (k, _), v in zip(chunk, vs)]
        if chunks:
            with ThreadPoolExecutor(workers) as ex:
                for got in ex.map(run, chunks):
                    have.update(got)
        return np.stack([have[k] for k in keys]) if keys else np.zeros((0, 0), np.float32)

    def usd(self) -> float:
        return self.tokens * self.price / 1e6
