"""Memory consolidation (Part 5.4) — the "nightly job".

  - Archive facts never referenced and older than the decay window.
  - Drop superseded facts from the active vector index.
  - Re-embed facts whose stored vector was produced by a different embedding
    model than the one now active (Part 5.4 "re-embed if model upgraded").
  - VACUUM the database.

Run on demand with ``jarvis consolidate`` or wire to a scheduler later.
"""
from __future__ import annotations

from datetime import datetime, timezone

from .store import MemoryStore, _parse_ts

DECAY_DAYS = 90


class Consolidator:
    def __init__(self, store: MemoryStore):
        self.store = store

    def run(self, decay_days: int = DECAY_DAYS) -> dict:
        return {
            "archived_unused": self._archive_unused(decay_days),
            "superseded_unindexed": self._unindex_superseded(),
            "reembedded": self._reembed_mismatched(),
            "vacuumed": self._vacuum(),
        }

    def _archive_unused(self, decay_days: int) -> int:
        now = datetime.now(timezone.utc)
        rows = self.store.conn.execute(
            "SELECT id, created_at FROM facts "
            "WHERE archived = 0 AND superseded_by IS NULL AND reference_count = 0"
        ).fetchall()
        archived = 0
        for r in rows:
            ts = _parse_ts(r["created_at"])
            if ts is None:
                continue
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            if (now - ts).days >= decay_days:
                self.store.forget(r["id"])  # marks archived + drops vector
                archived += 1
        return archived

    def _unindex_superseded(self) -> int:
        rows = self.store.conn.execute(
            "SELECT id FROM facts WHERE superseded_by IS NOT NULL"
        ).fetchall()
        n = 0
        for r in rows:
            existing = self.store.conn.execute(
                "SELECT 1 FROM fact_vectors WHERE fact_id = ?", (r["id"],)
            ).fetchone()
            if existing:
                self.store.vectors.delete(r["id"])
                n += 1
        return n

    def _reembed_mismatched(self) -> int:
        active = self.store.embedder.name
        rows = self.store.conn.execute(
            "SELECT f.id, f.content FROM facts f "
            "JOIN fact_vectors v ON v.fact_id = f.id "
            "WHERE f.archived = 0 AND f.superseded_by IS NULL AND v.model != ?",
            (active,),
        ).fetchall()
        for r in rows:
            self.store._index_vector(r["id"], self.store._dec(r["content"]))
        return len(rows)

    def _vacuum(self) -> bool:
        self.store.conn.execute("VACUUM")
        return True
