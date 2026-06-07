"""Verify Phase 6 proactivity: time parsing, the Reminders store, and the
ProactiveScheduler firing reminders + the once-a-day briefing within a window.
No clock waiting — `now` is injected. No brain needed (briefing_fn is mocked)."""
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from jarvis.core.reminders import Reminders, parse_when, parse_reminder
from jarvis.core.scheduler import ProactiveScheduler

NOW = datetime(2026, 6, 8, 9, 0, 0)   # a Monday 09:00

# --- 1. parse_when ---
assert parse_when("in 5 minutes", NOW) == NOW + timedelta(minutes=5)
assert parse_when("in 2 hours", NOW) == NOW + timedelta(hours=2)
assert parse_when("at 3pm", NOW) == NOW.replace(hour=15, minute=0)
assert parse_when("at 15:30", NOW) == NOW.replace(hour=15, minute=30)
assert parse_when("tomorrow at 9am", NOW) == (NOW + timedelta(days=1)).replace(hour=9, minute=0)
# a time already past today rolls to tomorrow
assert parse_when("at 8am", NOW) == (NOW + timedelta(days=1)).replace(hour=8, minute=0)
print("1. parse_when OK")

# --- 2. parse_reminder splits task + time ---
task, due = parse_reminder("remind me to call the recruiter at 3pm", NOW)
assert "call the recruiter" in task and due.hour == 15, (task, due)
task2, due2 = parse_reminder("remind me to revise WACC in 90 minutes", NOW)
assert "revise WACC" in task2 and due2 == NOW + timedelta(minutes=90), (task2, due2)
assert parse_reminder("what is WACC", NOW) is None
print("2. parse_reminder OK:", repr(task))

# --- 3. Reminders store: add / due / mark_fired ---
with tempfile.TemporaryDirectory() as d:
    store = Reminders(Path(d) / "rem.jsonl")
    store.add("call Sam", NOW + timedelta(minutes=10))
    store.add("standup", NOW - timedelta(minutes=1))   # already due
    due_now = store.due(NOW)
    assert len(due_now) == 1 and due_now[0]["text"] == "standup", due_now
    assert len(store.pending()) == 2
    store.mark_fired(due_now[0]["id"])
    assert len(store.due(NOW)) == 0 and len(store.pending()) == 1
    print("3. Reminders store OK")

# --- 4. scheduler fires reminders + a windowed daily briefing ---
class FakeState:
    def __init__(self): self.d = {}
    def get(self, k, default=None): return self.d.get(k, default)
    def set(self, k, v): self.d[k] = v

with tempfile.TemporaryDirectory() as d:
    store = Reminders(Path(d) / "rem.jsonl")
    store.add("take a break", NOW - timedelta(seconds=1))   # due
    fired = []
    sched = ProactiveScheduler(
        store, lambda kind, text: fired.append((kind, text)),
        briefing_fn=lambda: "Good morning. Top 3?",
        briefing_time="08:00", window_hours=5, state=FakeState())
    sched.tick(NOW)   # 09:00 is within 08:00..13:00 window, briefing not yet done
    kinds = [k for k, _ in fired]
    assert "reminder" in kinds and "briefing" in kinds, fired
    # second tick same day: no duplicate briefing, reminder already fired
    fired.clear()
    sched.tick(NOW + timedelta(minutes=1))
    assert fired == [], fired
    print("4. scheduler OK (fired:", kinds, ")")

# --- 5. router classifies a reminder ---
from jarvis.cli import load_config
from jarvis.app import Jarvis
from jarvis.kernel.router import Intent
from jarvis.core.mode_router import Mode
j = Jarvis(load_config(None))
plan = j.router().classify("remind me to email HR tomorrow at 10am", Mode.PERSONAL)
assert plan.intent == Intent.REMINDER, plan.intent
print("5. router REMINDER intent OK")

print("\nPROACTIVITY VERIFIED")
