"""Append-only audit log for every tool call (Layer 8 safety layer)."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


class AuditLog:
    def __init__(self, path: Path, session_id: str = "unknown"):
        self.path = path
        self.session_id = session_id

    def record(self, tool_name: str, arguments: dict, result_summary: str,
               success: bool, duration_ms: int) -> None:
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "session_id": self.session_id,
            "tool": tool_name,
            "arguments": arguments,
            "result_summary": result_summary[:500],
            "success": success,
            "duration_ms": duration_ms,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
