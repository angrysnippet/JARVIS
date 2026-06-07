"""Smoke test for the Decision Auditor. Mock brain, no Ollama needed.

Run: python scripts/smoke_decision.py
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jarvis.core.decision import DecisionAuditor, detect_decision


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        raise SystemExit(1)


def main() -> int:
    # Detector: fires on real commitments, not on normal questions.
    check("detects 'I want to build X'",
          detect_decision("I want to build a campus food delivery app") is not None)
    check("detects 'should I learn X'",
          detect_decision("Should I learn Rust this month?") is not None)
    check("detects 'I am thinking of ...ing X'",
          detect_decision("I am thinking of joining a hackathon and building an app") is not None)
    check("ignores a plain question",
          detect_decision("What is the time complexity of quicksort?") is None)
    check("ignores casual 'I want to know'",
          detect_decision("I want to know how WACC works") is None)

    tmp = Path(tempfile.mkdtemp())
    log = tmp / "decisions.md"

    def fake_complete(system: str, user: str) -> str:
        return ('{"alignment":{"Quant":2,"AI systems":8,"Career capital":4},'
                '"time_cost_hours":12,"opportunity_cost":"Delays probability revision by 3 days",'
                '"fragmentation_risk":"high","fragmentation_note":"competes with C++ focus",'
                '"recommendation":"Worth it only if AI assistant stays a primary goal this month."}')

    auditor = DecisionAuditor(fake_complete, log_path=log)
    res = auditor.audit("Build a new startup app", current_focus="C++ this month")

    check("parses alignment scores", res.alignment.get("AI systems") == 8, str(res.alignment))
    check("parses time cost", res.time_cost_hours == 12)
    check("parses fragmentation risk", res.fragmentation_risk == "high")

    rendered = res.render()
    for must in ("Decision audit:", "Goal alignment:", "Quant: 2/10",
                 "Time cost:", "Opportunity cost:", "Fragmentation risk: high",
                 "Recommendation:", "days at your 3 hrs/day"):
        check(f"render includes '{must}'", must in rendered)

    check("audit logged to file", log.exists() and "Decision audit:" in log.read_text(encoding="utf-8"))

    # Graceful fallback when the model returns non-JSON prose.
    bad = DecisionAuditor(lambda s, u: "I think you should just go for it!")
    fb = bad.audit("do something")
    check("falls back to raw text on unparseable output",
          "go for it" in fb.render() and not fb.alignment)

    print("\nALL DECISION-AUDITOR SMOKE TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
