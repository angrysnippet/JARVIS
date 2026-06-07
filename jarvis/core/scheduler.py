"""ProactiveScheduler — gives Jarvis initiative (Phase 6).

A single background thread that ticks on an interval and fires two kinds of
proactive events through one `on_fire(kind, text)` callback:

  * reminders  — anything in the Reminders store whose time has come.
  * briefing   — the morning briefing, once per day, inside a morning window.

Decoupled from the UI: the kernel supplies `on_fire` (which emits an event +
optionally speaks) and `briefing_fn` (which builds the briefing text). Daily
state ('did we brief today?') persists via the injected state get/set.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta
from typing import Callable


class ProactiveScheduler:
    def __init__(self, reminders, on_fire: Callable[[str, str], None], *,
                 briefing_fn: Callable[[], str] | None = None,
                 briefing_time: str = "08:00", window_hours: int = 5,
                 state=None, tick_seconds: int = 30):
        self.reminders = reminders
        self.on_fire = on_fire
        self.briefing_fn = briefing_fn
        self.briefing_time = briefing_time
        self.window_hours = window_hours
        self.state = state
        self.tick_seconds = tick_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # --- lifecycle ---
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        # small initial delay so app launch isn't competing with the first tick
        if self._stop.wait(2.0):
            return
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                pass
            if self._stop.wait(self.tick_seconds):
                break

    # --- the work (pure-ish; `now` injectable for tests) ---
    def tick(self, now: datetime | None = None) -> None:
        now = now or datetime.now()
        for r in self.reminders.due(now):
            self.on_fire("reminder", r["text"])
            self.reminders.mark_fired(r["id"])
        self._maybe_briefing(now)

    def _maybe_briefing(self, now: datetime) -> None:
        if not self.briefing_fn:
            return
        today = now.date().isoformat()
        if self._get_last() == today:
            return
        try:
            hh, mm = (int(x) for x in self.briefing_time.split(":"))
        except ValueError:
            hh, mm = 8, 0
        start = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if start <= now <= start + timedelta(hours=self.window_hours):
            text = self.briefing_fn()
            if text:
                self.on_fire("briefing", text)
            self._set_last(today)

    # --- daily-state helpers ---
    def _get_last(self):
        try:
            return self.state.get("last_briefing_date") if self.state else None
        except Exception:
            return None

    def _set_last(self, value: str) -> None:
        try:
            if self.state:
                self.state.set("last_briefing_date", value)
        except Exception:
            pass
