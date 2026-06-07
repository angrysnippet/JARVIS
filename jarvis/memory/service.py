"""MemoryService — one front door over the four memory stores.

UNIFIED_PLATFORM_PLAN.md Part 2 ③. The system has four places it "knows" things
about Aditya, which used to drift and be reconciled by hand:

  facts        -> MemoryStore (data/memory.db)         semantic, recall/remember
  observations -> SelfModel  (data/self_observations.md) learned, always-injected
  core profile -> data/profile.md                       curated, READ-ONLY here
  logs         -> journal.jsonl / decisions.md          history (context only)

Callers go through this service instead of reaching into individual stores, and
`reconcile()` runs the consolidation + cross-store conflict checks automatically,
retiring the manual `consolidate` / `conflicts` dance.

Guardrails: the curated `profile.md` is NEVER written here (only read). Reconcile
is best-effort and conservative — it consolidates within each store and *reports*
cross-store overlaps/contradictions rather than silently deleting anything.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable

from ..core.self_model import SelfModel
from .consolidator import Consolidator
from .store import MemoryStore

_OVERLAP_DUP = 0.6   # Jaccard token overlap at which two items are "the same"


def _tokens(s: str) -> set[str]:
    return set(re.sub(r"[^a-z0-9 ]", "", (s or "").lower()).split())


class MemoryService:
    def __init__(self, config, store: MemoryStore,
                 complete_factory: Callable[[], Callable[[str, str], str]]):
        self.config = config
        self.store = store                       # facts
        self._complete_factory = complete_factory  # () -> (system,user)->str
        self._self_model: SelfModel | None = None

    # --- layers -----------------------------------------------------------
    def self_model(self) -> SelfModel:
        if self._self_model is None:
            self._self_model = SelfModel(
                self.config.self_observations_path, self._complete_factory())
        return self._self_model

    def observations(self) -> list[str]:
        return self.self_model().observations()

    def core_profile(self) -> str:
        """The curated core model. Read-only — never written from here."""
        p = self.config.profile_path
        return p.read_text(encoding="utf-8") if p.exists() else ""

    # --- read -------------------------------------------------------------
    def recall(self, query: str, top_k: int = 8) -> list[dict]:
        return self.store.recall(query, top_k=top_k)

    # --- write ------------------------------------------------------------
    def learn_fact(self, content: str, category: str = "fact",
                   source: str = "user_taught") -> dict:
        return self.store.remember(content, category=category, source=source)

    def learn_from_conversation(self, exchanges: list[tuple[str, str]]) -> list[str]:
        """Deepen the learned self-model from conversation. Returns new observations."""
        return self.self_model().reflect(exchanges)

    # --- introspection ----------------------------------------------------
    def conflicts(self) -> list[dict]:
        return self.store.pending_conflicts()

    def status(self) -> dict:
        return {
            "facts": len(self.store.all_facts()),
            "observations": len(self.observations()),
            "pending_conflicts": len(self.conflicts()),
            "active_projects": len(self.store.active_projects()),
            "core_profile": bool(self.core_profile().strip()),
        }

    # --- reconciliation (replaces manual consolidate / conflicts) ---------
    def reconcile(self, *, deep: bool = False) -> dict:
        """Bring the stores into a consistent state. Safe to run anytime.

        Always: consolidate the facts store (archive stale, drop superseded,
        re-embed on model change, vacuum) + detect cross-store overlaps and
        contradictions with the curated profile.
        deep=True also runs the LLM consolidation of the learned observations.
        """
        report: dict = {"facts": {}, "observations_consolidated": False}
        try:
            report["facts"] = Consolidator(self.store).run()
        except Exception as e:
            report["facts"] = {"error": str(e)}

        if deep:
            try:
                self.self_model().consolidate()   # self-gates if < 4 items
                report["observations_consolidated"] = True
            except Exception as e:
                report["observations_error"] = str(e)

        report["cross_store_overlaps"] = self._cross_store_overlaps()
        report["profile_contradictions"] = self._profile_contradictions()
        report["pending_conflicts"] = self.conflicts()
        return report

    def _cross_store_overlaps(self) -> list[dict]:
        """Facts that essentially duplicate a learned observation (or vice versa).
        Reported, not auto-deleted — they serve different roles (recall vs always-on)."""
        obs = self.observations()
        obs_tokens = [(o, _tokens(o)) for o in obs]
        out: list[dict] = []
        for f in self.store.all_facts():
            ft = _tokens(f["content"])
            if not ft:
                continue
            for o, ot in obs_tokens:
                if not ot:
                    continue
                j = len(ft & ot) / len(ft | ot)
                if j >= _OVERLAP_DUP:
                    out.append({"fact_id": f["id"], "fact": f["content"],
                                "observation": o, "overlap": round(j, 2)})
                    break
        return out

    def _profile_contradictions(self) -> list[dict]:
        """Cheap heuristic flag: learned observations that strongly overlap a
        profile line but negate it (one says 'not'/'no longer' vs the other).
        Flagged for review only — the curated profile is never auto-changed."""
        profile_lines = [ln.strip("-* ").strip()
                         for ln in self.core_profile().splitlines()
                         if len(ln.strip()) > 12]
        prof = [(ln, _tokens(ln)) for ln in profile_lines]
        neg = re.compile(r"\b(not|no longer|never|stopped|isn't|doesn't|"
                         r"don't|quit|dropped)\b", re.IGNORECASE)
        out: list[dict] = []
        for o in self.observations():
            ot = _tokens(o)
            if not ot:
                continue
            for ln, lt in prof:
                if not lt:
                    continue
                j = len(ot & lt) / len(ot | lt)
                if j >= 0.4 and bool(neg.search(o)) != bool(neg.search(ln)):
                    out.append({"observation": o, "profile_line": ln,
                                "overlap": round(j, 2)})
                    break
        return out

    def close(self) -> None:
        self.store.close()
