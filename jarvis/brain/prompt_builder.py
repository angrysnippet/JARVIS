"""Context Assembler (Layer 6).

Builds the system prompt for a turn based on mode:

  Pure mode     -> neutral system prompt, no profile, no memory.
  Personal mode -> personal_system.md + profile.md + retrieved memory + projects.

Returns the system prompt as a list of Anthropic content blocks so the large,
static portion (style + profile) can be marked with cache_control for prompt
caching, while the volatile portion (memory/projects) stays uncached.
"""
from __future__ import annotations

from pathlib import Path

from ..config import Config
from ..core.mode_router import Mode


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""


class PromptBuilder:
    def __init__(self, config: Config, memory_store=None):
        self.config = config
        self.memory = memory_store  # MemoryStore | None (Phase 2 wires retrieval)

    def build_system_blocks(self, mode: Mode, query: str) -> list[dict]:
        if mode == Mode.PURE:
            text = _read(self.config.pure_system_path) or (
                "You are a clear, accurate, neutral assistant."
            )
            return [{"type": "text", "text": text}]

        # Personal mode -----------------------------------------------------
        style = _read(self.config.personal_system_path)
        profile = _read(self.config.profile_path)
        static = f"{style}\n\n# Aditya's Profile\n\n{profile}".strip()

        # The living layer: what Jarvis has learned about Aditya over time. Part of
        # who he is, so it's always present (not query-gated like recalled memory).
        learned = _read(self.config.self_observations_path)
        if learned:
            static += f"\n\n# What Jarvis has learned about Aditya\n\n{learned}"

        # How to engage — the difference between a parrot and a partner. Keeps
        # Jarvis curious and growing instead of reciting the profile back.
        static += (
            "\n\n# How to engage Aditya\n"
            "You are getting to know Aditya over time, not reciting a file. Rules:\n"
            "- NEVER read his profile back at him or repeat what he already knows.\n"
            "- Build on what you know; reference specifics from earlier when relevant.\n"
            "- Be a curious thinking-partner: end most replies with ONE sharp, "
            "specific follow-up question that deepens your understanding of him — his "
            "reasoning, motivations, interests, context, or trade-offs. Not generic "
            "small talk; a real question that earns new information.\n"
            "- Cross-question and push back when his reasoning is thin, like a sharp "
            "mentor would. Treat every exchange as a chance to learn him better.")

        # What Jarvis is still curious about (open questions it wants answered).
        data_dir = getattr(self.config, "data_dir", None)
        curious = _read(Path(data_dir) / "curiosity.md") if data_dir else ""
        if curious:
            static += ("\n\n# Things you still want to learn about Aditya\n"
                       "Weave ONE of these into the conversation naturally when it "
                       "fits (don't interrogate):\n" + curious)

        # Self-knowledge: Jarvis can inspect and improve its OWN source code.
        static += (
            "\n\n# Your own codebase\n"
            "You are a Python app whose source you can read and edit. Use "
            "list_source / read_source / search_source to explore yourself, and "
            "write_source to change yourself (it backs up the original and asks "
            "permission). Your design is documented in SELF_ARCHITECTURE.md and "
            "UNIFIED_PLATFORM_PLAN.md at the project root. When improving yourself: "
            "read the relevant files first, make small focused edits, keep the code "
            "valid, and tell Aditya to run the smoke tests (scripts/smoke_*.py) to "
            "verify. Never edit data/ or secrets.")

        blocks: list[dict] = [
            {
                "type": "text",
                "text": static,
                # Static every turn -> cache it (5-minute TTL on Anthropic).
                "cache_control": {"type": "ephemeral"},
            }
        ]

        dynamic_parts: list[str] = []

        projects = self._active_projects()
        if projects:
            dynamic_parts.append("## Active projects\n" + projects)

        memory = self._retrieve_memory(query)
        if memory:
            dynamic_parts.append("## Relevant memory\n" + memory)

        if dynamic_parts:
            blocks.append({"type": "text", "text": "\n\n".join(dynamic_parts)})

        return blocks

    # --- helpers (degrade gracefully when memory store is absent) ---
    def _active_projects(self) -> str:
        if not self.memory:
            return ""
        try:
            rows = self.memory.active_projects()
        except Exception:
            return ""
        return "\n".join(f"- {r['name']}: {r.get('description','')}".rstrip()
                         for r in rows)

    def _retrieve_memory(self, query: str) -> str:
        if not self.memory:
            return ""
        try:
            facts = self.memory.recall(query, top_k=self.config.get(
                "context", "memory_top_k", default=8))
        except Exception:
            return ""
        return "\n".join(f"- {f['content']}" for f in facts)
