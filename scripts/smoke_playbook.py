"""Phase 4 playbook smoke test — runs the engine end-to-end with MOCK brain and
MOCK tools (no API key / network needed), proving matcher + variable resolution
+ state machine + expected_output structuring + failure handling + artifacts.
"""
import json

from jarvis.config import load_config
from jarvis.memory.embeddings import HashingEmbeddings
from jarvis.playbooks.executor import PlaybookExecutor
from jarvis.playbooks.loader import load_playbooks
from jarvis.playbooks.matcher import PlaybookMatcher

cfg = load_config()
pbs = load_playbooks(cfg.playbooks_dir)

# --- 1. matcher: trigger phrase -> playbook + entity extraction ---
matcher = PlaybookMatcher(pbs, HashingEmbeddings())
for q in [
    "Jarvis, screen sodium hexametaphosphate opportunity",
    "is barium sulphate a good opportunity",
    "evaluate metanilic acid for DNL please",
    "what's the weather today",  # should NOT match
]:
    m = matcher.match(q)
    if m:
        print(f"MATCH  {q!r}\n       -> {m.playbook.name} {m.entities} "
              f"({m.method}, {m.confidence:.2f})")
    else:
        print(f"NO-MATCH {q!r}")

print("\n--- 2. end-to-end execution with mocks ---")


# Mock tools: a registry exposing dispatch(name, args) -> str
class MockRegistry:
    def __init__(self):
        self.writes = {}

    def dispatch(self, name, args):
        if name == "web_search":
            return f"(mock results for: {args.get('query')})"
        if name == "write_file":
            self.writes[args["path"]] = args["content"]
            return f"Wrote {len(args['content'])} chars to {args['path']}"
        return f"ERROR: unknown tool {name}"


# Mock brain: returns JSON for structuring/expected_output, prose otherwise.
def mock_brain(system, user):
    if "JSON object with exactly these keys" in user or "produce a JSON object" in user:
        # Find the key list and fabricate plausible values.
        keys = []
        for token in ("global_market_size_usd", "india_market_size_inr_cr",
                      "top_applications", "indian_players", "market_structure_notes",
                      "china_capacity_notes", "regulatory_risk_flags",
                      "process_route", "capex_intensity_qualitative",
                      "tech_maturity_note", "flags", "recommendation",
                      "rationale_points", "key_risks", "next_actions"):
            if token in user:
                keys.append(token)
        out = {k: f"<{k}>" for k in keys}
        if "recommendation" in out:
            out["recommendation"] = "GO with caveats"
        return json.dumps(out)
    return "Plain analysis text."


reg = MockRegistry()
ex = PlaybookExecutor(
    brain_complete=mock_brain,
    registry=reg,
    memory_recall=lambda tag: [f"memory for {tag}"],
    on_progress=lambda m: print("  >", m),
    llm_system="You are Jarvis.",
    retry_wait=0,
)
pb = pbs["chemical_opportunity_screen"]
result = ex.execute(pb, {"chemical_name": "sodium hexametaphosphate"})

print("\nsuccess:", result.success)
print("summary:", result.spoken_summary.strip())
print("artifacts:", result.artifacts)
print("steps:")
for sr in result.step_results:
    flag = "skip" if sr.skipped else ("ok" if sr.success else "FAIL")
    print(f"  [{flag}] {sr.step_id} {sr.name} -> keys={list(sr.output.keys())}")

# Show the generated report has resolved variables (no leftover {refs})
report = next(iter(reg.writes.values()))
leftover = "{" in report
print("\nreport variables fully resolved:", not leftover)
print("--- report preview ---")
print("\n".join(report.splitlines()[:12]))
