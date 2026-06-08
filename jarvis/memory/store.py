"""SQLite + vector memory store (Layer 9, Part 5).

Phase 2 wires in semantic memory:
  - remember()  runs the dedup write cycle (Part 5.1): embed -> nearest
    neighbours -> increment ref on near-duplicates, flag possible
    contradictions, otherwise insert + index the vector.
  - recall()    runs the read cycle (Part 5.2): embed query -> top-20 vector
    search -> rerank with metadata signals -> threshold + top-K -> bump refs.
  - supersede() / conflict helpers implement versioned conflict resolution
    (Part 5.3); never auto-overwrites.

Embeddings come from a pluggable provider (Ollama nomic-embed when available,
hashing fallback otherwise). The vector store is local SQLite cosine search
standing in for Chroma.
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .embeddings import get_embedding_provider
from .vector_store import LocalVectorStore

SCHEMA_PATH = Path(__file__).with_name("schema.sql")

# Cosine-similarity thresholds (spec uses distance; sim = 1 - distance).
# Backend-aware defaults: the hashing fallback's cosine scale is much tighter
# than nomic-embed's, so each family gets thresholds measured to cleanly
# separate real hits from noise. All are config-overridable (memory.*).
#   (dup_similarity, conflict_similarity, recall_threshold, recall_sim_floor)
# recall_sim_floor gates candidates on RAW similarity before reranking, so the
# frequency/recency boosts can reorder relevant facts but never promote an
# irrelevant one.
THRESHOLD_DEFAULTS = {
    # measured for nomic-embed-text: relevant hits sim ~0.51-0.65, irrelevant
    # ~0.28-0.32, so a 0.40 floor separates them; recall cut 0.28 on the
    # reranked score (sim*0.6) lets a 0.51 hit through.
    "ollama": (0.85, 0.70, 0.28, 0.40),
    # measured for the hashing embedder (top hit ~0.32-0.50, noise <=0.11)
    "hashing": (0.78, 0.45, 0.12, 0.10),
}

# Read-cycle rerank weights (Part 5.2).
W_RELEVANCE = 0.6
W_FREQUENCY = 0.2
W_RECENCY = 0.1
W_CATEGORY = 0.1

# Category boosts keyed by intent (Part 5.2 category_boost).
_INTENT_CATEGORY_FIT = {
    "memory_write": {"preference": 1.0, "framework": 1.0},
    "playbook_trigger": {"framework": 1.0, "project": 0.8},
    "simple_qa": {"fact": 1.0, "framework": 0.6},
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_ts(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


class MemoryStore:
    def __init__(self, db_path: Path, embedder=None, config=None):
        self.db_path = db_path
        # check_same_thread=False: the interactive surfaces (orb, app) run turns
        # on WORKER threads, so persistence/recall happen off the main thread.
        # With the default (True) every such write raised ProgrammingError and was
        # silently swallowed — so orb/app conversations never saved. We don't reuse
        # cursors across calls, so sharing the connection is safe. WAL mode lets a
        # second process (orb while the app is open) read fresh data and reduces
        # "database is locked" when both write; timeout waits out brief locks.
        self.conn = sqlite3.connect(db_path, check_same_thread=False, timeout=5.0)
        self.conn.row_factory = sqlite3.Row
        try:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.DatabaseError:
            pass
        self._init_schema()
        self.embedder = embedder or get_embedding_provider(config)
        self.vectors = LocalVectorStore(self.conn)

        # Backend-aware default thresholds, overridable via config (memory.*).
        family = "ollama" if self.embedder.name.startswith("ollama") else "hashing"
        dup_d, conflict_d, recall_d, floor_d = THRESHOLD_DEFAULTS[family]
        get = (config.get if config is not None else lambda *a, **k: None)

        def _coalesce(value, default):
            return default if value is None else value

        self.dup_sim = _coalesce(get("memory", "dup_similarity"), dup_d)
        self.conflict_sim = _coalesce(get("memory", "conflict_similarity"), conflict_d)
        self.select_threshold = _coalesce(get("memory", "recall_threshold"), recall_d)
        self.sim_floor = _coalesce(get("memory", "recall_sim_floor"), floor_d)

    # --- schema / migrations ---
    def _init_schema(self) -> None:
        self.conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        self._migrate()
        self.conn.commit()

    def _migrate(self) -> None:
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(facts)").fetchall()}
        if "archived" not in cols:
            self.conn.execute("ALTER TABLE facts ADD COLUMN archived INTEGER DEFAULT 0")

    # --- embedding helper ---
    def _embed(self, text: str) -> list[float]:
        return self.embedder.embed([text])[0]

    def _index_vector(self, fact_id: int, text: str) -> None:
        vec = self._embed(text)
        self.vectors.add(fact_id, vec, self.embedder.name)
        self.conn.execute(
            "UPDATE facts SET embedding_id = ? WHERE id = ?",
            (f"fact_{fact_id}", fact_id),
        )
        self.conn.commit()

    # --- at-rest encryption of sensitive text (fact content, transcripts) ---
    # Same key as the encrypted conversation archive. Stored values carry a
    # marker so reads can tell encrypted from legacy-plaintext rows (backward
    # compatible). Embeddings are built from plaintext at write time, so vector
    # search is unaffected.
    _ENC_PREFIX = "enc1:"

    def _crypt(self):
        f = getattr(self, "_fernet", None)
        if f is None:
            try:
                from ..core.seclog import _make_fernet
                f = _make_fernet(self.db_path.parent)
            except Exception:
                f = False   # crypto unavailable -> degrade to plaintext
            self._fernet = f
        return f or None

    def _enc(self, text):
        if not text:
            return text
        f = self._crypt()
        if f is None:
            return text
        try:
            return self._ENC_PREFIX + f.encrypt(str(text).encode("utf-8")).decode("ascii")
        except Exception:
            return text

    def _dec(self, text):
        if not isinstance(text, str) or not text.startswith(self._ENC_PREFIX):
            return text
        f = self._crypt()
        if f is None:
            return text
        try:
            return f.decrypt(text[len(self._ENC_PREFIX):].encode("ascii")).decode("utf-8")
        except Exception:
            return text

    def migrate_encrypt(self) -> dict:
        """Encrypt any existing PLAINTEXT rows in place (facts content, conversation
        transcripts/summaries, conflict text), then VACUUM to scrub freed pages.
        Idempotent — already-encrypted rows are skipped."""
        if self._crypt() is None:
            return {"error": "encryption unavailable (cryptography not installed)"}
        pre = self._ENC_PREFIX
        n_f = n_c = n_x = 0
        for r in self.conn.execute("SELECT id, content FROM facts").fetchall():
            c = r["content"]
            if isinstance(c, str) and c and not c.startswith(pre):
                self.conn.execute("UPDATE facts SET content=? WHERE id=?",
                                  (self._enc(c), r["id"]))
                n_f += 1
        for r in self.conn.execute(
                "SELECT id, raw_transcript, summary FROM conversations").fetchall():
            sets, vals = [], []
            if isinstance(r["raw_transcript"], str) and r["raw_transcript"] \
                    and not r["raw_transcript"].startswith(pre):
                sets.append("raw_transcript=?"); vals.append(self._enc(r["raw_transcript"]))
            if isinstance(r["summary"], str) and r["summary"] \
                    and not r["summary"].startswith(pre):
                sets.append("summary=?"); vals.append(self._enc(r["summary"]))
            if sets:
                self.conn.execute(
                    f"UPDATE conversations SET {', '.join(sets)} WHERE id=?",
                    (*vals, r["id"]))
                n_c += 1
        for r in self.conn.execute(
                "SELECT id, new_content FROM memory_conflicts").fetchall():
            c = r["new_content"]
            if isinstance(c, str) and c and not c.startswith(pre):
                self.conn.execute("UPDATE memory_conflicts SET new_content=? WHERE id=?",
                                  (self._enc(c), r["id"]))
                n_x += 1
        self.conn.commit()
        self.conn.execute("VACUUM")   # scrub leftover plaintext from freed pages
        return {"facts": n_f, "conversations": n_c, "conflicts": n_x}

    # --- write cycle (Part 5.1) ---
    def remember(self, content: str, category: str = "fact",
                 source: str = "user_taught", confidence: float = 1.0) -> dict:
        """Insert a fact through the dedup pipeline.

        Returns {"status": "inserted"|"duplicate"|"conflict", "fact_id": int,
                 "conflict_id"?: int, "similarity"?: float}.
        """
        query_vec = self._embed(content)
        neighbours = self.vectors.query(query_vec, self.embedder.name, top_k=5)

        for fact_id, sim in neighbours:
            row = self.conn.execute(
                "SELECT id, content FROM facts WHERE id = ? AND archived = 0 "
                "AND superseded_by IS NULL", (fact_id,)
            ).fetchone()
            if row is None:
                continue
            if sim >= self.dup_sim:
                self._bump_references([fact_id])
                return {"status": "duplicate", "fact_id": fact_id, "similarity": sim}
            if sim >= self.conflict_sim:
                conflict_id = self._flag_conflict(content, category, fact_id, sim)
                # Still insert the new fact, but surface the conflict for review.
                new_id = self._insert_fact(content, category, source, confidence)
                return {"status": "conflict", "fact_id": new_id,
                        "conflict_id": conflict_id, "existing_fact_id": fact_id,
                        "similarity": sim}
            break  # neighbours are sorted; first one below conflict => all are

        new_id = self._insert_fact(content, category, source, confidence)
        return {"status": "inserted", "fact_id": new_id}

    def _insert_fact(self, content: str, category: str, source: str,
                     confidence: float) -> int:
        cur = self.conn.execute(
            "INSERT INTO facts (content, category, source, confidence, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (self._enc(content), category, source, confidence, _now()),
        )
        self.conn.commit()
        fact_id = cur.lastrowid
        self._index_vector(fact_id, content)   # embed the PLAINTEXT (search intact)
        return fact_id

    def _flag_conflict(self, content: str, category: str,
                       existing_fact_id: int, similarity: float) -> int:
        cur = self.conn.execute(
            "INSERT INTO memory_conflicts (new_content, new_category, "
            "existing_fact_id, similarity, created_at) VALUES (?, ?, ?, ?, ?)",
            (self._enc(content), category, existing_fact_id, similarity, _now()),
        )
        self.conn.commit()
        return cur.lastrowid

    # --- read cycle (Part 5.2) ---
    def recall(self, query: str, top_k: int = 8, intent: str | None = None) -> list[dict]:
        query_vec = self._embed(query)
        candidates = self.vectors.query(query_vec, self.embedder.name, top_k=20)
        if not candidates:
            return []

        now = datetime.now(timezone.utc)
        scored: list[tuple[float, dict]] = []
        for fact_id, sim in candidates:
            if sim < self.sim_floor:
                continue  # not relevant enough; boosts must not rescue it
            row = self.conn.execute(
                "SELECT * FROM facts WHERE id = ? AND archived = 0 "
                "AND superseded_by IS NULL", (fact_id,)
            ).fetchone()
            if row is None:
                continue
            d = dict(row)
            d["content"] = self._dec(d.get("content"))
            freq = min((d["reference_count"] or 0) / 10.0, 1.0)
            rec = self._recency_score(d["last_referenced"], now)
            cat = self._category_boost(d["category"], intent)
            score = (sim * W_RELEVANCE + freq * W_FREQUENCY
                     + rec * W_RECENCY + cat * W_CATEGORY)
            d["_score"] = score
            d["_similarity"] = sim
            scored.append((score, d))

        scored.sort(key=lambda x: x[0], reverse=True)
        selected = [d for s, d in scored if s > self.select_threshold][:top_k]
        self._bump_references([d["id"] for d in selected])
        return selected

    @staticmethod
    def _recency_score(last_referenced, now: datetime) -> float:
        ts = _parse_ts(last_referenced)
        if ts is None:
            return 0.0
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        age_days = (now - ts).total_seconds() / 86400.0
        # 1.0 today, decaying to ~0 over 30 days.
        return max(0.0, 1.0 - age_days / 30.0)

    @staticmethod
    def _category_boost(category: str, intent: str | None) -> float:
        if not intent:
            return 0.0
        return _INTENT_CATEGORY_FIT.get(intent, {}).get(category, 0.0)

    # --- conflict resolution (Part 5.3) ---
    def pending_conflicts(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT c.*, f.content AS existing_content FROM memory_conflicts c "
            "LEFT JOIN facts f ON f.id = c.existing_fact_id "
            "WHERE c.status = 'pending' ORDER BY c.id DESC"
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["new_content"] = self._dec(d.get("new_content"))
            d["existing_content"] = self._dec(d.get("existing_content"))
            out.append(d)
        return out

    def supersede(self, old_fact_id: int, new_fact_id: int) -> None:
        """Mark old fact as superseded by new; drop old from the vector index."""
        self.conn.execute(
            "UPDATE facts SET superseded_by = ? WHERE id = ?",
            (new_fact_id, old_fact_id),
        )
        self.vectors.delete(old_fact_id)
        self.conn.commit()

    def resolve_conflict(self, conflict_id: int, status: str = "resolved") -> None:
        self.conn.execute(
            "UPDATE memory_conflicts SET status = ? WHERE id = ?",
            (status, conflict_id),
        )
        self.conn.commit()

    # --- generic ops ---
    def forget(self, fact_id: int) -> bool:
        row = self.conn.execute(
            "SELECT id FROM facts WHERE id = ?", (fact_id,)
        ).fetchone()
        if row is None:
            return False
        self.conn.execute("UPDATE facts SET archived = 1 WHERE id = ?", (fact_id,))
        self.vectors.delete(fact_id)
        self.conn.commit()
        return True

    def all_facts(self, include_archived: bool = False) -> list[dict]:
        q = "SELECT * FROM facts WHERE superseded_by IS NULL"
        if not include_archived:
            q += " AND archived = 0"
        q += " ORDER BY id DESC"
        out = []
        for r in self.conn.execute(q).fetchall():
            d = dict(r)
            d["content"] = self._dec(d.get("content"))
            out.append(d)
        return out

    def get_fact(self, fact_id: int) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM facts WHERE id = ?", (fact_id,)
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["content"] = self._dec(d.get("content"))
        return d

    def _bump_references(self, ids: list[int]) -> None:
        if not ids:
            return
        self.conn.executemany(
            "UPDATE facts SET reference_count = reference_count + 1, "
            "last_referenced = ? WHERE id = ?",
            [(_now(), i) for i in ids],
        )
        self.conn.commit()

    # --- projects ---
    def upsert_project(self, name: str, status: str = "active",
                       description: str = "") -> None:
        self.conn.execute(
            "INSERT INTO projects (name, status, description, last_active_at) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET status=excluded.status, "
            "description=excluded.description, last_active_at=excluded.last_active_at",
            (name, status, description, _now()),
        )
        self.conn.commit()

    def active_projects(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM projects WHERE status = 'active' ORDER BY last_active_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    # --- conversations ---
    def log_conversation(self, session_id: str, mode: str, transcript: list[dict],
                         summary: str = "") -> None:
        # Upsert by session_id so this can be called after EVERY turn (crash-safe
        # persistence), not just at shutdown. An empty `summary` never wipes an
        # existing one — the summary is written once at session end.
        self.conn.execute(
            "INSERT INTO conversations (session_id, mode, ended_at, summary, "
            "turn_count, raw_transcript) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(session_id) DO UPDATE SET ended_at=excluded.ended_at, "
            "summary=CASE WHEN excluded.summary != '' THEN excluded.summary "
            "ELSE conversations.summary END, turn_count=excluded.turn_count, "
            "raw_transcript=excluded.raw_transcript",
            (session_id, mode, _now(),
             self._enc(summary) if summary else "", len(transcript),
             self._enc(json.dumps(transcript))),
        )
        self.conn.commit()

    def log_playbook_run(self, playbook_name: str, session_id: str, success: bool,
                         inputs: dict, duration_seconds: float,
                         error: str | None = None) -> None:
        self.conn.execute(
            "INSERT INTO playbook_runs (playbook_name, session_id, started_at, "
            "ended_at, success, inputs, error, duration_seconds) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (playbook_name, session_id, _now(), _now(), success,
             json.dumps(inputs), error, duration_seconds),
        )
        self.conn.commit()

    def last_transcript(self) -> tuple[str, list[dict]] | None:
        row = self.conn.execute(
            "SELECT session_id, raw_transcript FROM conversations "
            "ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if not row or not row["raw_transcript"]:
            return None
        try:
            return row["session_id"], json.loads(self._dec(row["raw_transcript"]))
        except json.JSONDecodeError:
            return None

    @staticmethod
    def _first_user_text(transcript: list[dict]) -> str:
        """A short preview drawn from the first user message (fallback when a
        conversation has no generated summary yet)."""
        for m in transcript or []:
            if m.get("role") != "user":
                continue
            c = m.get("content")
            if isinstance(c, str) and c.strip():
                return c.strip()
            if isinstance(c, list):
                for b in c:
                    if isinstance(b, dict) and b.get("type") == "text" and b.get("text"):
                        return b["text"].strip()
        return ""

    def list_conversations(self, limit: int = 50) -> list[dict]:
        """Most-recent-first index of past conversations for the History view.
        Each item: session_id, mode, ended_at, turn_count, summary, preview."""
        rows = self.conn.execute(
            "SELECT session_id, mode, ended_at, turn_count, summary, raw_transcript "
            "FROM conversations WHERE turn_count > 0 "
            "ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        items = []
        for r in rows:
            try:
                transcript = json.loads(self._dec(r["raw_transcript"]) or "[]")
            except json.JSONDecodeError:
                transcript = []
            summary = self._dec(r["summary"] or "").strip()
            preview = summary or self._first_user_text(transcript)
            items.append({
                "session_id": r["session_id"],
                "mode": r["mode"],
                "ended_at": r["ended_at"],
                "turn_count": r["turn_count"],
                "summary": summary,
                "preview": preview[:140],
            })
        return items

    def get_conversation(self, session_id: str) -> dict | None:
        """Full record for one session: metadata + the readable transcript."""
        row = self.conn.execute(
            "SELECT session_id, mode, started_at, ended_at, turn_count, summary, "
            "raw_transcript FROM conversations WHERE session_id = ?", (session_id,)
        ).fetchone()
        if not row:
            return None
        try:
            raw = json.loads(self._dec(row["raw_transcript"]) or "[]")
        except json.JSONDecodeError:
            raw = []
        exchanges = []
        for m in raw:
            role = m.get("role")
            if role not in ("user", "assistant"):
                continue
            c = m.get("content")
            if isinstance(c, str):
                text = c
            elif isinstance(c, list):
                text = " ".join(b.get("text", "") for b in c
                                if isinstance(b, dict) and b.get("type") == "text")
            else:
                text = ""
            if text and text.strip():
                exchanges.append({"role": role, "text": text.strip()})
        return {
            "session_id": row["session_id"],
            "mode": row["mode"],
            "started_at": row["started_at"],
            "ended_at": row["ended_at"],
            "turn_count": row["turn_count"],
            "summary": self._dec(row["summary"] or "").strip(),
            "messages": exchanges,
        }

    def close(self) -> None:
        self.conn.close()
