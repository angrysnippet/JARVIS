"""Session state persisted to ``data/state.json`` (Layer 4 of the spec)."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class State:
    def __init__(self, path: Path):
        self.path = path
        self.data: dict = {}
        self.load()

    def load(self) -> None:
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                self.data = {}
        if not self.data.get("session_id"):
            self.data["session_id"] = "ses_" + uuid.uuid4().hex[:10]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")

    def new_session(self) -> str:
        """Mint a fresh session id (a new conversation). Called at the start of
        each interactive session so every session is logged as its OWN history
        row instead of upserting over the previous one. Rotating at the START
        (not the end) is crash-safe: a session that dies without a clean shutdown
        keeps its already-persisted row, because the next launch takes a new id."""
        self.data["session_id"] = "ses_" + uuid.uuid4().hex[:10]
        self.data["session_started_at"] = _now_iso()
        self.save()
        return self.data["session_id"]

    # --- accessors ---
    @property
    def session_id(self) -> str:
        return self.data["session_id"]

    @property
    def current_mode(self) -> str | None:
        return self.data.get("current_mode")

    def set_mode(self, mode: str) -> None:
        self.data["current_mode"] = mode
        self.data["mode_set_at"] = _now_iso()
        self.save()

    def touch_query(self) -> None:
        self.data["last_query_at"] = _now_iso()
        self.save()

    def get(self, key: str, default=None):
        return self.data.get(key, default)

    def set(self, key: str, value) -> None:
        self.data[key] = value
        self.save()
