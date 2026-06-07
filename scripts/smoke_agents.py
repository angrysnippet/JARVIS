"""Smoke test for the agent team (jarvis/agents) with mocked brain + tools.

Run:  PYTHONPATH=. python scripts/smoke_agents.py

Verifies: plan parsing, per-agent tool scoping, sequential delegation with
context hand-off, synthesis, and the default-plan fallback when the planner
returns junk. No network, no Ollama, no API key needed.
"""
from __future__ import annotations

from jarvis.agents.team import AgentTeam, _ScopedRegistry
from jarvis.agents.roster import DEFAULT_TEAM


class FakeRegistry:
    """Minimal stand-in for ToolRegistry: a fixed toolset + recording dispatch."""

    def __init__(self):
        self.calls = []
        self._tools = ["web_search", "web_fetch", "read_file", "list_dir",
                       "write_file", "xlsx_create", "pptx_create"]

    def anthropic_schemas(self):
        return [{"name": n, "description": n, "input_schema": {}} for n in self._tools]

    def dispatch(self, name, args):
        self.calls.append((name, args))
        return f"[{name} ok]"


def test_scoped_registry():
    base = FakeRegistry()
    scoped = _ScopedRegistry(base, ("web_search", "read_file"))
    names = {t["name"] for t in scoped.anthropic_schemas()}
    assert names == {"web_search", "read_file"}, names
    # Allowed passes through:
    assert scoped.dispatch("web_search", {"q": "x"}) == "[web_search ok]"
    # Disallowed is blocked before reaching the base registry:
    blocked = scoped.dispatch("write_file", {"path": "a"})
    assert "not permitted" in blocked, blocked
    assert ("write_file", {"path": "a"}) not in base.calls
    print("PASS scoped registry filters tools")


def make_team(planner_output, registry=None):
    seen = {"runs": [], "completes": []}

    def run_fn(system, messages, reg, on_text, on_tool):
        # Record which agent ran (by a marker in its system prompt) and tools it had.
        user = messages[0]["content"]
        tool_names = [t["name"] for t in reg.anthropic_schemas()] if reg else []
        # Simulate the agent actually calling a tool, so grounding enforcement
        # (researcher must use web_search) is satisfied on the first pass.
        if reg and tool_names and on_tool:
            on_tool(tool_names[0], {})
        seen["runs"].append({"system": system, "user": user, "tools": tool_names})
        # Pretend the agent did its job, referencing prior context length.
        return f"output for: {user.splitlines()[1]}"

    def complete_fn(system, user):
        seen["completes"].append({"system": system, "user": user})
        if "planning" in system.lower() or "JSON array" in user:
            return planner_output
        return "FINAL: merged answer with the numbers."

    team = AgentTeam(
        run_fn=run_fn,
        complete_fn=complete_fn,
        registry=registry or FakeRegistry(),
        llm_system="Aditya is a strategy/BD analyst.",
        on_event=lambda k, m: None,
    )
    return team, seen


def test_happy_path():
    plan = (
        '[{"agent":"researcher","task":"find market size"},'
        ' {"agent":"analyst","task":"assess it"},'
        ' {"agent":"writer","task":"write it up"}]'
    )
    reg = FakeRegistry()
    team, seen = make_team(plan, registry=reg)
    result = team.run("Screen sodium hexametaphosphate")

    assert [s.agent for s in result.plan] == ["researcher", "analyst", "writer"], \
        result.plan
    # After the writer, a citation-check pass runs, then a mandatory reviewer.
    assert [s.agent for s in result.steps] == \
        ["researcher", "analyst", "writer", "fact-checker", "reviewer"], result.steps
    assert result.final.startswith("FINAL:"), result.final
    # 5 agent runs (3 planned + fact-checker + reviewer) + plan + synthesis
    assert len(seen["runs"]) == 5, len(seen["runs"])
    assert len(seen["completes"]) == 2, len(seen["completes"])

    # Tool scoping per agent matches the roster allowlists.
    researcher_tools = set(seen["runs"][0]["tools"])
    assert researcher_tools == {"web_search", "web_fetch", "read_file", "list_dir"}, \
        researcher_tools
    writer_tools = set(seen["runs"][2]["tools"])
    assert writer_tools == {"read_file", "write_file", "xlsx_create", "pptx_create"}, \
        writer_tools
    checker_tools = set(seen["runs"][3]["tools"])
    assert checker_tools == {"web_search", "web_fetch", "read_file"}, checker_tools
    reviewer_tools = set(seen["runs"][4]["tools"])
    assert reviewer_tools == {"read_file", "list_dir"}, reviewer_tools

    # Context hand-off: the analyst's prompt includes the researcher's output.
    analyst_prompt = seen["runs"][1]["user"]
    assert "Work already done by the team" in analyst_prompt, analyst_prompt
    print("PASS happy path: plan -> agents -> citation-check -> reviewer -> synthesis")


def test_always_review_toggle():
    # Planner already ends with reviewer -> no duplicate QA pass added.
    plan = '[{"agent":"researcher","task":"x"},{"agent":"reviewer","task":"qa"}]'
    team, seen = make_team(plan)
    result = team.run("goal")
    assert [s.agent for s in result.steps] == ["researcher", "reviewer"], result.steps
    # always_review=False -> no reviewer appended even if plan lacks one.
    team2, _ = make_team('[{"agent":"researcher","task":"x"}]')
    team2.always_review = False
    result2 = team2.run("goal")
    assert [s.agent for s in result2.steps] == ["researcher"], result2.steps
    print("PASS reviewer not duplicated; always_review toggle respected")


def test_research_grounding_retry():
    # A researcher that ignores web_search on the first pass should be forced to
    # try again; one that uses it should not be retried.
    attempts = {"n": 0}

    def run_fn(system, messages, reg, on_text, on_tool):
        is_research = bool(reg) and any(
            t["name"] == "web_search" for t in reg.anthropic_schemas())
        if not is_research:
            return "ok"
        attempts["n"] += 1
        if attempts["n"] >= 2:  # comply only after the enforcement nudge
            on_tool("web_search", {"query": "market size"})
            return "grounded: 35% (per a real search result)"
        return "ungrounded guess from memory"  # first pass: no tool call

    def complete_fn(system, user):
        if "JSON array" in user:
            return '[{"agent":"researcher","task":"find the market size"}]'
        return "FINAL: merged"

    team = AgentTeam(run_fn=run_fn, complete_fn=complete_fn, registry=FakeRegistry(),
                     on_event=lambda k, m: None)
    team.always_review = False  # isolate the researcher step
    result = team.run("size the market")
    assert attempts["n"] == 2, f"expected one enforced retry, got {attempts['n']}"
    research = [s for s in result.steps if s.agent == "researcher"][0]
    assert "grounded" in research.output, research.output
    print("PASS researcher grounding: web_search enforced with one retry")


def test_analyst_defers_when_research_empty():
    # Researcher reports "not found" -> analyst is told to defer (no proxies).
    # Researcher reports real data -> analyst gets no deferral directive.
    def make(research_output):
        prompts = {}

        def run_fn(system, messages, reg, on_text, on_tool):
            is_research = bool(reg) and any(
                t["name"] == "web_search" for t in reg.anthropic_schemas())
            if is_research and on_tool:
                on_tool("web_search", {"q": "x"})
            agent = ("researcher" if is_research
                     else "analyst" if "analyst" in system.lower() else "other")
            prompts[agent] = messages[0]["content"]
            return research_output if is_research else "analysis text"

        def complete_fn(system, user):
            if "JSON array" in user:
                return ('[{"agent":"researcher","task":"find size"},'
                        ' {"agent":"analyst","task":"quantify"}]')
            return "FINAL"

        team = AgentTeam(run_fn=run_fn, complete_fn=complete_fn,
                         registry=FakeRegistry(), on_event=lambda k, m: None)
        team.always_review = False
        team.run("size the market")
        return prompts

    empty = make("The market size was not found in any credible report.")
    assert "insufficient grounded data" in empty["analyst"], empty["analyst"]

    grounded = make("Global market is $649M (2023) per a real search result.")
    assert "insufficient grounded data" not in grounded["analyst"], grounded["analyst"]
    print("PASS analyst defers on empty research, quantifies on grounded research")


def test_citation_check_after_writer():
    # A writer step triggers a fact-checker pass (with web tools); no writer -> none.
    team, seen = make_team('[{"agent":"writer","task":"draft it"}]')
    result = team.run("goal")
    assert [s.agent for s in result.steps] == \
        ["writer", "fact-checker", "reviewer"], result.steps
    fc = [r for r in seen["runs"] if "fact-checker" in r["system"].lower()]
    assert fc and set(fc[0]["tools"]) == {"web_search", "web_fetch", "read_file"}, fc

    team2, _ = make_team('[{"agent":"analyst","task":"think"}]')
    result2 = team2.run("goal")
    assert "fact-checker" not in [s.agent for s in result2.steps], result2.steps
    print("PASS citation-check runs after writer, skipped without writer")


def test_default_plan_fallback():
    # Planner returns junk -> team falls back to researcher/analyst/writer.
    team, seen = make_team("sorry, I can't do JSON today")
    result = team.run("do a thing")
    assert [s.agent for s in result.plan] == ["researcher", "analyst", "writer"], \
        result.plan
    assert result.final.startswith("FINAL:")
    print("PASS default-plan fallback when planner output is unparseable")


def test_app_wiring_imports():
    # The app must import and expose run_team without constructing a brain.
    import inspect
    from jarvis.app import Jarvis
    assert hasattr(Jarvis, "run_team"), "Jarvis.run_team missing"
    assert hasattr(Jarvis, "_agent_run"), "Jarvis._agent_run missing"
    sig = inspect.signature(Jarvis.run_team)
    assert "task" in sig.parameters
    # Roster sanity: lead has no tools, every worker references real tool names.
    valid = {"web_search", "web_fetch", "read_file", "list_dir",
             "write_file", "xlsx_create", "pptx_create"}
    for a in DEFAULT_TEAM:
        if a.tools:
            assert set(a.tools) <= valid, (a.name, a.tools)
        # A required tool must be one the agent is actually allowed to use.
        if a.requires_tool:
            assert a.tools and a.requires_tool in a.tools, (a.name, a.requires_tool)
    print("PASS app wiring + roster tool names valid")


if __name__ == "__main__":
    test_scoped_registry()
    test_happy_path()
    test_always_review_toggle()
    test_research_grounding_retry()
    test_analyst_defers_when_research_empty()
    test_citation_check_after_writer()
    test_default_plan_fallback()
    test_app_wiring_imports()
    print("\nAll agent-team smoke tests passed.")
