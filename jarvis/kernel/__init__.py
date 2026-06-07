"""Jarvis kernel — the single runtime spine.

`JarvisSession` is the one object that owns the conversation and drives a turn.
Every surface (PyWebView window, orb, voice, CLI) is meant to become a *thin
client* of this kernel: it calls `session.submit(text)` and renders the events
the kernel emits. This is the heart of the unified-platform plan
(`UNIFIED_PLATFORM_PLAN.md`, Part 2 ①).
"""
from .session import JarvisSession, Event

__all__ = ["JarvisSession", "Event"]
