"""Local vision brain — sends a screenshot + prompt to an Ollama vision model.

Mirrors LocalBrain but for image understanding (qwen2.5vl / llava / moondream).
Kept separate so the text brain stays lean and the vision model is only loaded
when Jarvis is actually asked to look at something.
"""
from __future__ import annotations

import base64
import json
from typing import Callable

import requests

from .local_llm import normalize_endpoint


class LocalVision:
    def __init__(self, endpoint: str, model: str, timeout: int = 180,
                 keep_alive: str = "10m", num_predict: int = 220):
        self.endpoint = normalize_endpoint(endpoint)   # .../api/chat (IPv4)
        self.model = model
        self.timeout = timeout
        self.keep_alive = keep_alive      # keep the vision model warm between looks
        # Cap the description length: a screen read should be a few sentences, not
        # an essay. Bounding output is a direct latency win (fewer tokens to gen).
        self.num_predict = num_predict

    @property
    def _base(self) -> str:
        return self.endpoint.rsplit("/api/", 1)[0]

    def has_model(self) -> bool:
        try:
            r = requests.get(self._base + "/api/tags", timeout=3)
            names = [m.get("name", "") for m in r.json().get("models", [])]
            base = self.model.split(":")[0]
            return any(n == self.model or n.split(":")[0] == base for n in names)
        except requests.RequestException:
            return False

    def see(self, prompt: str, image_png: bytes,
            on_text: Callable[[str], None] | None = None) -> str:
        """Describe/answer about an image. Returns the full text (or an ERROR
        string). When ``on_text`` is given, tokens are STREAMED to it as they
        arrive — the eye fills in live instead of waiting for the whole reply,
        which is the big perceived-latency win for screen reads.
        """
        b64 = base64.b64encode(image_png).decode("ascii")
        stream = on_text is not None
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt, "images": [b64]}],
            "stream": stream,
            "keep_alive": self.keep_alive,
            "options": {"num_predict": self.num_predict},
        }
        try:
            if not stream:
                r = requests.post(self.endpoint, json=payload, timeout=self.timeout)
                r.raise_for_status()
                return (r.json().get("message", {}).get("content", "")
                        or "(no description)")
            parts: list[str] = []
            with requests.post(self.endpoint, json=payload, timeout=self.timeout,
                               stream=True) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    piece = (obj.get("message", {}) or {}).get("content", "") or ""
                    if piece:
                        parts.append(piece)
                        on_text(piece)
                    if obj.get("done"):
                        break
            return "".join(parts) or "(no description)"
        except requests.RequestException as e:
            return f"ERROR: vision model call failed: {e}"
