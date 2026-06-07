"""Playbook execution engine (Part 6.2).

A small state machine. For each step it resolves variable references, executes
by type, validates the declared expected_output, stores the result for
downstream steps, announces progress, and applies the step's failure policy.

Dependencies are injected so the engine is testable without network/LLM:
  brain_complete(system, user) -> str     one-shot LLM call
  registry                                 ToolRegistry (tool dispatch)
  memory_recall(tag) -> list[str]          optional; for context_required tags
  on_progress(msg)                         optional progress callback
  ask_user(prompt) -> str                  optional; for user_input steps
"""
from __future__ import annotations

import json
import re
import time
from typing import Callable

from . import templating
from .models import Playbook, PlaybookResult, Step, StepResult

MAX_RETRIES = 3


def _coerce_json(raw: str) -> dict | None:
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


class StepFailure(Exception):
    pass


class PlaybookExecutor:
    def __init__(self, brain_complete: Callable[[str, str], str], registry=None,
                 memory_recall: Callable[[str], list[str]] | None = None,
                 on_progress: Callable[[str], None] | None = None,
                 ask_user: Callable[[str], str] | None = None,
                 llm_system: str = "", retry_wait: float = 2.0):
        self.brain_complete = brain_complete
        self.registry = registry
        self.memory_recall = memory_recall
        self.on_progress = on_progress or (lambda m: None)
        self.ask_user = ask_user
        self.llm_system = llm_system
        self.retry_wait = retry_wait

    # --- public ---
    def execute(self, pb: Playbook, inputs: dict) -> PlaybookResult:
        start = time.time()
        resolved_inputs = {**pb.default_inputs(), **inputs}
        missing = [i.name for i in pb.inputs_required
                   if not resolved_inputs.get(i.name)]
        if missing:
            return PlaybookResult(
                playbook=pb.name, success=False,
                error=f"missing required inputs: {', '.join(missing)}")

        memory_ctx = self._load_memory_context(pb)
        step_outputs: dict = {}
        results: list[StepResult] = []

        for idx, step in enumerate(pb.steps, 1):
            self.on_progress(f"step {idx}/{len(pb.steps)}: {step.name}")
            context = templating.build_context(resolved_inputs, step_outputs, memory_ctx)
            try:
                result = self._run_step(step, context)
            except StepFailure as e:
                result = self._handle_failure(step, str(e))
                if result is None:  # abort
                    return PlaybookResult(
                        playbook=pb.name, success=False, step_results=results,
                        error=f"aborted at step {step.id}: {e}",
                        duration_seconds=time.time() - start)
            results.append(result)
            step_outputs[step.id] = {**result.output, "raw": result.raw}

        summary, artifacts = self._finalize(pb, resolved_inputs, step_outputs)
        return PlaybookResult(
            playbook=pb.name, success=True, step_results=results,
            spoken_summary=summary, artifacts=artifacts,
            duration_seconds=time.time() - start)

    # --- step dispatch ---
    def _run_step(self, step: Step, context: dict) -> StepResult:
        if step.type == "tool_chain":
            return self._run_tool_chain(step, context)
        if step.type == "llm_analysis":
            return self._run_llm(step, context)
        if step.type == "user_input":
            return self._run_user_input(step, context)
        raise StepFailure(f"unknown step type {step.type!r}")

    def _run_tool_chain(self, step: Step, context: dict) -> StepResult:
        if self.registry is None:
            raise StepFailure("no tool registry available")
        chunks, errors = [], 0
        for action in step.actions:
            action = templating.render_obj(action, context)
            tool = action.get("tool")
            args = {k: v for k, v in action.items() if k != "tool"}
            out = self.registry.dispatch(tool, args)
            chunks.append(f"[{tool}] {out}")
            if str(out).startswith("ERROR"):
                errors += 1
        raw = "\n\n".join(chunks)
        if errors == len(step.actions):  # every action failed
            raise StepFailure(f"all {errors} tool action(s) failed")
        structured = self._structure(step, raw)
        return StepResult(step.id, step.name, success=True, output=structured, raw=raw)

    def _run_llm(self, step: Step, context: dict) -> StepResult:
        prompt = templating.render(step.prompt, context)
        system = self.llm_system
        if context.get("memory"):
            mem = "\n".join(f"- {k}: {v}" for k, v in context["memory"].items() if v)
            if mem:
                system = (system + "\n\n# Relevant memory\n" + mem).strip()
        if step.expected_output:
            prompt += ("\n\nReturn a JSON object with exactly these keys: "
                       f"{step.expected_output}. Concise values; null if unknown.")
        text = self.brain_complete(system, prompt)
        if not text or not text.strip():
            raise StepFailure("empty LLM response")
        structured = _coerce_json(text) or {} if step.expected_output else {}
        return StepResult(step.id, step.name, success=True,
                          output=structured, raw=text.strip())

    def _run_user_input(self, step: Step, context: dict) -> StepResult:
        prompt = templating.render(step.prompt, context)
        if self.ask_user is None:
            raise StepFailure("user_input step but no ask_user handler")
        answer = self.ask_user(prompt)
        return StepResult(step.id, step.name, success=True,
                          output={"answer": answer}, raw=answer)

    # --- expected_output structuring for tool_chain ---
    def _structure(self, step: Step, raw: str) -> dict:
        if not step.expected_output:
            return {}
        sys = ("You convert research notes into a strict JSON object. "
               "Output JSON only.")
        user = (f"From the notes below, produce a JSON object with exactly these "
                f"keys: {step.expected_output}. Use concise values; null if the "
                f"notes don't say.\n\nNOTES:\n{raw[:8000]}")
        try:
            return _coerce_json(self.brain_complete(sys, user)) or {}
        except Exception:
            return {}

    # --- failure handling (Part 6.4) ---
    def _handle_failure(self, step: Step, error: str) -> StepResult | None:
        mode = step.on_failure
        if mode == "retry":
            for attempt in range(MAX_RETRIES):
                self.on_progress(f"  retry {attempt+1}/{MAX_RETRIES}: {step.name}")
                if self.retry_wait:
                    time.sleep(self.retry_wait)
                try:
                    # rebuild minimal context (inputs/memory unchanged mid-step)
                    return self._run_step(step, templating.build_context({}, {}, {}))
                except StepFailure as e:
                    error = str(e)
            mode = "skip"  # exhausted retries -> degrade to skip
        if mode == "skip":
            self.on_progress(f"  skipped {step.name}: {error}")
            return StepResult(step.id, step.name, success=False,
                              skipped=True, error=error)
        if mode == "ask_user" and self.ask_user is not None:
            choice = self.ask_user(
                f"Step '{step.name}' failed: {error}\nProceed? (skip/abort)"
            ).strip().lower()
            if choice.startswith("skip"):
                return StepResult(step.id, step.name, success=False,
                                  skipped=True, error=error)
        return None  # abort

    # --- context + finalize ---
    def _load_memory_context(self, pb: Playbook) -> dict:
        if not self.memory_recall:
            return {}
        ctx = {}
        for tag in pb.context_required:
            try:
                facts = self.memory_recall(tag)
            except Exception:
                facts = []
            if facts:
                ctx[tag] = "; ".join(facts)
        return ctx

    def _finalize(self, pb: Playbook, inputs: dict, step_outputs: dict):
        context = templating.build_context(inputs, step_outputs, {})
        out = pb.output or {}
        summary = templating.render(out.get("spoken_summary", ""), context).strip()
        artifacts = []
        for a in out.get("artifacts", []) or []:
            rendered = templating.render(a, context)
            if "{" not in rendered:  # only keep fully-resolved paths
                artifacts.append(rendered)
        return summary, artifacts
