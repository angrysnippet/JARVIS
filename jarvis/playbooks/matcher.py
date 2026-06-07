"""Playbook matcher — the rule-based fast path of the Intent Classifier (Layer 5).

Two-stage, mirroring the spec:
  Stage 1 (rule-based): compile each trigger phrase into a slot-extracting regex.
    A match yields the playbook AND the extracted entities, high confidence.
  Stage 2 (embedding fallback): if no regex matches, compare the query to each
    trigger phrase (slots stripped) by cosine similarity; a match above the
    threshold selects a playbook but extracts no entities (the executor then
    prompts for any required inputs).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .models import Playbook

_SLOT_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")
_PUNCT_RE = re.compile(r"[^\w\s]")
_WS_RE = re.compile(r"\s+")
# Noise stripped before matching: wake word + mode directives.
_NOISE = ("hey jarvis", "jarvis", "personal mode", "pure mode", "Aditya mode",
          "please", "can you", "could you")

EMBED_THRESHOLD = 0.80


@dataclass
class MatchResult:
    playbook: Playbook
    entities: dict = field(default_factory=dict)
    confidence: float = 0.0
    method: str = "regex"


def normalize(text: str) -> str:
    t = text.lower()
    for n in _NOISE:
        t = t.replace(n, " ")
    t = _PUNCT_RE.sub(" ", t)
    return _WS_RE.sub(" ", t).strip()


def _trigger_to_regex(phrase: str) -> tuple[re.Pattern, list[str]]:
    slots: list[str] = []
    out = []
    last = 0
    for m in _SLOT_RE.finditer(phrase):
        out.append(re.escape(normalize(phrase[last:m.start()])))
        slot = m.group(1)
        slots.append(slot)
        out.append(rf"(?P<{slot}>.+?)")
        last = m.end()
    out.append(re.escape(normalize(phrase[last:])))
    # Collapse the escaped-space artifacts so flexible whitespace still matches.
    pattern = r"\s*".join(p for p in out if p != "")
    return re.compile(pattern, re.IGNORECASE), slots


class PlaybookMatcher:
    def __init__(self, playbooks: dict[str, Playbook], embedder=None):
        self.playbooks = playbooks
        self.embedder = embedder
        self._compiled: list[tuple[Playbook, re.Pattern, list[str]]] = []
        for pb in playbooks.values():
            for phrase in pb.trigger_phrases:
                rx, slots = _trigger_to_regex(phrase)
                self._compiled.append((pb, rx, slots))
        # Cache trigger-phrase embeddings: computed once on first fallback, never
        # per query. Embedding ~10 phrases on every chat turn was the dominant
        # latency (model swaps on a small GPU); now only the query is embedded.
        self._phrase_vecs = None
        self._phrase_owners: list[Playbook] = []

    def match(self, query: str) -> MatchResult | None:
        norm = normalize(query)

        # Stage 1: regex / slot extraction
        for pb, rx, slots in self._compiled:
            m = rx.search(norm)
            if m:
                entities = {s: (m.groupdict().get(s) or "").strip() for s in slots}
                # Reject empties produced by a slot matching nothing meaningful.
                if all(v for v in entities.values()):
                    return MatchResult(pb, entities, confidence=0.95, method="regex")

        # Stage 2: embedding similarity (no entity extraction)
        if self.embedder is not None:
            best = self._embedding_match(norm)
            if best is not None:
                return best
        return None

    def _ensure_phrase_vecs(self) -> None:
        import numpy as np

        if self._phrase_vecs is not None:
            return
        phrases = []
        for pb in self.playbooks.values():
            for phrase in pb.trigger_phrases:
                phrases.append(normalize(_SLOT_RE.sub(" ", phrase)))
                self._phrase_owners.append(pb)
        self._phrase_vecs = (np.asarray(self.embedder.embed(phrases),
                                        dtype=np.float32)
                             if phrases else np.zeros((0, 1), dtype=np.float32))

    def _embedding_match(self, norm_query: str) -> MatchResult | None:
        import numpy as np

        self._ensure_phrase_vecs()
        if self._phrase_vecs.shape[0] == 0:
            return None
        q = np.asarray(self.embedder.embed([norm_query])[0], dtype=np.float32)
        sims = self._phrase_vecs @ q
        idx = int(sims.argmax())
        if sims[idx] >= EMBED_THRESHOLD:
            return MatchResult(self._phrase_owners[idx], entities={},
                               confidence=float(sims[idx]), method="embedding")
        return None
