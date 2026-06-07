"""Stage 1 of the fine-tuning pipeline: build the training dataset.

Runs on the Jarvis runtime (Python 3.14, no GPU). Produces a chat-format JSONL
file that Stage 3 (train.py, in the 3.11 ML venv) consumes.

Two sources of examples:
  1. REAL export  - genuine (question -> styled answer) pairs from past team
     transcripts. Small and partly off-persona, but real.
  2. SYNTHETIC    - distillation. The strong model we already run (qwen3:8b, the
     "teacher") is given the full profile + format spec and asked to produce an
     ideal mentor-style answer to each seed instruction. The small "student"
     model later learns to reproduce that style from a SHORT prompt.

Design choice that matters: every training example uses a *short* system prompt.
The rich persona/format lives only in the teacher's generation prompt, never in
the student's training system prompt -- that's the whole point of distillation:
move the style into the weights so a short prompt suffices at inference.

Facts from memory.db are intentionally NOT turned into training pairs by default:
facts are knowledge and belong in the RAG/memory layer, which stays current.
Baking them into weights would freeze them and invite hallucination. (`--include-facts`
exists only so you can see why it's a weaker idea.)
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
from pathlib import Path

from jarvis.config import load_config

# The SHORT system prompt the STUDENT trains against. Style must come from the
# assistant turns (the weights), not from a long prompt here.
STUDENT_SYSTEM = (
    "You are Jarvis, Aditya Kumar's personal AI assistant. "
    "Answer directly in his mentor style: no fluff, structured, evidence over authority."
)

# The teacher's format contract -- the shape we want distilled into the student.
MENTOR_FORMAT = (
    "Aditya is an IIT Roorkee engineer heading into quantitative finance and AI "
    "systems engineering: a systems-thinker and builder who wants mentorship, not "
    "motivation. Answer in his preferred shape when the question warrants depth:\n"
    "  1. Situation analysis\n  2. Trade-offs\n  3. Risks\n  4. Recommendation\n  5. Next steps\n"
    "Be direct, lead with the answer, quantify when you can, flag uncertainty, and "
    "push back on weak premises. For trivial questions, answer in 1-2 sentences -- "
    "don't force the structure."
)

# Seed instructions for synthesis, spanning Aditya's real domains. Add your own
# with --seeds <file.txt> (one instruction per line).
DEFAULT_SEEDS = [
    "How should I sequence learning C++ and probability for quant research?",
    "Is building a local AI agent stack worth the time vs. just using a hosted API?",
    "I want to redesign hiring to remove resume bias. Where do I start?",
    "Should I prioritize a quant internship or shipping a startup MVP this year?",
    "Explain WACC and when the assumptions break.",
    "How do I evaluate whether a fine-tuned model actually beats the base model?",
    "What's a realistic 3-month plan to get into market-microstructure research?",
    "Critique using GST-automation as my first startup. What's the real moat?",
    "When does fine-tuning beat RAG for a personal assistant?",
    "How do I think about overfitting on a tiny personal dataset?",
    "What math should I be fluent in before reading quant research papers?",
    "Design an evaluation harness for an agentic coding assistant.",
    "Is it smarter to specialize in quant dev or quant research given my background?",
    "How would you structure a portfolio project to signal quant + AI systems depth?",
    "What are the failure modes of multi-agent LLM systems and how do I test for them?",
]


def _strip_think(text: str) -> str:
    """qwen3 emits <think>...</think> reasoning; keep only the final answer."""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()


def export_transcripts(outputs_dir: Path) -> list[dict]:
    """Real (question -> final answer) pairs from saved team transcripts."""
    examples: list[dict] = []
    for path in sorted(outputs_dir.glob("team_*.md")):
        text = path.read_text(encoding="utf-8", errors="replace")
        m = re.match(r"#\s*Team answer:\s*(.+)", text)
        if not m:
            continue
        question = m.group(1).strip()
        # Final answer = everything after the title up to the work log / divider.
        body = text[m.end():]
        body = re.split(r"\n##\s+How the team worked|\n---\s*\n", body)[0]
        body = re.sub(r"<flag>.*?</flag>", "", body, flags=re.DOTALL).strip()
        if question and len(body) > 40:
            examples.append(_pair(question, body))
    return examples


def export_facts(db_path: Path) -> list[dict]:
    """Naive facts -> pairs. Off by default; see module docstring for why it's weak."""
    if not db_path.exists():
        return []
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "SELECT content, category FROM facts WHERE COALESCE(archived,0)=0"
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    finally:
        con.close()
    out = []
    for r in rows:
        cat = (r["category"] or "this").strip()
        out.append(_pair(f"What's my stance on {cat}?", r["content"].strip()))
    return out


def synthesize(seeds: list[str], cfg, limit: int, verbose: bool) -> list[dict]:
    """Teacher-distilled pairs: strong model answers each seed in mentor style."""
    from jarvis.brain.local_llm import LocalBrain

    endpoint = cfg.get("brain", "local", "endpoint",
                       default="http://localhost:11434/api/chat")
    model = cfg.get("brain", "local", "model", default="qwen3:8b")
    teacher = LocalBrain(endpoint=endpoint, model=model, timeout=300)
    if not teacher.has_model():
        raise RuntimeError(
            f"Teacher model '{model}' not available at {endpoint}. "
            "Start Ollama and `ollama pull` it, or run with --real-only."
        )

    teacher_system = (
        "You are an expert mentor writing a model answer that will be used to teach "
        "a smaller model. " + MENTOR_FORMAT + "\nWrite ONLY the answer itself -- no "
        "preamble, no meta commentary, no mention of being an AI."
    )
    examples: list[dict] = []
    for i, seed in enumerate(seeds[:limit], 1):
        if verbose:
            print(f"  [{i}/{min(limit, len(seeds))}] teaching: {seed[:60]}...")
        answer = _strip_think(teacher.complete(teacher_system, seed))
        if len(answer) > 40:
            examples.append(_pair(seed, answer))
    return examples


def _pair(user: str, assistant: str) -> dict:
    """One chat-format training row (the format Unsloth/most trainers expect)."""
    return {"messages": [
        {"role": "system", "content": STUDENT_SYSTEM},
        {"role": "user", "content": user},
        {"role": "assistant", "content": assistant},
    ]}


def write_jsonl(rows: list[dict], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def build(args) -> int:
    cfg = load_config()
    data_dir = Path(cfg.get("data_dir", default="data"))
    outputs_dir = data_dir / "workspace" / "outputs"
    db_path = data_dir / "memory.db"

    rows: list[dict] = []
    real = export_transcripts(outputs_dir)
    rows += real
    print(f"real: {len(real)} transcript pair(s)")

    if args.include_facts:
        facts = export_facts(db_path)
        rows += facts
        print(f"real: {len(facts)} fact pair(s) (note: RAG is usually better for these)")

    if not args.real_only and args.synthesize > 0:
        seeds = DEFAULT_SEEDS
        if args.seeds:
            seeds = [l.strip() for l in Path(args.seeds).read_text(
                encoding="utf-8").splitlines() if l.strip()]
        print(f"synthesizing {min(args.synthesize, len(seeds))} teacher-distilled pair(s)...")
        rows += synthesize(seeds, cfg, args.synthesize, verbose=True)

    print(f"\ntotal examples: {len(rows)}")
    if args.dry_run:
        for row in rows[:3]:
            print("\n--- sample ---")
            print("USER:", row["messages"][1]["content"][:120])
            print("ASSISTANT:", row["messages"][2]["content"][:240], "...")
        print("\n(dry run -- nothing written)")
        return 0

    if not rows:
        print("No examples produced. Run Ollama and use --synthesize, or add transcripts.")
        return 1

    out = Path(args.out)
    write_jsonl(rows, out)
    print(f"wrote {len(rows)} examples -> {out}")
    print("next: Stage 2 (set up the .venv-ft training environment), then train.py")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Build the Jarvis fine-tuning dataset (Stage 1).")
    p.add_argument("--out", default="data/finetune/dataset.jsonl",
                   help="output JSONL path")
    p.add_argument("--synthesize", type=int, default=0, metavar="N",
                   help="generate N teacher-distilled examples (needs Ollama)")
    p.add_argument("--seeds", help="text file of seed instructions, one per line")
    p.add_argument("--real-only", action="store_true",
                   help="export only existing data; skip synthesis (no model needed)")
    p.add_argument("--include-facts", action="store_true",
                   help="also turn memory facts into pairs (weaker; see docstring)")
    p.add_argument("--dry-run", action="store_true",
                   help="show what would be built without writing")
    return build(p.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
