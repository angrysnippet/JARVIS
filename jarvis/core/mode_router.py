"""Mode Router — Pure vs Personal (Layer 4 / Part 4 of the spec).

Mode is a SYSTEM setting, changed only by an explicit action (the app's toggle or
`jarvis mode ...`) — never by the content of a normal question. This fixes the old
gotcha where the words "pure mode" inside a query silently flipped the session and
disabled memory.

`route()` decision:
  1. Session mode (last explicitly set, from state.json)
  2. Initial default (from config; spec default = personal)
"""
from __future__ import annotations

import enum
from typing import Optional

from .state import State

PURE_PHRASES = ("pure mode", "vanilla mode", "no context")
PERSONAL_PHRASES = ("personal mode", "Aditya mode", "full context")


class Mode(str, enum.Enum):
    PURE = "pure"
    PERSONAL = "personal"


class ModeRouter:
    def __init__(self, state: State, default_mode: str = "personal"):
        self.state = state
        self.default_mode = Mode(default_mode)

    def route(self, input_text: str) -> Mode:
        # NOTE: deliberately does NOT inspect input_text for mode phrases — mode
        # changes are explicit only (see set_mode). This prevents a question that
        # happens to contain "pure mode" from silently switching the session.
        if self.state.current_mode:
            return Mode(self.state.current_mode)
        return self.default_mode

    def current(self) -> Mode:
        return Mode(self.state.current_mode) if self.state.current_mode \
            else self.default_mode

    @staticmethod
    def detect_explicit_mode(text: str) -> Optional[Mode]:
        """Parse an explicit 'switch to X mode' command (used by the CLI/toggle,
        NOT by route())."""
        t = text.lower()
        if any(p in t for p in PURE_PHRASES):
            return Mode.PURE
        if any(p in t for p in PERSONAL_PHRASES):
            return Mode.PERSONAL
        return None

    def set_mode(self, mode: Mode) -> None:
        self.state.set_mode(mode.value)
