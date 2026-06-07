"""Phase 6 agentic smoke test — runs the chemical_opportunity_screen playbook
with the REAL tool registry (real xlsx/pptx/file tools) and a MOCK brain, then
confirms it produced an openable Excel workbook and PowerPoint deck. No API key
or network needed (web_search degrades to an 'unavailable' note).
"""
import json

from jarvis.config import load_config
from jarvis.playbooks.executor import PlaybookExecutor
from jarvis.playbooks.loader import load_playbooks
from jarvis.tools.audit import AuditLog
from jarvis.tools.filesystem import FileSystemTool
from jarvis.tools.registry import ToolRegistry
from jarvis.tools.web import WebTool

KNOWN_KEYS = ("global_market_size_usd", "india_market_size_inr_cr",
              "top_applications", "indian_players", "market_structure_notes",
              "china_capacity_notes", "regulatory_risk_flags", "process_route",
              "capex_intensity_qualitative", "tech_maturity_note", "flags",
              "recommendation", "rationale_points", "key_risks", "next_actions")


def mock_brain(system, user):
    if "JSON object with exactly these keys" in user or "produce a JSON object" in user:
        out = {k: f"<{k}>" for k in KNOWN_KEYS if k in user}
        if "recommendation" in out:
            out["recommendation"] = "GO with caveats"
        return json.dumps(out)
    return "Plain analysis."


def main():
    cfg = load_config()
    pbs = load_playbooks(cfg.playbooks_dir)
    pb = pbs["chemical_opportunity_screen"]

    fs = FileSystemTool(cfg.workspace_dir)
    web = WebTool()  # no Tavily key -> returns 'unavailable' note (not ERROR)
    audit = AuditLog(cfg.audit_log_path, "smoke_agentic")
    registry = ToolRegistry(fs, web, audit, confirm_fn=lambda n, a: True,
                            mode="personal")

    print("tools available:", [t["name"] for t in registry.anthropic_schemas()])

    ex = PlaybookExecutor(brain_complete=mock_brain, registry=registry,
                          on_progress=lambda m: print("  >", m), retry_wait=0)
    result = ex.execute(pb, {"chemical_name": "test_chemical"})

    print("\nsuccess:", result.success)
    print("artifacts:", result.artifacts)

    ws = cfg.workspace_dir
    xlsx_path = ws / "outputs" / "test_chemical_model.xlsx"
    pptx_path = ws / "outputs" / "test_chemical_deck.pptx"

    # Verify the Excel workbook opens and has the expected sheets/values.
    import openpyxl
    wb = openpyxl.load_workbook(xlsx_path)
    print("\nXLSX sheets:", wb.sheetnames)
    print("  Summary!B2 (recommendation):", wb["Summary"]["B2"].value)
    assert wb.sheetnames == ["Summary", "Market", "Assumptions"]
    assert wb["Summary"]["B2"].value == "GO with caveats"

    # Verify the PowerPoint opens and has slides.
    import pptx
    prs = pptx.Presentation(pptx_path)
    titles = [s.shapes.title.text for s in prs.slides if s.shapes.title]
    print("PPTX slides:", len(prs.slides._sldIdLst), "| titles:", titles[:3], "...")
    assert len(prs.slides._sldIdLst) == 7  # title + 6 content slides

    print("\nREAL XLSX + PPTX PRODUCED AND VERIFIED")


if __name__ == "__main__":
    main()
