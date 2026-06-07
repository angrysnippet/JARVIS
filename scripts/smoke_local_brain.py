"""Verify the local (Ollama) brain's tool-use loop and inline teaching, with
Ollama's HTTP responses MOCKED (no Ollama install needed). Proves: schema
conversion, the agentic tool loop (tool_call -> dispatch -> tool result ->
final answer), and that teaching is detected before the brain is ever called.
"""
import json as _json

import jarvis.brain.local_llm as local_llm
from jarvis.brain.local_llm import LocalBrain, _to_ollama_tools
from jarvis.core.teaching import detect_teaching


# --- 1. schema conversion (Anthropic -> Ollama function format) ---
anthropic_schemas = [{
    "name": "web_search",
    "description": "search the web",
    "input_schema": {"type": "object", "properties": {"query": {"type": "string"}},
                     "required": ["query"]},
}]
ollama_tools = _to_ollama_tools(anthropic_schemas)
assert ollama_tools[0]["type"] == "function"
assert ollama_tools[0]["function"]["name"] == "web_search"
assert ollama_tools[0]["function"]["parameters"]["required"] == ["query"]
print("1. schema conversion OK:", ollama_tools[0]["function"]["name"])


# --- 2. agentic tool loop with a mocked Ollama endpoint (streamed) ---
class FakeResp:
    """Mocks a streamed Ollama /api/chat response: one NDJSON line, done=True,
    and works as a context manager (the brain uses `with requests.post(...)`)."""

    def __init__(self, payload):
        self._lines = [_json.dumps({"message": payload["message"],
                                    "done": True}).encode()]

    def raise_for_status(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_lines(self):
        return iter(self._lines)

    def json(self):   # for non-streaming callers (complete/preload)
        return _json.loads(self._lines[0].decode())


class FakeRegistry:
    def anthropic_schemas(self):
        return anthropic_schemas

    def dispatch(self, name, args):
        return f"(results for {args.get('query')})"


# Scripted Ollama turns: first a tool_call, then a final answer.
_turns = [
    {"message": {"role": "assistant", "content": "",
                 "tool_calls": [{"function": {"name": "web_search",
                                              "arguments": {"query": "WACC"}}}]}},
    {"message": {"role": "assistant",
                 "content": "WACC blends the cost of equity and debt by weight."}},
]
_calls = {"n": 0}


def fake_post(url, json=None, timeout=None, **kw):
    payload = _turns[_calls["n"]]
    _calls["n"] += 1
    # assert tools were forwarded on the first call
    if _calls["n"] == 1:
        assert "tools" in json and json["tools"][0]["function"]["name"] == "web_search"
    return FakeResp(payload)


local_llm.requests.post = fake_post

brain = LocalBrain("http://localhost:11434/api/chat", "qwen3:8b")
tools_used = []
out_text = []
messages = [{"role": "user", "content": "what is WACC"}]
reply = brain.run("You are Jarvis.", messages, registry=FakeRegistry(),
                  on_text=out_text.append,
                  on_tool=lambda n, a: tools_used.append((n, a)))

print("2. tool loop OK")
print("   tool used:", tools_used)
print("   final reply:", reply)
assert tools_used == [("web_search", {"query": "WACC"})]
assert "WACC blends" in reply
# transcript should include assistant + tool + assistant turns
roles = [m["role"] for m in messages]
print("   transcript roles:", roles)
assert "tool" in roles


# --- 3. teaching is detected before any brain call ---
assert detect_teaching("remember that I use LCOE for energy projects") is not None
assert detect_teaching("what is the WACC formula") is None
print("3. teaching detection OK")

print("\nLOCAL BRAIN + TEACHING VERIFIED (Ollama mocked)")
