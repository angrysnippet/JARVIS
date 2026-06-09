"""Text formatting helpers shared across surfaces.

`speech_text` turns a Markdown-formatted reply into clean spoken text: the local
brain writes Markdown (## headings, **bold**, bullet lists, `code`), and a TTS
engine reading those symbols aloud ("hash hash star star") sounds broken. This
strips the formatting and flattens lists/headings into flowing sentences so the
voice is precise instead of reading punctuation and line fragments.
"""
from __future__ import annotations

import re

_FENCE = re.compile(r"```[\s\S]*?```")
_INLINE_CODE = re.compile(r"`([^`]*)`")
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_HEADING = re.compile(r"^\s*#{1,6}\s*(.*)$")
_BULLET = re.compile(r"^\s*[-*+]\s+")
_NUMBERED = re.compile(r"^\s*\d+[.)]\s+")
_QUOTE = re.compile(r"^\s*>\s?")
_EMPHASIS = re.compile(r"(\*\*|\*|__|_|~~)")


def speech_text(text: str) -> str:
    """Markdown -> plain text suitable for text-to-speech."""
    t = text or ""
    t = _FENCE.sub(" (code snippet) ", t)        # don't read code blocks aloud
    t = _INLINE_CODE.sub(r"\1", t)               # keep inline-code text
    t = _LINK.sub(r"\1", t)                       # [label](url) -> label

    out: list[str] = []
    for line in t.split("\n"):
        s = line.rstrip()
        h = _HEADING.match(s)
        if h:                                     # heading -> its own sentence
            s = h.group(1).strip()
            if s and s[-1] not in ".!?:":
                s += "."
        s = _BULLET.sub("", s)                    # drop list markers so items
        s = _NUMBERED.sub("", s)                  # read as flowing sentences
        s = _QUOTE.sub("", s)
        out.append(s)
    t = "\n".join(out)

    t = _EMPHASIS.sub("", t)                       # **bold**/_italic_ markers
    t = t.replace("|", " ").replace("#", " ")     # stray table/heading chars
    t = re.sub(r"\n{2,}", ". ", t)                # paragraph break -> sentence
    t = re.sub(r"\n", ". ", t)                    # line break -> sentence
    t = t.replace(":.", ":")                       # tidy "label:. items"
    t = re.sub(r"(?:\.\s*){2,}", ". ", t)         # collapse repeated periods
    t = re.sub(r"\s{2,}", " ", t)                 # collapse whitespace
    return t.strip()
