"""Agent team orchestrator: plan -> delegate -> synthesize.

Depends only on two callables so it's brain-agnostic and easy to test:
  run_fn(system_text, messages, registry, on_text, on_tool) -> str
      a tool-capable agentic turn (LocalBrain.run / CloudBrain.run, adapted)
  complete_fn(system, user) -> str
      a one-shot, tool-free completion (used for planning + synthesis)

The lead agent plans the task into a few sub-tasks (as JSON), each assigned to a
teammate. Each teammate runs with a registry scoped to its allowed tools. Prior
sub-task outputs are passed forward as context. The lead then synthesizes a final
answer. If planning output can't be parsed, a sensible default pipeline is used.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Callable

from .roster import LEAD, Agent, team_by_name

MAX_SUBTASKS = 5
_CTX_CHARS = 1500  # how much of each prior output to pass to the next agent

# Phrases that signal a research step came back without grounded data. Used to
# tell deferring agents (the analyst) not to invent figures.
_NO_DATA_MARKERS = (
    "not found", "no credible", "does not appear", "not available",
    "could not find", "couldn't find", "no data", "not widely published",
    "no specific", "unable to find", "not surfaced", "no relevant",
    "insufficient", "not enough", "no market size",
)


@dataclass
class Subtask:
    agent: str
    task: str


@dataclass
class StepOutput:
    agent: str
    title: str
    task: str
    output: str


@dataclass
class TeamResult:
    task: str
    plan: list[Subtask]
    steps: list[StepOutput] = field(default_factory=list)
    final: str = ""
    saved_path: str = ""  # workspace path the final answer was written to


class _ScopedRegistry:
    """Wraps a ToolRegistry, exposing only an agent's allowed tools."""

    def __init__(self, base, allowed: tuple[str, ...] | None):
        self._base = base
        self._allowed = allowed  # None => all tools

    def anthropic_schemas(self) -> list[dict]:
        schemas = self._base.anthropic_schemas()
        if self._allowed is None:
            return schemas
        return [t for t in schemas if t["name"] in self._allowed]

    def dispatch(self, name: str, args: dict) -> str:
        if self._allowed is not None and name not in self._allowed:
            return f"ERROR: this agent is not permitted to use tool '{name}'"
        return self._base.dispatch(name, args)


def _coerce_list(raw: str) -> list | None:
    """Pull the first JSON array out of a model response."""
    m = re.search(r"\[.*\]", raw, re.DOTALL)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
        return data if isinstance(data, list) else None
    except json.JSONDecodeError:
        return None


class AgentTeam:
    def __init__(
        self,
        run_fn: Callable[..., str],
        complete_fn: Callable[[str, str], str],
        registry,
        team: tuple[Agent, ...] | None = None,
        llm_system: str = "",
        on_event: Callable[[str, str], None] | None = None,
        max_subtasks: int = MAX_SUBTASKS,
        always_review: bool = True,
        check_citations: bool = True,
    ):
        from .roster import DEFAULT_TEAM
        self.run_fn = run_fn
        self.complete_fn = complete_fn
        self.registry = registry
        self.roster = team_by_name(team or DEFAULT_TEAM)
        self.workers = [a for a in self.roster.values() if a.name != LEAD.name]
        self.llm_system = llm_system
        self.on_event = on_event or (lambda kind, msg: None)
        self.max_subtasks = max_subtasks
        self.always_review = always_review
        self.check_citations = check_citations

    # --- public ---
    def run(self, task: str) -> TeamResult:
        plan = self._plan(task)
        self.on_event("plan", "; ".join(f"{s.agent}: {s.task}" for s in plan))

        steps: list[StepOutput] = []
        for i, sub in enumerate(plan, 1):
            agent = self.roster.get(sub.agent) or self.roster["analyst"]
            self.on_event("delegate", f"{i}/{len(plan)} -> {agent.title}: {sub.task}")
            output = self._run_agent(agent, sub.task, task, steps)
            steps.append(StepOutput(agent.name, agent.title, sub.task, output))

        # Citation check: if the team produced a draft (writer ran), verify every
        # source it cited with a live search before it goes out.
        if (self.check_citations and "fact-checker" in self.roster
                and any(s.agent == "writer" for s in steps)
                and (not steps or steps[-1].agent != "fact-checker")):
            checker = self.roster["fact-checker"]
            csub = ("Verify every source, statistic, and dated claim cited in the "
                    "team's draft above using live web_search. Mark each VERIFIED "
                    "or UNVERIFIED, and say exactly which to remove or hedge.")
            self.on_event("delegate", f"CHECK -> {checker.title}: {csub}")
            output = self._run_agent(checker, csub, task, steps)
            steps.append(StepOutput(checker.name, checker.title, csub, output))

        # Mandatory QA: always end with a reviewer pass (unless the plan already
        # did, or the roster has no reviewer), so every team run is checked.
        if (self.always_review and "reviewer" in self.roster
                and (not steps or steps[-1].agent != "reviewer")):
            reviewer = self.roster["reviewer"]
            rsub = ("Review the team's work above for the goal. Flag factual "
                    "errors, unsupported claims, missing caveats, and arithmetic "
                    "mistakes, each with a fix. If it is solid, say so in one line.")
            self.on_event("delegate", f"QA -> {reviewer.title}: {rsub}")
            output = self._run_agent(reviewer, rsub, task, steps)
            steps.append(StepOutput(reviewer.name, reviewer.title, rsub, output))

        self.on_event("synthesize", "lead is merging the team's work")
        final = self._synthesize(task, steps)
        return TeamResult(task=task, plan=plan, steps=steps, final=final)

    # --- planning ---
    def _plan(self, task: str) -> list[Subtask]:
        roster_desc = "\n".join(
            f"- {a.name}: {a.description}" for a in self.workers
        )
        system = (
            LEAD.system + "\n\nYou are planning. Available teammates:\n"
            + roster_desc
        )
        user = (
            f"Goal: {task}\n\n"
            "Break this into 2-4 sequential sub-tasks, each assigned to ONE "
            "teammate by name. Earlier sub-tasks should produce what later ones "
            "need (research before analysis before writing). Return ONLY a JSON "
            'array like: [{"agent":"researcher","task":"..."}, '
            '{"agent":"analyst","task":"..."}]. No prose.'
        )
        try:
            raw = self.complete_fn(system, user)
        except Exception as e:  # planning failed -> default pipeline
            self.on_event("warn", f"planner unavailable ({e}); using default plan")
            return self._default_plan(task)

        data = _coerce_list(raw)
        plan = self._sanitize_plan(data)
        return plan or self._default_plan(task)

    def _sanitize_plan(self, data) -> list[Subtask]:
        if not isinstance(data, list):
            return []
        names = {a.name for a in self.workers}
        plan: list[Subtask] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            agent = str(item.get("agent", "")).strip().lower()
            sub = str(item.get("task", "")).strip()
            if agent not in names or not sub:
                continue
            plan.append(Subtask(agent=agent, task=sub))
            if len(plan) >= self.max_subtasks:
                break
        return plan

    def _default_plan(self, task: str) -> list[Subtask]:
        """Used when the planner can't be parsed. Only includes teammates that
        actually exist in the roster."""
        wanted = [
            ("researcher", f"Gather the key facts and figures needed to address: {task}"),
            ("analyst", f"Analyze the findings and give a clear recommendation for: {task}"),
            ("writer", f"Write the final answer for: {task}"),
        ]
        names = {a.name for a in self.workers}
        plan = [Subtask(a, t) for a, t in wanted if a in names]
        if not plan:  # roster has no known teammates -> let analyst handle it
            first = self.workers[0].name if self.workers else "lead"
            plan = [Subtask(first, task)]
        return plan

    # --- delegation ---
    def _run_agent(self, agent: Agent, subtask: str, goal: str,
                   prior: list[StepOutput]) -> str:
        system = agent.system
        if self.llm_system:
            system = system + "\n\n# Shared context\n" + self.llm_system
        scoped = _ScopedRegistry(self.registry, agent.tools)
        has_tools = bool(scoped.anthropic_schemas())

        prior_ctx = self._format_prior(prior)
        user = f"Overall goal: {goal}\n\nYour sub-task: {subtask}"
        if prior_ctx:
            user += "\n\n# Work already done by the team\n" + prior_ctx
        if agent.defer_without_grounding and self._research_ungrounded(prior):
            self.on_event("enforce",
                          f"{agent.name}: research found no data; instructing to defer")
            user += ("\n\n# IMPORTANT: the research above found no grounded data\n"
                     "Do NOT invent numbers or use proxy estimates from memory. "
                     "State that there is insufficient grounded data to quantify "
                     "this, say what specific data is missing, and recommend the "
                     "sources needed.")
        messages = [{"role": "user", "content": user}]

        used: set[str] = set()

        def on_tool(name, args):
            used.add(name)
            self.on_event("tool", f"{agent.name}: {name}")

        reg = scoped if has_tools else None
        try:
            output = self.run_fn(system, messages, reg, None, on_tool).strip()
        except Exception as e:
            return f"(agent '{agent.name}' failed: {e})"

        # Grounding enforcement: if the agent must use a tool (e.g. researcher ->
        # web_search) but answered without calling it, force one corrective pass.
        req = agent.requires_tool
        if req and reg is not None and req not in used:
            self.on_event("enforce",
                          f"{agent.name}: answered without {req}; requiring a search")
            messages.append({"role": "user", "content": (
                f"You did not call `{req}`. Do not state any number, statistic, or "
                f"source from memory. Call `{req}` now to find real data, then "
                f"answer using only what it returns. If it surfaces nothing useful, "
                f"say so explicitly.")})
            try:
                retry = self.run_fn(system, messages, reg, None, on_tool).strip()
                if retry:
                    output = retry
            except Exception:
                pass  # keep the first answer if the retry errors

        return output

    def _research_ungrounded(self, prior: list[StepOutput]) -> bool:
        """True if a grounding agent (one with requires_tool, i.e. the researcher)
        ran upstream and its output signals it found no real data."""
        research = [s for s in prior
                    if self.roster.get(s.agent)
                    and self.roster[s.agent].requires_tool]
        if not research:
            return False  # no dedicated research step -> don't impose deferral
        text = " ".join(s.output.lower() for s in research)
        return any(m in text for m in _NO_DATA_MARKERS)

    @staticmethod
    def _format_prior(prior: list[StepOutput]) -> str:
        if not prior:
            return ""
        blocks = []
        for s in prior:
            out = s.output.strip()
            if len(out) > _CTX_CHARS:
                out = out[:_CTX_CHARS] + " ...[truncated]"
            blocks.append(f"## {s.title} ({s.agent})\n{out}")
        return "\n\n".join(blocks)

    # --- synthesis ---
    def _synthesize(self, task: str, steps: list[StepOutput]) -> str:
        if not steps:
            return "(the team produced no output)"
        if len(steps) == 1:
            # Nothing to merge; return the single agent's work directly.
            return steps[0].output
        body = self._format_prior(steps)
        system = LEAD.system + ("\n\n# Shared context\n" + self.llm_system
                                if self.llm_system else "")
        user = (
            f"Goal: {task}\n\nYour team has finished. Here is each member's work:\n\n"
            f"{body}\n\nWrite the final answer for Aditya. Merge it into one "
            "coherent response, lead with the answer/recommendation, keep the "
            "numbers, and note any caveat the reviewer raised. Remove or "
            "explicitly hedge any source or figure the fact-checker marked "
            "UNVERIFIED - never present an unverified citation as fact. Do not "
            "mention the team or this process."
        )
        try:
            return self.complete_fn(system, user).strip()
        except Exception as e:
            # Fall back to concatenating the writer's (or last) output.
            for s in reversed(steps):
                if s.agent == "writer":
                    return s.output
            return steps[-1].output + f"\n\n(synthesis step failed: {e})"
