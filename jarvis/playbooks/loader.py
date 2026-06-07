"""Playbook loader + validator (Part 6.1 Validation).

Parses YAML playbooks into Playbook objects and validates structure before they
can run. Validation is strict on the things the executor depends on (step types,
unique ids, failure modes) and lenient elsewhere.
"""
from __future__ import annotations

from pathlib import Path

import yaml

from .models import FAILURE_MODES, STEP_TYPES, Input, Playbook, Step


class PlaybookError(Exception):
    pass


def _parse_inputs(block: dict | None) -> tuple[list[Input], list[Input]]:
    block = block or {}
    required = [
        Input(name=i["name"], type=i.get("type", "string"),
              description=i.get("description", ""), required=True)
        for i in (block.get("required") or [])
    ]
    optional = [
        Input(name=i["name"], type=i.get("type", "string"),
              description=i.get("description", ""), required=False,
              default=i.get("default"))
        for i in (block.get("optional") or [])
    ]
    return required, optional


def _parse_steps(raw_steps: list[dict]) -> list[Step]:
    steps = []
    for s in raw_steps:
        steps.append(Step(
            id=s.get("id"),
            name=s.get("name", str(s.get("id"))),
            type=s.get("type", ""),
            actions=s.get("actions", []) or [],
            prompt=s.get("prompt", "") or "",
            expected_output=s.get("expected_output", []) or [],
            on_failure=s.get("on_failure", "abort"),
            timeout=s.get("timeout"),
        ))
    return steps


def parse_playbook(data: dict, source_path: str | None = None) -> Playbook:
    if not data.get("name"):
        raise PlaybookError(f"{source_path or 'playbook'}: missing 'name'")
    required, optional = _parse_inputs(data.get("inputs"))
    pb = Playbook(
        name=data["name"],
        version=str(data.get("version", "1.0")),
        description=data.get("description", "").strip(),
        trigger_phrases=data.get("trigger_phrases", []) or [],
        inputs_required=required,
        inputs_optional=optional,
        context_required=[
            (t.get("tag") if isinstance(t, dict) else t)
            for t in (data.get("context_required") or [])
        ],
        steps=_parse_steps(data.get("steps", []) or []),
        output=data.get("output", {}) or {},
        complexity=int(data.get("complexity", 5)),
        meta={k: data[k] for k in
              ("last_used", "success_count", "failure_count",
               "avg_duration_minutes", "user_corrections_applied") if k in data},
        source_path=source_path,
    )
    validate(pb)
    return pb


def validate(pb: Playbook) -> None:
    seen_ids = set()
    for st in pb.steps:
        if st.id is None:
            raise PlaybookError(f"{pb.name}: a step is missing 'id'")
        if st.id in seen_ids:
            raise PlaybookError(f"{pb.name}: duplicate step id {st.id!r}")
        seen_ids.add(st.id)
        if st.type not in STEP_TYPES:
            raise PlaybookError(
                f"{pb.name} step {st.id}: invalid type {st.type!r} "
                f"(expected one of {sorted(STEP_TYPES)})")
        if st.on_failure not in FAILURE_MODES:
            raise PlaybookError(
                f"{pb.name} step {st.id}: invalid on_failure {st.on_failure!r}")
        if st.type == "tool_chain" and not st.actions:
            raise PlaybookError(f"{pb.name} step {st.id}: tool_chain needs actions")
        if st.type in ("llm_analysis", "user_input") and not st.prompt:
            raise PlaybookError(f"{pb.name} step {st.id}: {st.type} needs a prompt")


def load_playbook_file(path: Path) -> Playbook:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise PlaybookError(f"{path}: not a YAML mapping")
    return parse_playbook(data, source_path=str(path))


def load_playbooks(directory: Path) -> dict[str, Playbook]:
    out: dict[str, Playbook] = {}
    if not directory.exists():
        return out
    for path in sorted(directory.glob("*.y*ml")):
        pb = load_playbook_file(path)
        out[pb.name] = pb
    return out
