"""Local vector store (the Chroma role from Part 3.4, kept dependency-light).

Stores one vector per fact as a float32 blob in the same SQLite DB and does
brute-force cosine similarity in numpy. At personal scale (hundreds–thousands of
facts) this is instant and avoids the chromadb dependency. The interface
(add/query/delete/ids) mirrors what a Chroma adapter would expose, so Chroma can
be swapped in later without touching the store.

Each row records the embedding model signature; ``query`` only compares vectors
from the active provider, which lets us migrate models cleanly (Part 5.4).
"""
from __future__ import annotations

import sqlite3

import numpy as np


class LocalVectorStore:
    COLLECTION = "Aditya_memory"

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._init()

    def _init(self) -> None:
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS fact_vectors (
                fact_id INTEGER PRIMARY KEY,
                model   TEXT NOT NULL,
                dim     INTEGER NOT NULL,
                vector  BLOB NOT NULL
            )
            """
        )
        self.conn.commit()

    def add(self, fact_id: int, vector: list[float], model: str) -> None:
        arr = np.asarray(vector, dtype=np.float32)
        self.conn.execute(
            "INSERT OR REPLACE INTO fact_vectors (fact_id, model, dim, vector) "
            "VALUES (?, ?, ?, ?)",
            (fact_id, model, len(arr), arr.tobytes()),
        )
        self.conn.commit()

    def delete(self, fact_id: int) -> None:
        self.conn.execute("DELETE FROM fact_vectors WHERE fact_id = ?", (fact_id,))
        self.conn.commit()

    def ids_for_model(self, model: str) -> set[int]:
        rows = self.conn.execute(
            "SELECT fact_id FROM fact_vectors WHERE model = ?", (model,)
        ).fetchall()
        return {r[0] for r in rows}

    def _matrix(self, model: str) -> tuple[list[int], np.ndarray]:
        rows = self.conn.execute(
            "SELECT fact_id, vector FROM fact_vectors WHERE model = ?", (model,)
        ).fetchall()
        if not rows:
            return [], np.zeros((0, 0), dtype=np.float32)
        ids = [r[0] for r in rows]
        mat = np.vstack([np.frombuffer(r[1], dtype=np.float32) for r in rows])
        return ids, mat

    def query(self, vector: list[float], model: str, top_k: int = 20,
              exclude: set[int] | None = None) -> list[tuple[int, float]]:
        """Return [(fact_id, cosine_similarity)] sorted high→low.

        Vectors are stored L2-normalized, so cosine == dot product.
        """
        ids, mat = self._matrix(model)
        if not ids:
            return []
        q = np.asarray(vector, dtype=np.float32)
        sims = mat @ q
        order = np.argsort(-sims)
        out: list[tuple[int, float]] = []
        exclude = exclude or set()
        for i in order:
            fid = ids[i]
            if fid in exclude:
                continue
            out.append((fid, float(sims[i])))
            if len(out) >= top_k:
                break
        return out
