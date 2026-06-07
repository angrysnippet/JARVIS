"""Embedding providers (Layer 9 / Part 5 embedding pipeline).

The spec calls for ``nomic-embed-text-v1.5`` (768-dim) served by Ollama. That is
the preferred provider and is used automatically when Ollama is reachable. When
it is not (e.g. Ollama not installed yet), we fall back to a dependency-light
``HashingEmbeddings`` so the whole memory system still works and is testable.

All providers expose:
    .name  -> str signature (stored per-vector so we can detect model changes)
    .dim   -> int
    .embed(texts: list[str]) -> list[list[float]]   (L2-normalized)
"""
from __future__ import annotations

import hashlib
import re

import numpy as np
import requests

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = {
    "the", "a", "an", "of", "to", "for", "and", "or", "is", "are", "be", "was",
    "in", "on", "at", "by", "with", "as", "it", "its", "this", "that", "these",
    "i", "me", "my", "he", "his", "him", "do", "does", "did", "what", "how",
    "when", "where", "why", "which", "his", "her",
}


def _l2_normalize(vecs: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(vecs, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return vecs / norms


# Longest-first suffixes for a light stemmer. This only affects the hashing
# fallback (it normalizes lexical variants like valuation/value, prefers/prefer
# so overlap is detected). The real embedding model does its own tokenization.
_SUFFIXES = ("ization", "isation", "ation", "ement", "ness", "ing", "edly",
             "ies", "ied", "ed", "ly", "es", "s")


def _stem(token: str) -> str:
    for suf in _SUFFIXES:
        if token.endswith(suf) and len(token) - len(suf) >= 3:
            token = token[: -len(suf)]
            break
    if len(token) > 3 and token.endswith("e"):
        token = token[:-1]  # merge value/valu, use/us
    return token


def _tokens(text: str) -> list[str]:
    return [_stem(t) for t in _TOKEN_RE.findall(text.lower())
            if t not in _STOPWORDS and len(t) > 1]


class HashingEmbeddings:
    """Deterministic feature-hashing embedding (the signed hashing trick).

    Hashes unigrams + adjacent bigrams into a fixed-width vector with sublinear
    term weighting. Offline, no model download, fully deterministic. It captures
    lexical overlap robustly (order/position independent) — better than
    substring matching, though it is not a true semantic model. Install Ollama +
    nomic-embed-text for real semantics; this keeps everything functional today.
    """

    def __init__(self, dim: int = 768):
        self.dim = dim
        self.name = f"hashing:{dim}"

    def _hash(self, token: str) -> tuple[int, float]:
        h = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(h[:4], "little") % self.dim
        sign = 1.0 if (h[4] & 1) else -1.0
        return idx, sign

    def _embed_one(self, text: str) -> np.ndarray:
        vec = np.zeros(self.dim, dtype=np.float32)
        toks = _tokens(text)
        if not toks:
            return vec
        features = list(toks)
        features += [f"{a}_{b}" for a, b in zip(toks, toks[1:])]  # bigrams
        counts: dict[str, int] = {}
        for f in features:
            counts[f] = counts.get(f, 0) + 1
        for feat, c in counts.items():
            idx, sign = self._hash(feat)
            vec[idx] += sign * (1.0 + np.log(c))  # sublinear tf
        return vec

    def embed(self, texts: list[str]) -> list[list[float]]:
        mat = np.vstack([self._embed_one(t) for t in texts])
        mat = _l2_normalize(mat)
        return mat.tolist()


class OllamaEmbeddings:
    """nomic-embed-text via Ollama (the spec's preferred provider)."""

    def __init__(self, endpoint: str = "http://127.0.0.1:11434",
                 model: str = "nomic-embed-text", dim: int = 768):
        # IPv4 host: 'localhost' stalls ~2s per call on Windows (IPv6 fallback).
        self.base = endpoint.rstrip("/").replace("localhost", "127.0.0.1")
        self.model = model
        self.dim = dim
        self.name = f"ollama:{model}"

    @staticmethod
    def reachable(endpoint: str = "http://127.0.0.1:11434") -> bool:
        try:
            requests.get(endpoint.rstrip("/").replace("localhost", "127.0.0.1")
                         + "/api/tags", timeout=2)
            return True
        except requests.RequestException:
            return False

    def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for t in texts:
            resp = requests.post(
                f"{self.base}/api/embeddings",
                json={"model": self.model, "prompt": t},
                timeout=60,
            )
            resp.raise_for_status()
            out.append(resp.json()["embedding"])
        mat = _l2_normalize(np.asarray(out, dtype=np.float32))
        return mat.tolist()


def get_embedding_provider(config=None):
    """Pick a provider: Ollama nomic-embed if reachable, else hashing fallback."""
    endpoint = "http://localhost:11434"
    model = "nomic-embed-text"
    if config is not None:
        endpoint = config.get("brain", "local", "endpoint",
                              default=endpoint).rsplit("/api/", 1)[0]
        model = config.get("memory", "embedding_model", default=model)

    if OllamaEmbeddings.reachable(endpoint):
        try:
            provider = OllamaEmbeddings(endpoint=endpoint, model=model)
            provider.embed(["probe"])  # confirm the model is actually pulled
            return provider
        except Exception:
            pass
    return HashingEmbeddings()
