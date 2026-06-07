"""Multi-agent team (Claude-Code-style subagents) for Jarvis.

A small orchestration layer: a lead agent plans a task into sub-tasks, delegates
each to a specialized teammate (researcher / analyst / writer / reviewer), then
synthesizes the results. Every agent runs on the local Ollama brain (qwen3:8b)
via the same tool-use loop the main brain uses, so the whole team is free.
"""
from .roster import Agent, DEFAULT_TEAM, team_by_name
from .team import AgentTeam, Subtask, TeamResult

__all__ = [
    "Agent",
    "DEFAULT_TEAM",
    "team_by_name",
    "AgentTeam",
    "Subtask",
    "TeamResult",
]
