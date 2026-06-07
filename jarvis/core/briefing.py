"""Morning briefing — the self-firing command center (Phase 6).

Aggregates what Jarvis actually knows today (pending reminders, active projects,
recent decisions, the learned focus) and asks the brain for a short, focused
briefing. Framed around Aditya's prime directive: protect focus, pick a top few,
fight fragmentation. Degrades to a deterministic summary if the brain is down.
"""
from __future__ import annotations

from datetime import date, datetime


def _safe_tail(path, n: int) -> str:
    try:
        if path.exists():
            return path.read_text(encoding="utf-8")[-n:]
    except OSError:
        pass
    return ""


def gather_context(jarvis) -> dict:
    """Collect today's signals from the stores that exist."""
    ctx: dict = {"reminders": [], "projects": [], "decisions": "", "focus": ""}
    try:
        from .reminders import Reminders
        rem = Reminders(jarvis.config.data_dir / "reminders.jsonl")
        ctx["reminders"] = [
            {"text": r["text"], "due": r["due"]} for r in rem.pending()]
    except Exception:
        pass
    try:
        ctx["projects"] = [
            {"name": p["name"], "description": p.get("description", "")}
            for p in jarvis.memory.active_projects()]
    except Exception:
        pass
    ctx["decisions"] = _safe_tail(jarvis.config.data_dir / "decisions.md", 1200)
    try:
        ctx["focus"] = _safe_tail(jarvis.config.self_observations_path, 800)
    except Exception:
        pass
    return ctx


def _fallback(ctx: dict) -> str:
    lines = [f"Good morning. Here's your briefing for {date.today():%A, %b %d}."]
    if ctx["reminders"]:
        lines.append("\nReminders:")
        for r in ctx["reminders"]:
            lines.append(f"  - {r['text']} (due {r['due']})")
    if ctx["projects"]:
        lines.append("\nActive projects:")
        for p in ctx["projects"]:
            lines.append(f"  - {p['name']}")
    lines.append("\nWhat are your top 3 for today? Keep it focused.")
    return "\n".join(lines)


def morning_briefing(jarvis) -> str:
    ctx = gather_context(jarvis)
    rem = "\n".join(f"- {r['text']} (due {r['due']})" for r in ctx["reminders"]) \
        or "(none)"
    proj = "\n".join(f"- {p['name']}: {p['description']}".rstrip()
                     for p in ctx["projects"]) or "(none)"
    system = (
        "You are Jarvis giving Aditya a short morning briefing. His prime directive "
        "is to protect focus and fight fragmentation: too many worthy goals competing "
        "for too few focused hours. Be a strategist, not a cheerleader. Keep it to "
        "~6 lines: greet briefly, surface what matters from the inputs, then push him "
        "to commit to a top 1-3 for the day. Plain text, no markdown headers."
    )
    user = (f"Today is {date.today():%A, %B %d, %Y}.\n\n"
            f"PENDING REMINDERS:\n{rem}\n\nACTIVE PROJECTS:\n{proj}\n\n"
            f"RECENT DECISIONS (log tail):\n{ctx['decisions'][-600:] or '(none)'}\n\n"
            f"WHAT JARVIS KNOWS ABOUT HIS FOCUS:\n{ctx['focus'][:500] or '(none)'}\n\n"
            "Write the briefing:")
    try:
        out = jarvis._completion_fn()(system, user)
        import re
        out = re.sub(r"<think>.*?</think>", "", out or "", flags=re.DOTALL).strip()
        return out or _fallback(ctx)
    except Exception:
        return _fallback(ctx)
