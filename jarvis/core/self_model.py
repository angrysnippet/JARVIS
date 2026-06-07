"""The living self-model — Jarvis learning Aditya over time (Layer 6+).

The hand-built core model lives in data/profile.md and is never touched here. This
module maintains a SEPARATE learned layer (data/self_observations.md) that deepens
through reflection on conversations, then rides into context alongside the profile.

Flow:
  reflect(exchanges) -> observe (LLM extracts durable NEW facts about Aditya)
                     -> dedupe against what's known
                     -> append, and consolidate when the list grows

Design guardrails:
  * Only durable, general truths ABOUT ADITYA (how he thinks, goals, preferences,
    what he's working on) -- never ephemeral task chatter or facts about the world.
  * Never rewrites the curated core profile; only its own append-only-then-consolidated layer.
  * Brain-agnostic: depends only on a complete_fn(system, user) -> str callable, so
    it works on the local Ollama brain or the cloud brain.
  * Best-effort: every public method swallows errors so a reflection failure can
    never break a conversation.
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

CONSOLIDATE_AT = 25        # consolidate once the raw list exceeds this many bullets


def _strip_think(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL).strip()


def _parse_list(raw: str) -> list[str]:
    """Parse an LLM reply into a list of strings (JSON array preferred, lines as fallback)."""
    raw = _strip_think(raw)
    m = re.search(r"\[.*\]", raw, flags=re.DOTALL)
    if m:
        try:
            items = json.loads(m.group(0))
            return [str(x).strip() for x in items if str(x).strip()]
        except Exception:
            pass
    out = []
    for line in raw.splitlines():
        line = line.strip().lstrip("-*0123456789.) ").strip()
        if line and len(line) > 8:
            out.append(line)
    return out


def _norm(s: str) -> set[str]:
    return set(re.sub(r"[^a-z0-9 ]", "", s.lower()).split())


class SelfModel:
    def __init__(self, path: Path, complete_fn):
        self.path = Path(path)
        self.complete = complete_fn          # (system, user) -> str

    # --- storage ---------------------------------------------------------
    def observations(self) -> list[str]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("- "):
                # drop a trailing "(date)" marker for the in-memory view
                out.append(re.sub(r"\s*\(\d{4}-\d{2}-\d{2}\)\s*$", "", line[2:]).strip())
        return out

    def _is_new(self, obs: str, known: list[str]) -> bool:
        ob = _norm(obs)
        if not ob:
            return False
        for k in known:
            kn = _norm(k)
            if not kn:
                continue
            overlap = len(ob & kn) / max(1, len(ob | kn))
            if overlap >= 0.6:          # substantially the same observation
                return False
        return True

    def _write(self, items: list[str], stamp: bool = True) -> None:
        today = date.today().isoformat()
        lines = ["# Learned observations about Aditya",
                 "_Auto-maintained by reflection. The curated core is in profile.md._", ""]
        for it in items:
            has_date = re.search(r"\(\d{4}-\d{2}-\d{2}\)$", it)
            lines.append(f"- {it}" if has_date or not stamp else f"- {it} ({today})")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # --- learning --------------------------------------------------------
    def observe(self, exchanges: list[tuple[str, str]]) -> list[str]:
        """Extract durable NEW observations about Aditya from conversation exchanges."""
        if not exchanges:
            return []
        known = self.observations()
        transcript = "\n".join(
            f"Aditya: {u}\nJarvis: {a}" for u, a in exchanges if u or a)[:6000]
        system = (
            "You maintain a living model of one specific person, Aditya. From the "
            "conversation, extract only DURABLE, GENERAL truths about ADITYA HIMSELF: "
            "how he thinks, his goals, values, preferences, constraints, and what he is "
            "working on. Rules: (1) only about Aditya, never about the assistant or the "
            "world; (2) only durable traits/state, skip one-off task details and "
            "pleasantries; (3) each item one concise third-person sentence starting "
            "'Aditya'; (4) skip anything already in KNOWN; (5) if nothing durable and "
            "new, return []. Return ONLY a JSON array of strings."
        )
        user = (f"KNOWN about Aditya:\n" + ("\n".join(f"- {k}" for k in known) or "(none)")
                + f"\n\nCONVERSATION:\n{transcript}\n\nNew durable observations (JSON array):")
        try:
            extracted = _parse_list(self.complete(system, user))
        except Exception:
            return []
        return [o for o in extracted if self._is_new(o, known)]

    def reflect(self, exchanges: list[tuple[str, str]]) -> list[str]:
        """Observe + persist. Returns the newly added observations. Never raises."""
        try:
            new = self.observe(exchanges)
            if not new:
                return []
            merged = self.observations() + new
            self._write(merged)
            if len(merged) > CONSOLIDATE_AT:
                self.consolidate()
            return new
        except Exception:
            return []

    def consolidate(self) -> None:
        """Merge/dedupe/prune the learned layer into a tight, organized set."""
        items = self.observations()
        if len(items) < 4:
            return
        system = (
            "Here is a list of learned observations about Aditya. Rewrite into a clean, "
            "deduplicated, well-organized set of concise third-person bullets. Merge "
            "overlapping items; when two contradict, keep the one that reads as more "
            "recent/specific; drop stale 'currently doing X' items superseded by newer "
            "ones; keep it tight. Return ONLY a JSON array of strings."
        )
        user = "\n".join(f"- {i}" for i in items) + "\n\nConsolidated (JSON array):"
        try:
            cleaned = _parse_list(self.complete(system, user))
            if cleaned:
                self._write(cleaned, stamp=False)
        except Exception:
            pass

    def render(self) -> str:
        return self.path.read_text(encoding="utf-8") if self.path.exists() else ""
