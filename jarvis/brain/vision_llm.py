"""Local vision brain — sends a screenshot + prompt to an Ollama vision model.

Mirrors LocalBrain but for image understanding (qwen2.5vl / llava / moondream).
Kept separate so the text brain stays lean and the vision model is only loaded
when Jarvis is actually asked to look at something.
"""
from __future__ import annotations

import base64

import requests

from .local_llm import normalize_endpoint


class LocalVision:
    def __init__(self, endpoint: str, model: str, timeout: int = 180,
                 keep_alive: str = "5m"):
        self.endpoint = normalize_endpoint(endpoint)   # .../api/chat (IPv4)
        self.model = model
        self.timeout = timeout
        self.keep_alive = keep_alive      # shorter than the text brain: vision is occasional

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

    def see(self, prompt: str, image_png: bytes) -> str:
        """Describe/answer about an image. Returns text or an ERROR string."""
        b64 = base64.b64encode(image_png).decode("ascii")
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt, "images": [b64]}],
            "stream": False,
            "keep_alive": self.keep_alive,
        }
        try:
            r = requests.post(self.endpoint, json=payload, timeout=self.timeout)
            r.raise_for_status()
            return r.json().get("message", {}).get("content", "") or "(no description)"
        except requests.RequestException as e:
            return f"ERROR: vision model call failed: {e}"
