"""The planner/router — one decision point for every request.

Replaces the old `Jarvis.ask()` if-chain (UNIFIED_PLATFORM_PLAN.md Part 2 ②).
Instead of a sequence of `if` branches, a request is *classified* into one
`Intent` and *dispatched* to exactly one handler. Behavior is identical to the
old chain (same order, same outputs); the win is structure: new intents and
per-intent behavior (e.g. Phase 3's per-intent tool loading) plug in here
instead of growing the chain.

The router drives the `Jarvis` orchestrator as a service — it deliberately
reaches into Jarvis internals (`_registry`, `_run_brain`, `_messages`), because
the orchestration logic is exactly what's moving up into the kernel layer.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any, Callable

from ..core.decision import detect_decision
from ..core.mode_router import Mode
from ..core.reminders import Reminders, parse_reminder
from ..core.teaching import detect_teaching

if TYPE_CHECKING:
    from ..app import Jarvis

# A chat turn only gets tool schemas attached when it looks like it wants an
# action (Phase 3: per-intent tool loading saves ~0.7s of prefill on the pure
# advice/conversation turns that make up most of this user's usage). Errs toward
# including tools when any of these signals appear; pure chat gets none.
_TOOL_SIGNALS = re.compile(
    r"\b(search|google|look up|find (online|out)|browse|website|web|url|http|"
    r"navigate|open (the )?(site|page|browser|url|link)|click|screenshot|"
    r"run|execute|python|shell|command|script|compute|calculate|"
    r"file|folder|directory|read|write|save|create|spreadsheet|excel|xlsx|"
    r"powerpoint|pptx|deck|slide|download|fetch|scrape|browser_\w+|"
    r"source|your code|your own|yourself|rewrite|refactor|improve|"
    r"architecture|codebase|\w*_source|"
    r"mouse|keyboard|cursor|pointer|type|press|scroll|computer|desktop|"
    r"screen|app|window|control)\b",
    re.IGNORECASE)


class Intent(str, Enum):
    TEACHING = "teaching"      # "remember that ..." -> save a fact, no LLM
    REMINDER = "reminder"      # "remind me to ... at ..." -> schedule a nudge
    PLAYBOOK = "playbook"      # a matching workflow -> run the engine
    DECISION = "decision"      # "should I ..." -> audit against goals/hours
    CHAT = "chat"             # everything else -> the brain (tool-use loop)


@dataclass
class Plan:
    intent: Intent
    mode: Mode
    payload: dict[str, Any] = field(default_factory=dict)


class Router:
    def __init__(self, jarvis: "Jarvis"):
        self.j = jarvis

    # --- classification (mirrors the old chain's ORDER exactly) ---
    def classify(self, text: str, mode: Mode) -> Plan:
        if mode == Mode.PERSONAL:
            taught = detect_teaching(text)
            if taught is not None:
                return Plan(Intent.TEACHING, mode, {"taught": taught})

        if mode == Mode.PERSONAL:
            parsed = parse_reminder(text)
            if parsed is not None:
                return Plan(Intent.REMINDER, mode,
                            {"task": parsed[0], "due": parsed[1]})

        if mode == Mode.PERSONAL and self.j.config.get(
                "playbooks", "auto_trigger", default=True):
            match = self.j.matcher().match(text)
            if match is not None:
                return Plan(Intent.PLAYBOOK, mode, {"match": match})

        if mode == Mode.PERSONAL:
            proposal = detect_decision(text)
            if proposal is not None:
                return Plan(Intent.DECISION, mode, {"proposal": proposal})

        return Plan(Intent.CHAT, mode, {})

    # --- the single entry point Jarvis.ask() delegates to ---
    def handle(self, text: str, *,
               on_text: Callable[[str], None] | None = None,
               on_tool: Callable[[str, dict], None] | None = None,
               on_progress: Callable[[str], None] | None = None,
               keep_history: bool = False) -> tuple[str, Mode]:
        mode = self.j.mode_router.route(text)
        self.j.state.touch_query()
        plan = self.classify(text, mode)

        handler = {
            Intent.TEACHING: self._handle_teaching,
            Intent.REMINDER: self._handle_reminder,
            Intent.PLAYBOOK: self._handle_playbook,
            Intent.DECISION: self._handle_decision,
            Intent.CHAT: self._handle_chat,
        }[plan.intent]

        reply = handler(text, plan, on_text=on_text, on_tool=on_tool,
                        on_progress=on_progress, keep_history=keep_history)
        return reply, mode

    # --- handlers (one per intent; bodies lifted verbatim from ask()) ---
    def _handle_teaching(self, text: str, plan: Plan, *,
                         on_text=None, **_) -> str:
        taught = plan.payload["taught"]
        res = self.j.memory_service().learn_fact(
            taught.content, category=taught.category, source="user_taught")
        if res["status"] == "duplicate":
            reply = f"Already noted: {taught.content}."
        else:
            reply = f"Got it - I'll remember that {taught.content}."
            if res["status"] == "conflict":
                reply += (" (Heads up: it may conflict with something I "
                          "had; say 'show conflicts' to review.)")
        if on_text:
            on_text(reply)
        return reply

    def _handle_reminder(self, text: str, plan: Plan, *, on_text=None, **_) -> str:
        task, due = plan.payload["task"], plan.payload["due"]
        Reminders(self.j.config.data_dir / "reminders.jsonl").add(task, due)
        reply = f"Got it - I'll remind you to {task} at {due:%a %b %d, %I:%M %p}."
        if on_text:
            on_text(reply)
        return reply

    def _handle_playbook(self, text: str, plan: Plan, *,
                         on_text=None, on_progress=None, **_) -> str:
        match = plan.payload["match"]
        if on_progress:
            on_progress(f"matched playbook '{match.playbook.name}' "
                        f"({match.method}, conf {match.confidence:.2f})")
        result = self.j.run_playbook(match.playbook, match.entities,
                                     on_progress=on_progress)
        reply = result.spoken_summary or (
            f"Playbook '{result.playbook}' "
            f"{'completed' if result.success else 'failed: ' + (result.error or '')}.")
        if on_text:
            on_text(reply)
        return reply

    def _handle_decision(self, text: str, plan: Plan, *,
                         on_text=None, **_) -> str:
        reply = self.j.audit_decision(plan.payload["proposal"])
        if on_text:
            on_text(reply)
        return reply

    def _chat_needs_tools(self, text: str) -> bool:
        """Whether a plain chat turn should carry tool schemas. Gated by
        config `brain.tools_on_demand` (default on); when off, always attach."""
        if not self.j.config.get("brain", "tools_on_demand", default=True):
            return True
        return bool(_TOOL_SIGNALS.search(text))

    def _handle_chat(self, text: str, plan: Plan, *,
                     on_text=None, on_tool=None, keep_history=False, **_) -> str:
        system_blocks = self.j.prompt_builder.build_system_blocks(plan.mode, text)
        # Per-intent tools: skip the schemas (faster prefill) on pure-chat turns.
        registry = (self.j._registry(plan.mode)
                    if self._chat_needs_tools(text) else None)
        messages = self.j._messages if keep_history else []
        messages.append({"role": "user", "content": text})
        # Opt-in frontier brain for chat (e.g. self-editing / multi-step) when the
        # user has added 'chat' to brain.cloud_for and a key is set; else local.
        return self.j._run_brain(system_blocks, messages, registry,
                                 on_text, on_tool,
                                 prefer_cloud=self.j._cloud_for("chat"))
