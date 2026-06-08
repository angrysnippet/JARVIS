"""Local brain — Qwen3-8B via Ollama (Layer 7, local path).

Free, private, offline. Supports the same agentic tool-use loop as the cloud
brain via Ollama's function-calling API (`/api/chat` with a `tools` array), so
local can now handle tool tasks too — no forced escalation to the cloud.
"""
from __future__ import annotations

import json
from typing import Callable

import requests

MAX_TOOL_ITERATIONS = 12


def normalize_endpoint(endpoint: str) -> str:
    """Force IPv4 for the Ollama host. On Windows, resolving ``localhost`` tries
    IPv6 (::1) first and stalls ~2s before falling back to 127.0.0.1 — and that
    delay hits EVERY call (chat, tags, embeddings). Using 127.0.0.1 directly cuts
    ~2s off each request, the single biggest latency win on this box."""
    return endpoint.replace("localhost", "127.0.0.1")


def _to_ollama_tools(anthropic_schemas: list[dict]) -> list[dict]:
    """Convert the registry's Anthropic tool schemas to Ollama function format."""
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("input_schema", {"type": "object",
                                                      "properties": {}}),
            },
        }
        for t in anthropic_schemas
    ]


class LocalBrain:
    def __init__(self, endpoint: str, model: str, timeout: int = 300,
                 think: bool | None = False, keep_alive: str = "30m"):
        self.endpoint = normalize_endpoint(endpoint)   # .../api/chat (IPv4)
        self.model = model
        self.timeout = timeout            # per-generation HTTP timeout (seconds)
        # qwen3 is a reasoning model: by default it emits a long <think> block
        # before answering, which dominates latency. think=False skips it (huge
        # speedup). Set None to omit the key entirely (for non-thinking models).
        self.think = think
        self.keep_alive = keep_alive      # keep the model loaded between calls

    def _payload(self, messages: list[dict], **extra) -> dict:
        p = {"model": self.model, "messages": messages, "stream": False,
             "keep_alive": self.keep_alive, **extra}
        if self.think is not None:
            p["think"] = self.think
        return p

    @property
    def _base(self) -> str:
        return self.endpoint.rsplit("/api/", 1)[0]

    def available(self) -> bool:
        try:
            requests.get(self._base + "/api/tags", timeout=2)
            return True
        except requests.RequestException:
            return False

    def has_model(self) -> bool:
        try:
            r = requests.get(self._base + "/api/tags", timeout=3)
            names = [m.get("name", "") for m in r.json().get("models", [])]
            base = self.model.split(":")[0]
            return any(n == self.model or n.split(":")[0] == base for n in names)
        except requests.RequestException:
            return False

    def preload(self) -> bool:
        """Load the model into VRAM ASAP (1-token generation) so the first real
        turn doesn't pay the cold-load cost. Best-effort; returns success."""
        try:
            payload = self._payload(
                [{"role": "user", "content": "hi"}], options={"num_predict": 1})
            r = requests.post(self.endpoint, json=payload, timeout=self.timeout)
            r.raise_for_status()
            return True
        except requests.RequestException:
            return False

    def complete(self, system: str, user: str) -> str:
        """One-shot, non-streaming completion (used by the memory writer)."""
        payload = self._payload([
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ])
        r = requests.post(self.endpoint, json=payload, timeout=self.timeout)
        r.raise_for_status()
        return r.json().get("message", {}).get("content", "")

    def _stream_chat(self, convo: list[dict], tools: list[dict],
                     on_text: Callable[[str], None],
                     num_predict: int | None = None) -> tuple[str, list[dict]]:
        """One streamed /api/chat call. Emits content tokens to ``on_text`` as
        they arrive and returns the full (content, tool_calls). Streaming is the
        Phase-3 latency win: first tokens reach the UI in ~1s instead of after
        the whole reply. ``num_predict`` caps output length (keeps voice replies
        snappy); None = no cap."""
        extra: dict = {}
        if tools:
            extra["tools"] = tools
        if num_predict is not None:
            extra["options"] = {"num_predict": num_predict}
        payload = self._payload(convo, stream=True, **extra)
        content_parts: list[str] = []
        tool_calls: list[dict] = []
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
                msg = obj.get("message", {}) or {}
                piece = msg.get("content", "") or ""
                if piece:
                    content_parts.append(piece)
                    on_text(piece)
                tc = msg.get("tool_calls") or []
                if tc:
                    tool_calls.extend(tc)
                if obj.get("done"):
                    break
        return "".join(content_parts), tool_calls

    def run(self, system_text: str, messages: list[dict], registry=None,
            on_text: Callable[[str], None] | None = None,
            on_tool: Callable[[str, dict], None] | None = None,
            num_predict: int | None = None) -> str:
        """Agentic loop mirroring CloudBrain.run. ``messages`` is mutated in
        place to include assistant + tool turns. ``on_text`` now receives
        streamed token *deltas*, not the whole reply. ``num_predict`` caps reply
        length per turn (snappier voice); None = uncapped."""
        on_text = on_text or (lambda s: None)
        tools = _to_ollama_tools(registry.anthropic_schemas()) if registry else []
        convo = [{"role": "system", "content": system_text}, *messages]
        final_parts: list[str] = []

        for _ in range(MAX_TOOL_ITERATIONS):
            content, tool_calls = self._stream_chat(convo, tools, on_text,
                                                    num_predict=num_predict)

            convo.append({"role": "assistant", "content": content,
                          **({"tool_calls": tool_calls} if tool_calls else {})})
            messages.append({"role": "assistant", "content": content})
            if content:
                final_parts.append(content)

            if not tool_calls:
                break

            for call in tool_calls:
                fn = call.get("function", {})
                name = fn.get("name", "")
                args = fn.get("arguments", {})
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except json.JSONDecodeError:
                        args = {}
                if on_tool:
                    on_tool(name, args)
                result = registry.dispatch(name, args) if registry else \
                    "ERROR: no tool registry"
                tool_msg = {"role": "tool", "content": str(result), "tool_name": name}
                convo.append(tool_msg)
                messages.append(tool_msg)

        return "\n".join(final_parts).strip()
