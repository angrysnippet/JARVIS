"""Smoke test for the living self-model (self-deepening loop).

Uses a deterministic mock brain (no Ollama needed). Run: python scripts/smoke_self_model.py
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jarvis.core.mode_router import Mode
from jarvis.core.self_model import SelfModel
from jarvis.brain.prompt_builder import PromptBuilder


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        raise SystemExit(1)


def main() -> int:
    tmp = Path(tempfile.mkdtemp())
    obs_path = tmp / "self_observations.md"

    # Mock brain: observe() returns two facts; one duplicates a known one.
    def fake_complete(system: str, user: str) -> str:
        if "Consolidated" in user:
            return '["Aditya prefers depth over breadth.", "Aditya is building a local AI assistant."]'
        return ('["Aditya prefers learning by building projects.", '
                '"Aditya is currently focused on C++ for quant."]')

    sm = SelfModel(obs_path, fake_complete)

    new = sm.observe([("I learn best by building things", "Noted — projects it is.")])
    check("observe extracts observations", len(new) == 2, str(new))

    added = sm.reflect([("again", "ok")])
    check("reflect persists new observations", obs_path.exists() and len(added) >= 1)
    check("file contains a learned bullet", "Aditya" in obs_path.read_text(encoding="utf-8"))

    # Dedup: re-running with the same facts known should add nothing new.
    again = sm.observe([("more", "ok")])
    check("dedup filters already-known observations", again == [], str(again))

    # Consolidation rewrites via the mock (needs >=4 items to trigger).
    sm._write(["Aditya A.", "Aditya B.", "Aditya C.", "Aditya D."])
    sm.consolidate()
    check("consolidate rewrites the layer",
          "prefers depth over breadth" in obs_path.read_text(encoding="utf-8"))

    # Transcript pairing.
    from jarvis.app import Jarvis
    pairs = Jarvis._exchanges_from_messages([
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": [{"type": "text", "text": "hello"}]},
        {"role": "user", "content": "bye"},
        {"role": "assistant", "content": "see ya"},
    ])
    check("pairs transcript into exchanges",
          pairs == [("hi", "hello"), ("bye", "see ya")], str(pairs))

    # Injection: the learned layer must ride into the personal-mode system prompt.
    stub_cfg = SimpleNamespace(
        pure_system_path=tmp / "pure.md",
        personal_system_path=tmp / "sys.md",
        profile_path=tmp / "profile.md",
        self_observations_path=obs_path,
    )
    (tmp / "sys.md").write_text("You are Jarvis.", encoding="utf-8")
    (tmp / "profile.md").write_text("Core model.", encoding="utf-8")
    pb = PromptBuilder(stub_cfg, memory_store=None)
    blocks = pb.build_system_blocks(Mode.PERSONAL, "anything")
    static = blocks[0]["text"]
    check("learned layer injected into context",
          "What Jarvis has learned about Aditya" in static and "depth over breadth" in static)

    print("\nALL SELF-MODEL SMOKE TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
