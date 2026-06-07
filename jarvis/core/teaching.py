"""Inline teaching detection (Layer 5 `memory_write` intent).

Lets Aditya teach Jarvis mid-conversation — "remember that I prefer DCF",
"from now on use crores for India" — and have it saved to memory immediately,
in chat or voice, without a separate command. Detection is rule-based (fast,
free, offline): no LLM call needed to recognise a teaching utterance.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# Each pattern captures the taught clause in group 1. Ordered most-specific
# first. The category hints whether it's a standing preference or a plain fact.
_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"^(?:please\s+)?remember\s+that\s+(.+)", re.I), "fact"),
    (re.compile(r"^(?:please\s+)?remember[,:]?\s+(.+)", re.I), "fact"),
    (re.compile(r"^don'?t\s+forget\s+(?:that\s+)?(.+)", re.I), "fact"),
    (re.compile(r"^note\s+that\s+(.+)", re.I), "fact"),
    (re.compile(r"^from\s+now\s+on,?\s+(.+)", re.I), "preference"),
    (re.compile(r"^my\s+preference\s+is\s+(?:to\s+)?(.+)", re.I), "preference"),
    (re.compile(r"^i\s+(?:always|usually|prefer\s+to)\s+(.+)", re.I), "preference"),
    (re.compile(r"^i\s+prefer\s+(.+)", re.I), "preference"),
]

# Leading noise to strip (wake word, fillers).
_PREFIX = re.compile(r"^(?:hey\s+)?jarvis[,\s]+|^(?:ok|okay|so|and)[,\s]+", re.I)

# First -> third person, applied to the captured clause for tidy stored facts.
_PRONOUN = [
    (re.compile(r"\bI'm\b", re.I), "Aditya is"),
    (re.compile(r"\bI've\b", re.I), "Aditya has"),
    (re.compile(r"\bI'll\b", re.I), "Aditya will"),
    (re.compile(r"\bmy\b", re.I), "Aditya's"),
    (re.compile(r"\bmine\b", re.I), "Aditya's"),
    (re.compile(r"\bme\b", re.I), "Aditya"),
    (re.compile(r"\bI\b"), "Aditya"),
]
# Fix the most common verb-agreement artifacts from "I" -> "Aditya".
_VERB_FIX = [
    (re.compile(r"\bAditya prefer\b"), "Aditya prefers"),
    (re.compile(r"\bAditya like\b"), "Aditya likes"),
    (re.compile(r"\bAditya use\b"), "Aditya uses"),
    (re.compile(r"\bAditya want\b"), "Aditya wants"),
    (re.compile(r"\bAditya value\b"), "Aditya values"),
    (re.compile(r"\bAditya rely\b"), "Aditya relies"),
    (re.compile(r"\bAditya run\b"), "Aditya runs"),
    (re.compile(r"\bAditya need\b"), "Aditya needs"),
]


@dataclass
class Teaching:
    content: str
    category: str


def _to_third_person(clause: str) -> str:
    for rx, repl in _PRONOUN:
        clause = rx.sub(repl, clause)
    for rx, repl in _VERB_FIX:
        clause = rx.sub(repl, clause)
    return clause


def detect_teaching(text: str) -> Teaching | None:
    """Return the fact to store if `text` is a teaching utterance, else None."""
    t = _PREFIX.sub("", text.strip()).strip()
    for pattern, category in _PATTERNS:
        m = pattern.match(t)
        if m:
            clause = m.group(1).strip().rstrip(".")
            if len(clause) < 3:
                return None
            content = _to_third_person(clause)
            # Capitalise first letter for a tidy stored fact.
            content = content[0].upper() + content[1:]
            return Teaching(content=content, category=category)
    return None
