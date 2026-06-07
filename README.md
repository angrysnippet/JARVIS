# Personal Jarvis

Local-first, cloud-augmented personal AI assistant. See
[`jarvis_architecture.md`](./jarvis_architecture.md) for the full design.

> **👉 New here? Read [`USAGE.md`](./USAGE.md)** — the complete day-to-day guide to
> every command (chat, voice, screen vision, decision auditor, daily loop, memory).
>
> **Quick start** (from this folder):
> ```powershell
> python -m jarvis.cli doctor      # check everything is ready
> python -m jarvis.cli chat        # talk to Jarvis
> python -m jarvis.cli see         # let Jarvis look at your screen
> python -m jarvis.cli day         # plan your day (anti-fragmentation loop)
> ```
> Or just double-click the **Jarvis** orb icon on your Desktop.

This repo implements **all six phases** of the build sequence (Part 9 of the
spec): a text CLI backed by Claude (mode routing, profile/memory context,
allowlisted tools, audit logging), a semantic memory system (embeddings, vector
recall with reranking, dedup-on-save, conflict detection, LLM fact extraction,
consolidation), a YAML **playbook engine** (trigger matching, variable
resolution, a state-machine executor with failure handling), a **voice layer**
(TTS via Windows SAPI today + wake-word/STT/mic wrappers + always-listening
daemon), and **agentic execution** that generates real Excel workbooks and
PowerPoint decks (browser automation and custom Volza/Screener scrapers are
scaffolded behind clear "not configured" messages).

## Runs 100% free and local

The default brain is **Ollama (Qwen3-8B)** — free, private, offline, no API key.
It falls back to Claude only if Ollama isn't running (and only if you set a key).
Memory embeddings use **nomic-embed-text** for real semantic recall. You can
**teach it mid-conversation** ("remember that…") in chat or voice. Set
`brain.prefer_local: false` in `config.yaml` to always use the cloud instead.

## What works today

| Capability | Status |
|---|---|
| `jarvis ask` / `jarvis chat` — local Ollama brain, tool use (free) | ✅ |
| Cloud brain (Claude) fallback / override | ✅ |
| Inline teaching: "remember that…" saved instantly in chat + voice | ✅ |
| Semantic memory via nomic-embed-text (or hashing offline) | ✅ |
| Web search free via DuckDuckGo (Tavily if a key is set) | ✅ |
| Pure vs Personal mode routing | ✅ |
| Profile + personal style injection (Personal mode) | ✅ |
| Tools: `read_file`, `write_file`, `list_dir`, `web_fetch`, `web_search` | ✅ |
| Workspace write allowlist + destructive-action confirmation | ✅ |
| Audit log (`data/audit.log`) | ✅ |
| `remember` with dedup + conflict flagging | ✅ |
| `recall` — semantic vector search + metadata reranking | ✅ |
| `extract` — LLM pulls durable facts from a session transcript | ✅ |
| `consolidate` — archive/decay/re-embed (the nightly job) | ✅ |
| Embeddings: Ollama `nomic-embed-text`, hashing fallback offline | ✅ |
| Playbooks: `run`, auto-trigger from `ask`, trigger+entity matching | ✅ |
| Playbook executor: variable resolution, expected_output, retry/skip/abort | ✅ |
| `chemical_opportunity_screen` playbook (web search + LLM → markdown) | ✅ |
| TTS: `jarvis say` (Windows SAPI today; Piper when installed) | ✅ |
| Voice daemon: wake → record → STT → ask → TTS (+ text-sim mode) | ✅ |
| Mic input: push-to-talk + "Hey Jarvis" wake word, faster-whisper STT | ✅ |
| Real Excel (`xlsx_create`) + PowerPoint (`pptx_create`) generation | ✅ |
| Playbook outputs a real `.xlsx` model + `.pptx` deck end-to-end | ✅ |
| Browser automation (Playwright), Volza/Screener scrapers | ✅ scaffold |

### Teaching it while you talk

In Personal mode, just say it — no special command:

```powershell
python -m jarvis.cli ask "remember that I value companies with DCF, comparables as a cross-check"
python -m jarvis.cli ask "from now on use crores for India figures"
python -m jarvis.cli recall "how do I value a business"   # surfaces it semantically
```

Trigger phrases: "remember that…", "from now on…", "my preference is…",
"I always/prefer…", "note that…", "don't forget…". Teaching is saved instantly
(no model call) and works the same in `jarvis chat` and voice. It's Personal-mode
only — Pure mode never reads or writes your memory.

### A note on embeddings

Memory uses `nomic-embed-text` via Ollama when reachable (true semantic recall);
otherwise it falls back to a dependency-light **hashing embedder** (lexical, word
-overlap). Thresholds auto-tune to whichever backend is active. If you install
Ollama after storing facts, run `python -m jarvis.cli consolidate` to re-embed
them with the better model.

## Setup (free, local — recommended)

```powershell
# 1. Install Python dependencies
pip install -r requirements.txt

# 2. Install Ollama (the free local brain) and pull the models
winget install Ollama.Ollama
ollama pull qwen3:8b           # the brain (~5 GB)
ollama pull nomic-embed-text   # semantic memory embeddings (~280 MB)

# 3. (all optional) better web search, or use the cloud brain instead of local
$env:TAVILY_API_KEY = "tvly-..."        # web_search defaults to free DuckDuckGo
$env:ANTHROPIC_API_KEY = "sk-ant-..."   # only if you set brain.prefer_local: false

# 4. Check readiness
python -m jarvis.cli doctor
```

With Ollama running you need **no API keys** — the assistant, memory, playbooks,
and voice replies all work offline and free. If you'd rather not run a local
model, set `brain.prefer_local: false` in `config.yaml` and provide
`ANTHROPIC_API_KEY`.

## Usage

```powershell
python -m jarvis.cli ask "what's the formula for WACC?"      # auto-routed
python -m jarvis.cli ask "pure mode. summarize Porter's five forces"
python -m jarvis.cli chat                                    # interactive REPL

python -m jarvis.cli remember "Aditya prefers DCF, comparables as cross-check" --category framework
python -m jarvis.cli recall "valuation method"
python -m jarvis.cli facts
python -m jarvis.cli forget 7              # archive a fact
python -m jarvis.cli conflicts             # review possible contradictions
python -m jarvis.cli extract               # mine facts from the last session
python -m jarvis.cli consolidate           # nightly cleanup

python -m jarvis.cli mode personal
```

### Playbooks (Phase 4)

Playbooks are YAML workflows in `./playbooks/`. List them, run one directly, or
just say the trigger phrase in Personal mode and it runs automatically:

```powershell
python -m jarvis.cli playbooks
python -m jarvis.cli run chemical_opportunity_screen --input chemical_name="sodium hexametaphosphate"

# auto-trigger (Personal mode): matches "screen {chemical_name} opportunity"
python -m jarvis.cli ask "screen sodium hexametaphosphate opportunity"
```

The executor resolves `{from_step_N.field}` / `{inputs.x}` / `{memory.tag}`
references between steps, structures each step's `expected_output` into JSON for
downstream use, applies per-step failure policy (`retry`/`skip`/`ask_user`/
`abort`), and writes artifacts to `data/workspace/outputs/`. (Running a playbook
needs `ANTHROPIC_API_KEY`; web research steps use `TAVILY_API_KEY` if set and
`skip` gracefully if not.)

### Voice (Phase 5)

Text-to-speech works out of the box on Windows (System.Speech / SAPI — no
install). The mic, wake word, and local STT need the optional extras and audio
hardware:

```powershell
python -m jarvis.cli say "Recommendation: go with caveats."   # speaks aloud (SAPI, no install)
python -m jarvis.cli listen --text                            # type utterances, hear replies

# For real microphone input (one-time, ~480 MB whisper model on first run):
pip install -r requirements-voice.txt                         # mic + wake word + STT
python -m jarvis.cli listen --ptt                             # push-to-talk: Enter, then speak
python -m jarvis.cli listen                                   # always-listening: say "Hey Jarvis"
```

### The desktop orb (GUI)

A floating, circular, always-on-top voice-assistant orb (like Google Assistant /
Siri). Click it to talk; it glows/pulses while listening, thinking, and speaking.

```powershell
python -m jarvis.cli orb                # launch the orb
python -m jarvis.cli install-desktop    # add Desktop + Start-Menu shortcuts (orb icon)
python -m jarvis.cli install-desktop --startup   # also launch at login
```

After `install-desktop`, double-click the **Jarvis** icon on your Desktop. Click
the orb to speak, drag to move it, right-click for the menu ("Type to Jarvis" is
a no-mic fallback). Built on tkinter + Pillow (no extra installs).

Two mic modes: **push-to-talk** (`--ptt`, press Enter then speak — most reliable)
and **wake word** (default, say "Hey Jarvis"). STT is faster-whisper (CPU by
default; set `voice.stt.device: cuda` for GPU). `jarvis doctor` reports which
voice components are ready. For better TTS than SAPI, install Piper and set
`voice.tts.piper_model` in `config.yaml`.

Installing the package (`pip install -e .`) also gives you a bare `jarvis`
command instead of `python -m jarvis.cli`.

## Configuration

`config.yaml` holds non-secret settings (model, data dir, token budget, tool
limits). API keys come from environment variables only. User data lives under
`data/` and is gitignored.

## Layout

```
jarvis/
├── core/      mode router, session state
├── brain/     cloud (Claude) + local (Ollama) clients, context assembler, router
├── tools/     filesystem, web, registry/executor, audit
├── memory/    embeddings, vector_store, store (dedup/recall), writer, consolidator
├── playbooks/ models, loader+validator, templating, matcher, executor
├── tools/     ... xlsx_tool, pptx_tool, browser, custom/ (volza, screener)
├── core/      ... audio, wake_word, stt, tts (voice layer)
├── daemon.py  always-listening voice loop
├── app.py     orchestrator
└── cli.py     command-line entrypoint

playbooks/     YAML workflows (chemical_opportunity_screen.yaml)
```

## Roadmap

All six phases of the spec (Part 9) are implemented: **Phase 1** (text CLI +
Claude + tools), **Phase 2** (semantic memory), **Phase 3** (mode + profile,
folded in), **Phase 4** (playbook engine), **Phase 5** (voice I/O), and
**Phase 6** (agentic execution — real Excel/PowerPoint generation, browser and
custom-scraper scaffolds).

What's left is breadth and hardening, not new layers: install the optional
extras (Ollama for local brain + semantic embeddings; voice extras for the mic;
Playwright for browser; Volza/Screener credentials), add more playbooks as
patterns emerge, and harden against real-world inputs. Each phase is usable on
its own — see the smoke tests in `scripts/`.
