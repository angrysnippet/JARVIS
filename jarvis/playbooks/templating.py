"""Variable resolution for playbooks (Part 6.3).

Renders ``{...}`` references in step args/prompts against an execution context.
Supported reference forms:
    {input_name}              bare input value
    {inputs.field}            explicit input value
    {from_step_1.field}       a prior step's structured output field
    {from_step_1}             a prior step's raw text
    {memory.tag}              memory injected for a context_required tag

Unknown references are left intact (so a malformed reference is visible in the
output rather than silently blanked).
"""
from __future__ import annotations

import re

_REF_RE = re.compile(r"\{([a-zA-Z0-9_.\[\]]+)\}")


def _lookup(path: str, context: dict):
    parts = path.split(".")
    cur = context
    for p in parts:
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return None
    return cur


def build_context(inputs: dict, step_outputs: dict, memory: dict | None = None) -> dict:
    """Compose the lookup namespace.

    step_outputs maps step_id -> {"raw": str, **structured_fields}. We expose
    each as ``from_step_<id>`` and the structured fields are reachable via dots.
    """
    ctx: dict = dict(inputs)          # bare input names
    ctx["inputs"] = dict(inputs)
    ctx["memory"] = memory or {}
    for sid, out in step_outputs.items():
        ctx[f"from_step_{sid}"] = out
    return ctx


def render(template: str, context: dict) -> str:
    if not isinstance(template, str) or "{" not in template:
        return template

    def repl(m: re.Match) -> str:
        val = _lookup(m.group(1), context)
        return m.group(0) if val is None else str(val)

    return _REF_RE.sub(repl, template)


def render_obj(obj, context: dict):
    """Recursively render strings inside dicts/lists."""
    if isinstance(obj, str):
        return render(obj, context)
    if isinstance(obj, dict):
        return {k: render_obj(v, context) for k, v in obj.items()}
    if isinstance(obj, list):
        return [render_obj(v, context) for v in obj]
    return obj


def unresolved_refs(text: str) -> list[str]:
    return _REF_RE.findall(text) if isinstance(text, str) else []
