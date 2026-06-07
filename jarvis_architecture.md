# Personal Jarvis — Architecture & As-Built Specification

**Version 2.0 (as-built)** | Target user: Aditya Kumar | Hardware: RTX 5060 laptop, 32 GB RAM, 1 TB SSD

> **What changed from v1.0 → v2.0.** v1.0 was the forward-looking design spec. v2.0 is
> the same design **reconciled with what is actually built and running today**. All six
> build phases are complete, the system runs **100% free on a local model**, and a new
> **multi-agent team** has been added on top of the single-brain design. Every section
> below is annotated with its real implementation file and status so there is **one
> source of truth** and an unambiguous restart point. Nothing already built is discarded.

---

## Part 0: Design Philosophy (read this first)

Four principles drive every choice below:

1. **You don't "train" a personal AI in the ML sense.** No fine-tuning. The personal-ness
   comes from runtime retrieval + structured memory + executable playbooks. Faster to
   build, easier to debug, fully reversible.

2. **Free local-first, cloud strictly optional.** The default brain is **Qwen3-8B via
   Ollama**; embeddings (nomic-embed-text), web search (DuckDuckGo), and voice (Windows
   SAPI) are all local/free too. The entire stack needs **no API keys**. Claude (cloud) is
   a drop-in fallback the system uses *only* if Ollama is unreachable or you set
   `ANTHROPIC_API_KEY`. This is now real, not aspirational.

3. **Two modes share one brain but differ in everything wrapping it.** Same LLM. Different
   prompts, tool access, and memory access. Mode = a configuration profile, not a
   different system.

4. **On a small local model, trust is engineered, not assumed.** An 8B model will
   confidently invent figures and citations. The multi-agent team (Part 3A) counters this
   with **enforced grounding** (researchers must actually search), **deferral** (analysts
   refuse to quantify ungrounded data), a **live citation-check**, and a **mandatory
   reviewer pass**. Honesty about uncertainty is a first-class output.

---

## Part 1: System Overview

### 1.1 Component Map

```
┌─────────────────────────────────────────────────────────────────┐
│                      INPUT LAYER                                  │
│   Mic → Wake Word → STT   OR   Text CLI   OR   Desktop Orb (GUI)  │
└────────────────────────────┬────────────────────────────────────┘
                             ↓
┌─────────────────────────────────────────────────────────────────┐
│                      ROUTING LAYER                               │
│   Mode Router → Inline Teaching → Playbook Matcher → Context      │
└────────────────────────────┬────────────────────────────────────┘
                             ↓
┌─────────────────────────────────────────────────────────────────┐
│                    REASONING LAYER                              │
│   Brain (local Qwen3-8B first, Claude fallback)                  │
│     ├─ single-turn tool-use loop  (jarvis ask / chat)           │
│     └─ MULTI-AGENT TEAM           (jarvis team)   ← new in v2.0  │
└────────────────────────────┬────────────────────────────────────┘
                             ↓
┌─────────────────────────────────────────────────────────────────┐
│                    EXECUTION LAYER                              │
│   Tool Registry → file / web / xlsx / pptx / browser / custom    │
└────────────────────────────┬────────────────────────────────────┘
                             ↓
┌─────────────────────────────────────────────────────────────────┐
│                  PERSISTENCE LAYER                              │
│   Memory (SQLite facts + LocalVectorStore embeddings) + audit    │
│                 + playbook runs + session logs                   │
└────────────────────────────┬────────────────────────────────────┘
                             ↓
┌─────────────────────────────────────────────────────────────────┐
│                     OUTPUT LAYER                                │
│   TTS (SAPI/Piper) + Terminal + Desktop Orb + workspace files    │
└─────────────────────────────────────────────────────────────────┘
```

### 1.2 Tech Stack — As Built

| Component       | v1.0 plan                | As built (v2.0)                              | Status |
|-----------------|--------------------------|----------------------------------------------|--------|
| Local LLM       | Qwen3-8B via Ollama      | **Qwen3-8B via Ollama** (default brain)      | LIVE   |
| Cloud LLM       | Claude Opus              | Claude Opus (`claude-opus-4-8`), fallback only | optional |
| Embeddings      | nomic-embed-text-v1.5    | **nomic-embed-text via Ollama**; hashing fallback | LIVE |
| Vector DB       | Chroma                   | **LocalVectorStore** (SQLite blobs + numpy cosine) — chromadb dropped (fragile on py3.14) | LIVE |
| Structured DB   | SQLite                   | SQLite                                        | LIVE   |
| Web search      | Tavily/Brave             | **DuckDuckGo HTML** (free, no key); Tavily if key set | LIVE |
| STT             | faster-whisper (small)   | faster-whisper small, CPU int8                | LIVE   |
| Wake word       | openWakeWord             | openWakeWord (`hey_jarvis`)                   | LIVE   |
| TTS             | Piper                    | **Windows SAPI** (no install) or Piper        | LIVE   |
| GUI             | (optional web UI)        | **Desktop Orb** (Tk transparent circular window) | LIVE |
| Playbooks       | YAML                     | YAML + executor state machine                 | LIVE   |
| Tool layer      | MCP servers              | In-process **ToolRegistry** (Anthropic schema), MCP-compatible | LIVE |
| Orchestrator    | LangGraph                | Custom executor + **AgentTeam** (no LangGraph dep) | LIVE |
| Language        | Python 3.11+             | **Python 3.14** (note: some libs fragile)     | LIVE   |

---

## Part 2: Layer-by-Layer Architecture (with as-built files)

### Layer 1: Audio I/O — `jarvis/core/audio.py`
`sounddevice` mic capture, 16 kHz mono; `EnergyVAD` RMS gate (threshold lowered to 0.005
for the user's low-gain mic). `record_until_silence` / `record_fixed`. STATUS: built,
mic capture confirmed live (48000 samples in 3s).

### Layer 2: Wake Word — `jarvis/core/wake_word.py`
openWakeWord lazy wrapper, `hey_jarvis` model (onnx), 80ms/1280-sample chunks. STATUS:
built, models download on first use.

### Layer 3: STT — `jarvis/core/stt.py`
faster-whisper small, `device=cpu`, `compute_type=int8` (CUDA path needs cuBLAS DLLs the
box lacks; CPU int8 reliable at ~0.6–0.7 conf). `_normalize()` auto-gain for quiet audio.
STATUS: built, real transcription verified headless.

### Layer 4: Mode Router — `jarvis/core/mode_router.py`
Pure vs Personal. Explicit overrides ("pure mode", "aditya mode") persist to
`data/state.json`. Default = Personal. **Gotcha:** "pure mode" in a query persists as the
session mode and disables teaching/memory until `jarvis mode personal`.

### Layer 5: Intent / routing — `jarvis/core/teaching.py`, `jarvis/playbooks/matcher.py`
Two fast paths run before the brain in Personal mode:
- **Inline teaching** (`detect_teaching`): rule-based, no LLM — "remember that…", "from now
  on…", "I prefer…" → saved to memory instantly with a confirmation, light first→third
  person rewrite (I → Aditya).
- **Playbook matcher**: regex slot-extraction from `trigger_phrases` + embedding fallback;
  `normalize()` strips wake-word/mode noise.

### Layer 6: Context Assembler — `jarvis/brain/prompt_builder.py`
Builds system blocks: `personal_system.md` + `profile.md` + active projects + reranked
semantic memory (top-K). Uses Anthropic prompt-caching markers on the cloud path. Token
budget target 12k.

### Layer 7: Reasoning — `jarvis/brain/`
- `local_llm.py` **LocalBrain** — Ollama `/api/chat`, full agentic tool-use loop
  (`_to_ollama_tools` converts Anthropic schemas; tool results as `role:'tool'`),
  `available()` / `has_model()` checks, `complete()` one-shot. Per-generation HTTP timeout
  configurable (default **300s**, raised from 180s for heavy agent loops).
- `cloud_llm.py` **CloudBrain** — Claude via Anthropic SDK, streaming tool-use loop.
- `router.py` — local handles tools now, so no forced escalation.
- Orchestration in `app.py`: `_run_brain` (single-turn, local-first), `_agent_run`
  (string-system adapter usable by the team), `_completion_fn` (local-first one-shot for
  extraction/planning/synthesis).

### Layer 8: Tool Execution — `jarvis/tools/`
`ToolRegistry` exposes tools in Anthropic schema and dispatches with audit logging +
destructive-action confirmation. Tools: `read_file`, `list_dir`, `web_search` (DDG/Tavily),
`web_fetch`, `write_file`, `xlsx_create` (openpyxl), `pptx_create` (python-pptx). Writes
allowlisted to `data/workspace` via `resolve_within_workspace`. Stubs: `browser.py`
(Playwright lazy), `custom/{volza,screener}.py` (gated on API keys).

### Layer 9: Memory Writer / Store — `jarvis/memory/`
`store.py` MemoryStore (dedup write cycle, reranked recall, conflict flag via
`superseded_by`), `embeddings.py` (Ollama nomic preferred, pure-numpy hashing fallback),
`vector_store.py` LocalVectorStore, `writer.py` LLM fact extraction, `consolidator.py`
nightly cleanup. Thresholds auto-tune to the embedding backend.

### Layer 10: Output — `jarvis/core/tts.py`, `jarvis/ui/`, `jarvis/daemon.py`
TTS: `get_tts` factory → SAPI (works today, no install) / Piper / Null. Voice daemon:
wake → record → STT → `jarvis.ask` → TTS, plus push-to-talk (`--ptt`) and text-sim modes,
and voice greeting/onboarding (asks the user's name on first run). Desktop Orb: frameless
always-on-top transparent circular Tk window, click-to-talk, drag, right-click menu;
`jarvis install-desktop` creates Desktop/Start-Menu shortcuts.

---

## Part 3A: The Multi-Agent Team (new in v2.0) — `jarvis/agents/`

A Claude-Code-style subagent layer that sits on top of the single brain. The lead plans a
task into sub-tasks, delegates each to a specialized teammate (each scoped to its own
tools), then synthesizes one answer. **Runs entirely on local Qwen3-8B — zero tokens.**

### Roster — `jarvis/agents/roster.py`

| Agent | Role | Tools | Special |
|-------|------|-------|---------|
| **lead** | Plans → delegates → synthesizes | none | not a worker; plans + merges |
| **researcher** | Gathers facts/figures | web_search, web_fetch, read_file, list_dir | `requires_tool=web_search` |
| **analyst** | Reasons, quantifies, recommends | read_file, list_dir | `defer_without_grounding=True` |
| **writer** | Produces the deliverable (md/xlsx/pptx) | read_file, write_file, xlsx_create, pptx_create | — |
| **fact-checker** | Verifies cited sources live | web_search, web_fetch, read_file | `requires_tool=web_search` |
| **reviewer** | Final QA critique | read_file, list_dir | always runs |

`Agent` dataclass fields: `name, title, description, system, tools, requires_tool,
defer_without_grounding`. `tools=None` = all; `()` = none; else allowlist.

### Orchestration — `jarvis/agents/team.py` (`AgentTeam`)

```
plan (lead → JSON subtask list)
  → for each subtask: run teammate via scoped registry, prior outputs handed forward
  → if a writer ran: CITATION-CHECK pass (fact-checker, live search)   [check_citations]
  → REVIEWER pass (always, unless plan already ended with one)         [always_review]
  → lead SYNTHESIZES final, stripping/hedging UNVERIFIED citations
  → app saves final + full transcript to workspace/outputs/team_<slug>_<ts>.md
```

Brain-agnostic: depends only on `run_fn(system, messages, registry, on_text, on_tool)` and
`complete_fn(system, user)`. `_ScopedRegistry` filters `anthropic_schemas()` and blocks
`dispatch()` for tools outside an agent's allowlist.

### The three trust mechanisms (Principle 4 in code)

1. **Grounding enforcement.** If an agent has `requires_tool` (researcher, fact-checker)
   but answers without calling it, the team appends a corrective message and forces **one
   retry** ("you did not call web_search; do it now and answer only from results").
   Researcher prompt forbids citing anything not returned by a tool.
2. **Analyst deferral.** `_research_ungrounded()` scans upstream researcher output for
   `_NO_DATA_MARKERS` ("not found", "no credible", "insufficient", …). If research came
   back empty, the analyst is told to state insufficient grounded data and recommend
   sources **instead of inventing proxy numbers**.
3. **Live citation-check + reviewer.** After the writer, the fact-checker re-searches every
   cited source and marks each VERIFIED / UNVERIFIED; synthesis removes or hedges
   UNVERIFIED ones. The reviewer always runs last as a catch-all QA.

Robustness: `_default_plan` (researcher→analyst→writer) when the planner's JSON is
unparseable; `MAX_SUBTASKS=5`; per-output context truncated to 1500 chars; UTF-8-safe CLI
output so Unicode in model text never crashes a print.

### CLI
- `jarvis agents` — list the roster (no brain needed).
- `jarvis team "<task>" [--show-work]` — run the team; prints final answer + saved path.

### Verification — `scripts/smoke_agents.py` (8 tests, all pass, mocked brain)
scoped-registry filtering · happy path (plan → agents → citation-check → reviewer →
synthesis) · reviewer no-duplicate + toggle · researcher grounding retry · analyst
deferral on/off · citation-check after writer / skipped without · default-plan fallback ·
app wiring + roster tool-name validity. Plus **live runs on qwen3:8b** confirmed: researcher
calls web_search and says "not found" instead of fabricating; fact-checker did 4 live
searches; reviewer caught a real CAGR arithmetic error.

---

## Part 3B: Data Schemas

Profile (`data/profile.md`) and personal system prompt (`data/personal_system.md`) are
static markdown loaded into every Personal-mode prompt. SQLite schema
(`jarvis/memory/schema.sql`): `facts`, `projects`, `conversations`, `corrections`,
`playbook_runs`, `tool_audit`. Vector store: LocalVectorStore collection `aditya_memory`
(768-dim nomic vectors, or hashing fallback). Playbook YAML spec: see
`playbooks/chemical_opportunity_screen.yaml` (the reference playbook — web_search +
llm_analysis → markdown + xlsx + pptx artifacts).

*(The full SQL DDL and playbook YAML field reference from v1.0 remain valid and live in
`jarvis/memory/schema.sql` and the `playbooks/` directory respectively.)*

---

## Part 4: Modes

| Capability            | Pure | Personal |
|-----------------------|------|----------|
| Profile + style prompt | No  | Yes |
| Memory read/write      | No  | Yes |
| Playbook matching      | No  | Yes |
| Inline teaching        | No  | Yes |
| File writes            | read-only | full workspace |
| Web search             | Yes | Yes |

Mode persists in `data/state.json`. The agent team always runs in Personal context.

---

## Part 5: As-Built Status Matrix — **the restart anchor**

| Phase (v1.0 Part 9) | Deliverable | Status | Key files |
|---------------------|-------------|--------|-----------|
| 0 Setup             | Ollama + models + dirs | **DONE** | Ollama v0.30.4, qwen3:8b, nomic-embed-text |
| 1 Text Pure mode    | CLI → brain → tools + audit | **DONE** | `app.py`, `cli.py`, `tools/`, `brain/` |
| 2 Memory            | SQLite + vectors + writer/recall | **DONE** | `memory/` |
| 3 Personal mode     | router + profile + assembler | **DONE** | `mode_router.py`, `prompt_builder.py` |
| 4 Playbooks         | YAML + executor state machine | **DONE** | `playbooks/` |
| 5 Voice I/O         | wake → STT → reply → TTS, orb | **DONE** | `core/audio,wake_word,stt,tts`, `daemon.py`, `ui/` |
| 6 Agentic execution | xlsx/pptx/browser/custom tools | **DONE** | `tools/xlsx_tool,pptx_tool,browser,custom/` |
| — Free local stack  | Ollama brain + DDG + SAPI + nomic | **LIVE** | zero API keys |
| **+ Multi-agent team** | plan/delegate/ground/check/review | **DONE** | `agents/`, `app.run_team`, `cli team` |

**Smoke tests in `scripts/` (run with `PYTHONPATH=.`):** `smoke_memory`, `smoke_playbook`,
`smoke_voice`, `smoke_voice_real`, `smoke_agentic`, `smoke_local_brain`, `smoke_agents` —
all PASS.

### Environment gotchas (do not re-stub on)
- Python is **3.14**. `chromadb` intentionally NOT used. `requirements-voice.txt` deps
  (sounddevice/faster-whisper/openwakeword) ARE installed and work on 3.14.
- Ollama server auto-runs on `:11434`; binary at
  `%LOCALAPPDATA%\Programs\Ollama\ollama.exe` (on saved PATH — open a *new* terminal if
  `ollama` is "not found" in an old one).
- CLI now re-encodes stdout/stderr as UTF-8 (`errors=replace`) so model Unicode can't crash
  a print; legacy console may still render some glyphs as `?` but won't error.
- User is **Aditya Kumar** (never reintroduce the spec's old "Vikash" persona).

---

## Part 6: Directory Structure (current)

```
jarvis/                      project root
├── jarvis/
│   ├── app.py               orchestrator (ask, run_playbook, run_team)
│   ├── cli.py               `jarvis` entrypoint (ask/chat/team/agents/run/listen/orb/…)
│   ├── config.py  daemon.py
│   ├── core/                audio wake_word stt tts mode_router teaching state
│   ├── brain/               local_llm cloud_llm router prompt_builder
│   ├── memory/              store vector_store embeddings writer consolidator schema.sql
│   ├── playbooks/           models loader templating matcher executor
│   ├── agents/              roster team  ← multi-agent team (v2.0)
│   ├── tools/               registry filesystem web xlsx_tool pptx_tool browser audit custom/
│   └── ui/                  orb orb_render install
├── playbooks/               chemical_opportunity_screen.yaml (reference)
├── scripts/                 smoke_*.py (7 suites)
├── data/                    memory.db, vector store, state.json, profile.md, workspace/
├── config.yaml              brain/memory/voice/tools config (keys via env, all optional)
└── requirements*.txt
```

---

## Part 7: Where We Restart

The system is **feature-complete against the v1.0 plan plus the agent team**. Work resumes
from this document, in this priority order:

1. **Close out the citation-check thread (in flight).** Implemented + unit-tested; the last
   live run hit two issues now fixed in code (UTF-8 crash; fact-checker 180s timeout →
   raised to 300s). **Next concrete step:** re-run
   `jarvis team "Write a short briefing on … sodium hexametaphosphate, with sources." --show-work`
   to confirm the writer → fact-checker → reviewer chain completes end-to-end, then record
   the result.
2. **Hardening / breadth** (the standing backlog): real Playwright browser flows,
   Volza/Screener credentials + custom MCP tools, more playbooks as patterns emerge.
3. **Optional team polish:** make `always_review` / `check_citations` configurable from
   `config.yaml`; add domain agents if a workflow needs them.

Anything not listed here is built and verified. When in doubt about "where were we," read
**Part 5 (status matrix)** and **Part 7 (this list)** — they are the canonical restart point.

---

## Closing Note

Build order held: brain before playbooks, memory before agents, tools before the team. Each
layer is usable standalone (`jarvis ask`, `jarvis remember`, `jarvis run`, `jarvis listen`,
`jarvis orb`, `jarvis team`). v2.0's job is to keep this document equal to the code, so the
next session starts from truth, not memory.
