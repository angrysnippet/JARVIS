"""Smoke test for the Minimum Jarvis Loop (daily journal + weekly review).

Run: python scripts/smoke_journal.py
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jarvis.core.journal import Journal


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        raise SystemExit(1)


def main() -> int:
    tmp = Path(tempfile.mkdtemp())
    j = Journal(tmp / "journal.jsonl")

    rec = j.start_day(["C++ templates", "Jarvis decision auditor", "probability set 3"], 3)
    check("start_day records a plan", rec["kind"] == "day" and len(rec["priorities"]) == 3)
    check("today() returns today's plan", len(j.today()) == 1)

    j.end_day(["Finished C++ templates module", "Shipped decision auditor"])
    check("end_day records created items",
          any(e["kind"] == "eod" for e in j.today()))
    check("entries(since_days) returns both", len(j.entries(since_days=7)) == 2)

    # Capacity note logic (deterministic, no LLM).
    check("capacity note: balanced plan says protect",
          "Protect them" in j.capacity_note(["a", "b", "c"], 3))
    check("capacity note: >3 flags fragmentation",
          "fragmentation" in j.capacity_note(["a", "b", "c", "d"], 4).lower())
    check("capacity note: empty nudges a target",
          "concrete target" in j.capacity_note([], 3))

    # Weekly review uses the brain; mock it and confirm the week's data reaches it.
    captured = {}
    def fake_complete(system: str, user: str) -> str:
        captured["user"] = user
        return "You spread across 3 goals; drop the probability set, finish C++."
    out = j.review(fake_complete, days=7)
    check("review returns guidance", "drop" in out.lower())
    check("review feeds the week's plan to the brain",
          "C++ templates" in captured["user"] and "CREATED" in captured["user"])

    # Empty journal degrades gracefully.
    empty = Journal(tmp / "none.jsonl")
    check("empty journal review is graceful",
          "No journal entries" in empty.review(fake_complete))

    print("\nALL JOURNAL SMOKE TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
