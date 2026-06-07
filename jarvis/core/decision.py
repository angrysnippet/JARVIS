"""Decision Auditor — the feature that attacks fragmentation at the moment of choice.

When Aditya proposes doing something ("I want to build X", "should I learn Y"),
this produces a structured audit instead of a cheerleading answer:

  - goal alignment, scored 0-10 against his core goals
  - time cost (focused hours -> days at his real ~3 hrs/day)
  - opportunity cost (what it displaces given scarce hours + current focus)
  - fragmentation risk (his #1 weakness)
  - a reasoning-based, conditional recommendation he can argue with

Built lean on purpose: one LLM call, a small dataclass, an append-only decision log
so he can run his own 30-day test ("did this help me make >=3 better decisions?").
No agent graph, no extra memory machinery.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# His core goals (the scoring axes) and real constraint. Kept here, not over-configured.
CORE_GOALS = ["Quant", "AI systems", "Career capital"]
FOCUSED_HOURS_PER_DAY = 3          # his realistic normal-day budget (2-4)

# Decision-intent lead-ins + action verbs: conservative so normal chat isn't hijacked.
_LEADIN = re.compile(
    r"\b(i want to|i wanna|(i'?m|i am) thinking of|thinking (of|about)|should i|"
    r"(i'?m|i am) planning to|i plan to|(i'?m|i am) considering|maybe i should|"
    r"i'?d like to|i feel like|i might|i'?m tempted to|planning on)\b", re.I)
# Stems + \w* so gerunds/tenses match too (build/building, join/joining, learn/learning).
# Ambiguous short words (do/add) are omitted to avoid matching unrelated words.
_ACTION = re.compile(
    r"\b(build|make|start|learn|work on|working on|creat|launch|explor|join|pursu|"
    r"switch|study|develop|design|implement|ship|prototyp|master|code|writ|"
    r"take up|set up|dive into|get into)\w*", re.I)


def detect_decision(text: str) -> str | None:
    """Return the proposal if `text` looks like a decision to commit effort, else None."""
    if _LEADIN.search(text) and _ACTION.search(text):
        return text.strip()
    return None


def _strip_think(t: str) -> str:
    return re.sub(r"<think>.*?</think>", "", t or "", flags=re.DOTALL).strip()


@dataclass
class AuditResult:
    proposal: str
    alignment: dict[str, int] = field(default_factory=dict)
    time_cost_hours: float = 0.0
    opportunity_cost: str = ""
    fragmentation_risk: str = ""
    fragmentation_note: str = ""
    recommendation: str = ""
    raw: str = ""                  # fallback if structured parse fails

    def render(self) -> str:
        if self.raw and not self.alignment:
            return self.raw
        days = self.time_cost_hours / FOCUSED_HOURS_PER_DAY if self.time_cost_hours else 0
        lines = [f"Decision audit: {self.proposal}", "", "Goal alignment:"]
        for goal, score in self.alignment.items():
            lines.append(f"  - {goal}: {score}/10")
        cost = f"~{self.time_cost_hours:.0f} focused hours"
        if days:
            cost += f"  (~{days:.0f} days at your {FOCUSED_HOURS_PER_DAY} hrs/day)"
        lines += [
            "", f"Time cost: {cost}",
            f"Opportunity cost: {self.opportunity_cost}",
            f"Fragmentation risk: {self.fragmentation_risk}"
            + (f" - {self.fragmentation_note}" if self.fragmentation_note else ""),
            "", f"Recommendation: {self.recommendation}",
        ]
        return "\n".join(lines)


class DecisionAuditor:
    def __init__(self, complete_fn, goals: list[str] | None = None,
                 log_path: Path | None = None):
        self.complete = complete_fn               # (system, user) -> str
        self.goals = goals or CORE_GOALS
        self.log_path = Path(log_path) if log_path else None

    def audit(self, proposal: str, current_focus: str = "") -> AuditResult:
        goals_csv = ", ".join(self.goals)
        system = (
            "You are Aditya's Decision Auditor. He is a systems-thinking engineer "
            "heading to quant finance + AI systems. His core driver is LEVERAGE and "
            "compounding; his #1 weakness is FRAGMENTATION (too many worthy goals vs "
            f"~{FOCUSED_HOURS_PER_DAY} focused hours/day); he measures progress by "
            "CAPABILITY ACCUMULATION, not activity. He wants reasoning-based pushback, "
            "not commands. Given a thing he is considering, audit it honestly. Score "
            f"alignment 0-10 against EACH of these goals: {goals_csv}. Estimate the "
            "realistic focused-hour cost. State what it displaces/delays given his "
            "scarce hours and current focus. Judge fragmentation risk (low/medium/high). "
            "Give a conditional, reasoning-based recommendation he can argue with. "
            "Return ONLY JSON: {\"alignment\":{<goal>:int,...},\"time_cost_hours\":number,"
            "\"opportunity_cost\":string,\"fragmentation_risk\":\"low|medium|high\","
            "\"fragmentation_note\":string,\"recommendation\":string}"
        )
        user = f"Considering: {proposal}"
        if current_focus:
            user += f"\nHis current focus: {current_focus}"
        raw = _strip_think(self.complete(system, user))
        result = self._parse(proposal, raw)
        self._log(result)
        return result

    def _parse(self, proposal: str, raw: str) -> AuditResult:
        m = re.search(r"\{.*\}", raw, flags=re.DOTALL)
        if m:
            try:
                d = json.loads(m.group(0))
                return AuditResult(
                    proposal=proposal,
                    alignment={str(k): int(v) for k, v in
                               (d.get("alignment") or {}).items()},
                    time_cost_hours=float(d.get("time_cost_hours") or 0),
                    opportunity_cost=str(d.get("opportunity_cost", "")).strip(),
                    fragmentation_risk=str(d.get("fragmentation_risk", "")).strip(),
                    fragmentation_note=str(d.get("fragmentation_note", "")).strip(),
                    recommendation=str(d.get("recommendation", "")).strip(),
                )
            except Exception:
                pass
        return AuditResult(proposal=proposal, raw=raw)   # graceful fallback

    def _log(self, result: AuditResult) -> None:
        if not self.log_path:
            return
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(f"\n## {stamp} - {result.proposal}\n\n{result.render()}\n")
        except Exception:
            pass
