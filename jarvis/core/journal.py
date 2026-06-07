"""The Minimum Jarvis Loop — the daily container for the 30-day experiment.

Aditya's own design:
  Every morning : top 3 priorities? how many focused hours?
  End of day    : what capability/asset/progress was created?
  End of week   : where did fragmentation occur? what to drop?

Division of labor on purpose: capture is cheap and dumb (just record his answers,
no LLM), the weekly review is where Jarvis adds intelligence (analyze fragmentation
across the week). Pairs with the Decision Auditor (per-choice) and the decisions log.

Storage: append-only JSONL at data/journal.jsonl — trivially queryable for the
weekly review and his 30-day test, no database, no graph.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path


def _strip_think(t: str) -> str:
    return re.sub(r"<think>.*?</think>", "", t or "", flags=re.DOTALL).strip()


class Journal:
    def __init__(self, path: Path):
        self.path = Path(path)

    # --- storage ---------------------------------------------------------
    def _append(self, record: dict) -> None:
        record = {"ts": datetime.now().isoformat(timespec="minutes"),
                  "date": date.today().isoformat(), **record}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def entries(self, since_days: int | None = None) -> list[dict]:
        if not self.path.exists():
            return []
        out = []
        cutoff = (date.today() - timedelta(days=since_days - 1)).isoformat() \
            if since_days else None
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if cutoff is None or rec.get("date", "") >= cutoff:
                out.append(rec)
        return out

    def today(self) -> list[dict]:
        t = date.today().isoformat()
        return [e for e in self.entries() if e.get("date") == t]

    # --- capture (cheap, no LLM) -----------------------------------------
    def start_day(self, priorities: list[str], focused_hours: float) -> dict:
        rec = {"kind": "day", "priorities": priorities,
               "focused_hours": float(focused_hours)}
        self._append(rec)
        return rec

    def end_day(self, created: list[str]) -> dict:
        rec = {"kind": "eod", "created": created}
        self._append(rec)
        return rec

    def capacity_note(self, priorities: list[str], hours: float) -> str:
        """Deterministic sanity check on the morning plan — no LLM."""
        n = len([p for p in priorities if p.strip()])
        if n == 0:
            return "No priorities set. Even one concrete target beats a vague day."
        per = hours / n if n else 0
        note = f"{n} priorit{'y' if n == 1 else 'ies'}, {hours:.0f} focused hours = ~{per:.1f}h each."
        if n > 3:
            note += " More than 3 — that's fragmentation forming. Cut to 3."
        elif per < 0.75 and n > 1:
            note += " Thin per-item; consider dropping one to go deeper."
        else:
            note += " Protect them."
        return note

    # --- weekly review (the intelligent part) ----------------------------
    def review(self, complete_fn, days: int = 7, decisions: str = "") -> str:
        rows = self.entries(since_days=days)
        if not rows:
            return "No journal entries yet this week — start with `jarvis day`."
        log_lines = []
        for e in rows:
            if e.get("kind") == "day":
                log_lines.append(
                    f"{e['date']} PLAN ({e.get('focused_hours','?')}h): "
                    + "; ".join(e.get("priorities", [])))
            elif e.get("kind") == "eod":
                log_lines.append(f"{e['date']} CREATED: "
                                 + "; ".join(e.get("created", [])))
        log = "\n".join(log_lines)
        system = (
            "You are Aditya's mentor. His #1 weakness is FRAGMENTATION (effort spread "
            "across too many goals vs ~3 focused hours/day); he measures progress by "
            "CAPABILITY ACCUMULATION, not activity; his goals are quant, AI systems, "
            "career capital. Review his week below. Answer concretely and briefly: "
            "(1) Across how many distinct goals did his effort spread, and where did "
            "fragmentation occur? (2) Did he accumulate real capability/assets, or just "
            "stay busy? (3) What ONE or TWO things should he DROP next week to focus? "
            "Be direct, reason it out, don't cheerlead."
        )
        user = f"His week:\n{log}"
        if decisions:
            user += f"\n\nDecisions he weighed:\n{decisions[:1500]}"
        try:
            return _strip_think(complete_fn(system, user))
        except Exception as e:
            return f"(could not run weekly review: {e})"
