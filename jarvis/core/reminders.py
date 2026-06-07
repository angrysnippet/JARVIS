"""Reminders — time-based proactive nudges (UNIFIED_PLATFORM_PLAN.md Phase 6).

A tiny append-only JSON store plus a forgiving natural-language time parser, so
"remind me to call the recruiter at 3pm" or "remind me to revise WACC in 2 hours"
becomes a scheduled nudge that the ProactiveScheduler fires at the right time.

Kept dependency-free (datetime + regex). The store is the single source of truth
for pending reminders; the scheduler only reads `due()` and calls `mark_fired()`.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

_UNIT_SECONDS = {"minute": 60, "min": 60, "hour": 3600, "hr": 3600, "day": 86400}


def parse_when(text: str, now: datetime | None = None) -> datetime | None:
    """Parse a relative/absolute time phrase into a datetime, or None.

    Handles: 'in 5 minutes', 'in 2 hours', 'in 1 day', 'at 3pm', 'at 15:30',
    'tomorrow at 9am', 'tomorrow' (defaults to 9am)."""
    now = now or datetime.now()
    t = text.lower().strip()

    # in N <unit>
    m = re.search(r"\bin\s+(\d+)\s*(minutes?|mins?|hours?|hrs?|days?)\b", t)
    if m:
        n = int(m.group(1))
        unit = m.group(2).rstrip("s")
        secs = _UNIT_SECONDS.get(unit, _UNIT_SECONDS.get(unit[:3], 60))
        return now + timedelta(seconds=n * secs)

    tomorrow = "tomorrow" in t
    base = (now + timedelta(days=1)) if tomorrow else now

    # at H[:MM] [am/pm]
    m = re.search(r"\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", t)
    if m and ("at " in t or tomorrow or re.search(r"\b\d{1,2}\s*(am|pm)\b", t)):
        hour = int(m.group(1))
        minute = int(m.group(2) or 0)
        ampm = m.group(3)
        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            cand = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
            # if "today at X" already passed, roll to tomorrow
            if not tomorrow and cand <= now:
                cand += timedelta(days=1)
            return cand

    if tomorrow:   # "tomorrow" with no time -> 9am
        return base.replace(hour=9, minute=0, second=0, microsecond=0)
    return None


def parse_reminder(text: str, now: datetime | None = None):
    """From 'remind me [to] <task> <when>' return (task, due_datetime) or None."""
    m = re.match(r"\s*(?:jarvis[,\s]+)?remind me\s+(?:to\s+)?(.*)", text,
                 flags=re.IGNORECASE)
    if not m:
        return None
    body = m.group(1).strip()
    when = parse_when(body, now)
    if when is None:
        return None
    # strip the time phrase from the task for a clean reminder text
    task = re.sub(r"\b(in\s+\d+\s*(minutes?|mins?|hours?|hrs?|days?)|"
                  r"(at\s+)?\d{1,2}(:\d{2})?\s*(am|pm)?|tomorrow)\b", "", body,
                  flags=re.IGNORECASE)
    task = re.sub(r"\s+", " ", task).strip(" ,.").strip()
    return (task or "(reminder)", when)


class Reminders:
    def __init__(self, path: Path):
        self.path = Path(path)

    def _load(self) -> list[dict]:
        if not self.path.exists():
            return []
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return []

    def _save(self, items: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(items, indent=2), encoding="utf-8")

    def add(self, text: str, due: datetime) -> dict:
        items = self._load()
        rid = (max((r["id"] for r in items), default=0) + 1)
        rec = {"id": rid, "text": text, "due": due.isoformat(timespec="seconds"),
               "created": datetime.now().isoformat(timespec="seconds"),
               "fired": False}
        items.append(rec)
        self._save(items)
        return rec

    def due(self, now: datetime | None = None) -> list[dict]:
        now = now or datetime.now()
        out = []
        for r in self._load():
            if r.get("fired"):
                continue
            try:
                if datetime.fromisoformat(r["due"]) <= now:
                    out.append(r)
            except (ValueError, KeyError):
                continue
        return out

    def pending(self) -> list[dict]:
        return [r for r in self._load() if not r.get("fired")]

    def mark_fired(self, rid: int) -> None:
        items = self._load()
        for r in items:
            if r["id"] == rid:
                r["fired"] = True
        self._save(items)

    def clear_fired(self) -> int:
        items = self._load()
        keep = [r for r in items if not r.get("fired")]
        self._save(keep)
        return len(items) - len(keep)
