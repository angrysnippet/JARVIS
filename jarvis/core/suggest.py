"""Capability suggester — make Jarvis offer the right feature on its own.

When Aditya asks something that clearly needs a capability (look at the screen,
search the web, operate the computer), Jarvis shouldn't make him pick the tool by
hand. This detects the cue and returns an OFFER ("Want me to look at your
screen?") that the surface shows as a one-click chip / speaks aloud; accepting
runs that capability. Deliberately conservative so it only fires on clear cues.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class Suggestion:
    kind: str        # vision | search | computer
    label: str       # short chip text
    offer: str       # the spoken/shown question


# Order matters: first match wins (most specific first).
_RULES = [
    ("vision", re.compile(
        r"\b(on (my|the) screen|this error|what('?s| is) (this|on)|read (this|the screen|my screen)|"
        r"look at (my|the|this) screen|see my screen|on screen|this (page|window|code) (here|on)|"
        r"what (do you see|am i looking at))\b", re.I),
     "\U0001F441 Look at my screen",
     "Want me to look at your screen to help with that?"),

    ("computer", re.compile(
        r"\b(open (notepad|chrome|the app|file explorer|settings|\w+ app)|launch \w+|"
        r"click (on|the)|double.?click|type (this|that|it)|press \w+|scroll (up|down)|"
        r"do (it|this|that) (for me|on my)|on my (computer|laptop|behalf|machine)|"
        r"control (my )?(computer|mouse|keyboard))\b", re.I),
     "\U0001F5B1 Do it on my computer",
     "Want me to do that on your computer (mouse/keyboard)?"),

    ("search", re.compile(
        r"\b(search (the web|for|online)|look (this |it )?up|google|find .*(online|on the web)|"
        r"latest|current (price|news|status|version)|news (on|about)|how much (is|does|are))\b", re.I),
     "\U0001F50E Search the web",
     "Want me to search the web for that?"),
]


def suggest(text: str) -> Suggestion | None:
    t = text or ""
    for kind, rx, label, offer in _RULES:
        if rx.search(t):
            return Suggestion(kind=kind, label=label, offer=offer)
    return None
