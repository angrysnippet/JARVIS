"""Phase 2 memory smoke test: 20 facts, dedup, conflict, recall."""
from jarvis.config import load_config
from jarvis.memory.store import MemoryStore

cfg = load_config()
m = MemoryStore(cfg.db_path, config=cfg)
print(f"backend={m.embedder.name}  dup={m.dup_sim} "
      f"conflict={m.conflict_sim} recall={m.select_threshold}")

facts = [
    ("Aditya prefers DCF with WACC sensitivity, comparables as cross-check", "framework"),
    ("Use rupees crores for India and USD millions for global figures", "preference"),
    ("Aditya works at Deepak Nitrite Limited in Corporate Strategy and BD", "fact"),
    ("His opportunity screening framework weighs feedstock, capex, market, competition, China exposure", "framework"),
    ("DNL strategic priority is SSA valorization using spent sulphuric acid", "project"),
    ("Metanilic acid is prioritized over BaSO4 and CuSO4 for SSA valorization", "project"),
    ("For energy projects Aditya uses LCOE as the primary metric", "framework"),
    ("Aditya dislikes hedging and fluff; lead with the answer", "preference"),
    ("He has an MBA from IIM Visakhapatnam", "fact"),
    ("Integrated MSc in Chemical Sciences from University of Hyderabad", "fact"),
    ("Career goal is senior strategy or BD roles, Gulf preferred over Europe", "preference"),
    ("Quant learning plan spans 548 days, currently in foundations phase", "project"),
    ("Personal investing focus is specialty chemicals and pharma CRAMS", "preference"),
    ("Porter Five Forces plus value chain is his default industry analysis", "framework"),
    ("For M&A he uses EV/EBITDA with synergy build and a deleveraging path", "framework"),
    ("The broker for the BaSO4 screen customs data was XYZ", "contact"),
    ("Top three detergent makers account for 60 percent of SHMP demand", "fact"),
    ("Volza is his source for India customs import data", "fact"),
    ("Zerodha account is connected for trade execution", "fact"),
    ("Always split market sizing into addressable versus total", "preference"),
]
inserted = sum(1 for c, cat in facts if m.remember(c, category=cat)["status"] == "inserted")
print(f"inserted {inserted}/20")

dup = m.remember(
    "Aditya prefers DCF valuation with WACC sensitivity and comparables as a cross-check",
    category="framework")
print(f"dedup restatement -> {dup['status']} (sim {dup.get('similarity', 0):.2f})")

print("\nrecall checks (top hit per query):")
queries = [
    "DCF valuation and WACC",
    "SSA valorization feedstock",
    "energy project LCOE",
    "market sizing addressable",
    "where did he do his MBA",
    "what units for India figures",
    "tell me about quantum physics",  # expect (none) — not in memory
]
for q in queries:
    r = m.recall(q, top_k=1)
    hit = f"#{r[0]['id']} {r[0]['content'][:40]} (sim {r[0]['_similarity']:.2f})" if r else "(none)"
    print(f"  {q!r:42} -> {hit}")

m.close()
