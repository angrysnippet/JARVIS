"""Memory Writer (Layer 9, Part 5.1 implicit extraction).

After a conversation, an LLM reads the transcript and extracts NEW factual
claims about Aditya, his work, preferences, frameworks, and projects. Each
extracted fact is run through the store's dedup pipeline, so duplicates bump a
reference count and possible contradictions get flagged rather than overwritten.

The extractor prefers the local model (cheap, private — the spec routes memory
extraction to Qwen3-8B), but accepts any callable that maps a prompt to text.
Falls back to Claude when a cloud completion function is provided and no local
model is available.
"""
from __future__ import annotations

import json
import re

EXTRACTION_SYSTEM = """You extract durable facts from a conversation transcript.

Read the transcript and extract any NEW factual claims about the user (Aditya),
his work, his preferences, his frameworks, or his projects. For each fact output
an object with:
- content: the claim in third person, self-contained, one sentence
- category: one of preference | fact | framework | contact | project
- confidence: 0.0-1.0 (how durable vs one-off this is)

Rules:
- Only durable, reusable facts. Skip pleasantries, one-off task details, and
  anything already obvious.
- No speculation. Only what the transcript supports.
- Return STRICT JSON: {"facts": [ ... ]}. If nothing qualifies, return
  {"facts": []}. Output JSON only, no prose."""


def _format_transcript(messages: list[dict]) -> str:
    lines: list[str] = []
    for m in messages:
        role = m.get("role", "?")
        content = m.get("content", "")
        if isinstance(content, list):  # tool blocks etc.
            parts = []
            for b in content:
                if isinstance(b, dict) and b.get("type") == "text":
                    parts.append(b["text"])
            content = " ".join(parts)
        if content:
            lines.append(f"{role.upper()}: {content}")
    return "\n".join(lines)


def _parse_facts(raw: str) -> list[dict]:
    # Tolerate code fences / stray prose around the JSON.
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        return []
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return []
    facts = data.get("facts", [])
    out = []
    for f in facts:
        content = (f.get("content") or "").strip()
        if not content:
            continue
        category = f.get("category", "fact")
        if category not in ("preference", "fact", "framework", "contact", "project"):
            category = "fact"
        out.append({
            "content": content,
            "category": category,
            "confidence": float(f.get("confidence", 0.7)),
        })
    return out


class MemoryWriter:
    def __init__(self, store, complete_fn):
        """complete_fn(system: str, user: str) -> str  (a non-streaming LLM call)."""
        self.store = store
        self.complete_fn = complete_fn

    def extract_and_store(self, messages: list[dict]) -> dict:
        transcript = _format_transcript(messages)
        if not transcript.strip():
            return {"extracted": 0, "results": []}

        raw = self.complete_fn(EXTRACTION_SYSTEM, transcript)
        facts = _parse_facts(raw)

        results = []
        for f in facts:
            res = self.store.remember(
                f["content"], category=f["category"],
                source="extracted", confidence=f["confidence"],
            )
            res["content"] = f["content"]
            results.append(res)
        return {"extracted": len(facts), "results": results}
