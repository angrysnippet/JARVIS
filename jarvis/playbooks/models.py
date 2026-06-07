"""Playbook data model (Part 3.5 / Part 6 of the spec).

Plain dataclasses so playbooks stay inspectable and the executor can reason
about them without YAML semantics leaking in.
"""
from __future__ import annotations

from dataclasses import dataclass, field

STEP_TYPES = {"tool_chain", "llm_analysis", "user_input"}
FAILURE_MODES = {"retry", "skip", "ask_user", "abort"}


@dataclass
class Input:
    name: str
    type: str = "string"
    description: str = ""
    required: bool = True
    default: object = None


@dataclass
class Step:
    id: object                      # int or str, unique within the playbook
    name: str
    type: str                       # one of STEP_TYPES
    actions: list[dict] = field(default_factory=list)   # tool_chain
    prompt: str = ""                # llm_analysis / user_input
    expected_output: list[str] = field(default_factory=list)
    on_failure: str = "abort"       # one of FAILURE_MODES
    timeout: float | None = None


@dataclass
class Playbook:
    name: str
    version: str = "1.0"
    description: str = ""
    trigger_phrases: list[str] = field(default_factory=list)
    inputs_required: list[Input] = field(default_factory=list)
    inputs_optional: list[Input] = field(default_factory=list)
    context_required: list[str] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    output: dict = field(default_factory=dict)
    complexity: int = 5             # used by the brain router (Layer 7)
    meta: dict = field(default_factory=dict)
    source_path: str | None = None

    def default_inputs(self) -> dict:
        return {i.name: i.default for i in self.inputs_optional if i.default is not None}


@dataclass
class StepResult:
    step_id: object
    name: str
    success: bool
    output: dict = field(default_factory=dict)   # structured fields for downstream refs
    raw: str = ""                                # raw text (tool output / llm text)
    skipped: bool = False
    error: str | None = None


@dataclass
class PlaybookResult:
    playbook: str
    success: bool
    step_results: list[StepResult] = field(default_factory=list)
    spoken_summary: str = ""
    artifacts: list[str] = field(default_factory=list)
    error: str | None = None
    duration_seconds: float = 0.0
