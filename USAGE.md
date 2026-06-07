# Jarvis — User Guide

How to actually use your personal AI assistant, day to day. For the design/architecture
see [`README.md`](./README.md) and [`jarvis_architecture.md`](./jarvis_architecture.md).

Everything runs **100% free and local** (Ollama + Whisper + Windows voice) — no API keys.

---

## 0. The one-minute version

```powershell
# from C:\Users\adity\Downloads\jarvis
python -m jarvis.cli doctor          # check everything is ready
python -m jarvis.cli                 # ⭐ open the Jarvis app (one window: text + voice + screen)
python -m jarvis.cli audit "I want to build X this weekend"   # should I?
python -m jarvis.cli day             # plan your day (top 3 + hours)
```

> **Tip:** `python -m jarvis.cli` is the full command. Running it with **no
> sub-command opens the app** — that's the front door. Wherever this guide says
> `jarvis <something>`, type `python -m jarvis.cli <something>`. You also have a
> **desktop icon** — double-click **Jarvis** (run `install-desktop` once to create it).
> The app lives in the **system tray**; summon it from anywhere with **Ctrl+Alt+J**.

---

## 1. Setup & health check

Prerequisites (already installed on your machine):
- **Ollama** running with `qwen3:8b` (brain), `nomic-embed-text` (memory), `qwen2.5vl:3b` (vision).
- Python 3.14, voice deps (sounddevice, faster-whisper, openwakeword), Playwright/Chromium.
- **App UI deps** (for the `jarvis app` window): `pywebview`, `pythonnet`, `bottle`,
  `pystray`, `pynput`, `Pillow` — install with `python -m pip install -r requirements-ui.txt`.

Always start here if something seems off:
```powershell
python -m jarvis.cli doctor
```
It shows brain, web search, memory, **browser (hands)**, **shell/code (hands)**,
**screen (eyes)**, and voice readiness. If a line says "needs X", that's your fix.

---

## 2. Talking to Jarvis

### ⭐ The Jarvis app (the one front door)
```powershell
python -m jarvis.cli app      # or just: python -m jarvis.cli
```
**One window, one conversation, everything connected.** Text, voice, and screen all
share the same transcript and context. It runs on the unified kernel, so a fix or a
feature shows up everywhere at once. Replies **stream in** (first words in ~1s).

Buttons along the bottom:
- **🎤** — click, speak, pause; your speech is transcribed into the chat and answered (spoken back).
- **👁** — Jarvis looks at your screen and comments in the chat.
- **🔊** — toggle whether typed replies are also spoken aloud.
- **Send / Enter** — send a typed message (Shift+Enter for a newline).

It's a normal window (minimize/maximize/resize), but **closing it hides it to the
system tray** — the kernel keeps running so reminders and the morning briefing still
fire. Left-click the tray icon, or press **Ctrl+Alt+J** anywhere, to bring it back.
Use the tray menu's **Quit** to exit fully.

> **Desktop icon:** `python -m jarvis.cli install-desktop` creates a **Jarvis** icon on
> your Desktop + Start Menu that opens this app.

### Proactivity — Jarvis acts first
The app runs a background scheduler, so it doesn't only react:
- A **morning briefing** appears on its own (once a day) — what's pending + a push to
  pick your top 1–3 for the day. Run it on demand with `python -m jarvis.cli brief`.
- **Reminders** fire at their time. Just say *"remind me to call the recruiter at 3pm"*
  (or `python -m jarvis.cli remind "call the recruiter" --at 3pm`).
  List them with `python -m jarvis.cli reminders`.

Proactive messages show up as highlighted cards in the transcript (and are spoken if 🔊 is on).

### Legacy surfaces (still work, no longer the front door)
The app replaces these, but they remain if you want them:
`python -m jarvis.cli console` (old Tk window / `--dock` side panel), `orb` (floating
orb), `eye` (floating screen-vision eye).

### Text
```powershell
python -m jarvis.cli ask "explain WACC in one line"     # one-shot question
python -m jarvis.cli chat                                # ongoing conversation
```
In `chat`, type `exit` (or Ctrl-D) to quit. When you leave, Jarvis **reflects** on
the conversation and deepens what it knows about you (see §6).

### Voice (hands-free)
```powershell
python -m jarvis.cli listen          # say "Hey Jarvis", then speak
python -m jarvis.cli listen --ptt    # push-to-talk: press Enter, speak, press Enter
```
- **`listen`** waits for the wake word "Hey Jarvis", says "Yes?", records you until you
  pause, transcribes, answers, and speaks back.
- **`listen --ptt`** is the most reliable mode — *you* control when recording stops, so
  it can never cut you off mid-sentence. Use this if `listen` clips you.

### Voice utilities
```powershell
python -m jarvis.cli say "hello"     # test text-to-speech
python -m jarvis.cli mictest         # record a few seconds, show your mic level
```
Run `mictest` if the mic mis-behaves — it reports your actual audio level so the
`vad_threshold` in `config.yaml` can be tuned to your mic (see §9).

### Desktop shortcut
```powershell
python -m jarvis.cli install-desktop          # Desktop + Start Menu "Jarvis" icon -> the app
python -m jarvis.cli install-desktop --startup # also launch the app at login
```
The **Jarvis** icon opens the app (§2). (A legacy floating **orb** is still available via
`python -m jarvis.cli orb` if you prefer it.)

---

## 3. Seeing your screen (the eyes)

Jarvis captures your screen **only when you ask** — never passively. The easiest way
is the **👁 button in the app** (§2). From the CLI:
```powershell
python -m jarvis.cli see                          # "what's on my screen + anything I need?"
python -m jarvis.cli see "explain this error"
python -m jarvis.cli see "review the code on screen"
```
It reads on-screen text/code (e.g. an error in your terminal, code in VS Code) and
answers. Takes ~20s (vision model inference). Good for "what's this error", "what does
this code do", "summarize this page".

### The floating Eye (desktop icon)
For showing Jarvis "whatever page I'm on" without typing, use the floating eye:
```powershell
python -m jarvis.cli eye
```
…or just **double-click the "Jarvis Eye" icon on your Desktop** (created by
`install-desktop`). A small eye sits on top of everything — open any page/app and
**click the eye**: it hides itself, captures the screen, and tells you (and speaks)
what's there. Right-click it for "Ask about screen…" (a custom question), speak
toggle, or quit. Drag to reposition.

---

## 4. The decision system (your anti-fragmentation tools)

This is the core of using Jarvis well. Your biggest risk is **fragmentation** — too many
goals for too few focused hours. These commands fight that.

### Audit any choice before committing
```powershell
python -m jarvis.cli audit "I want to start learning Rust this weekend"
```
Returns: goal alignment (Quant / AI systems / Career capital, scored 0–10), time cost,
opportunity cost, fragmentation risk, and a recommendation you can argue with. You can
also just *say it* in `chat` ("I'm thinking of building X") and it auto-audits.
Every audit is logged to `data/decisions.md`.

### The daily loop
```powershell
python -m jarvis.cli day      # MORNING: top 3 priorities + focused hours available
python -m jarvis.cli done     # END OF DAY: what capability/asset you actually created
python -m jarvis.cli week     # WEEKLY: where you fragmented + what to drop
```
- `day` warns you if you list more than 3 priorities (fragmentation forming).
- `done` records *evidence* (what you can now do that you couldn't), not activity.
- `week` analyzes your journal + decisions and tells you what to cut.

All of it logs to `data/journal.jsonl`. **The 30-day test:** after a month, ask yourself
— *"Did Jarvis help me make ≥3 materially better decisions?"*

---

## 5. Getting work done (the hands)

Just ask in the app (or `chat`/`ask`) and Jarvis can act on your computer:

- **Search the web:** "Search the web for the SHMP market size" → it runs a real search
  and answers with sources.
- **Browse:** "Open example.com and tell me the heading" → drives a real browser.
- **Run code / commands:** "Use run_python to compute the stddev of [2,4,4,5]" or
  "run `git status`" → executes on your machine (with a safety blocklist).
- **Files & documents:** read/write files, create real Excel/PowerPoint (see below).

### Permission & visibility ("whenever I allow")
You control when Jarvis may act, via the **🛡 button** in the app:
- **Ask** (default) — it asks permission before each action that changes anything
  (running commands, clicking/typing in the browser, writing files). Read-only things
  like web search just run.
- **Always** — allow freely for this session (handy during a focused task).
- **Off** — Jarvis won't run any action; it'll say it was blocked.

Every action Jarvis runs shows up in the chat as a **🔧 log line** (e.g.
`🔧 web_search(query="…")`), so you always see exactly what it did.
- **Files & documents:** read/write files, create real Excel (`.xlsx`) and PowerPoint
  (`.pptx`) in `data/workspace/`.

### Research playbooks
```powershell
python -m jarvis.cli playbooks                              # list available playbooks
python -m jarvis.cli run company_brief --input company_name="Jane Street"
```
`company_brief` researches a company and writes a one-page brief (what they do, fit,
eligibility, outreach angle) to `data/workspace/outputs/`. You can also just say
"brief me on Jane Street" in chat.

### The multi-agent team (for harder tasks)
```powershell
python -m jarvis.cli agents                    # list the team (researcher, analyst, writer, reviewer)
python -m jarvis.cli team "Write a briefing on the SHMP market" --show-work
```
A lead plans the task, teammates execute with tools, a reviewer checks the work. Output
is saved to `data/workspace/outputs/`.

---

## 6. How Jarvis knows you (memory & self-model)

Jarvis has a **protected core** profile that never changes by itself, plus a **learned
layer** it deepens over time — your identity can't drift.

```powershell
python -m jarvis.cli whoami        # see its full model of you (core + learned)
python -m jarvis.cli reflect       # deepen the model from the last conversation
```
- `whoami` lets you **inspect and verify** what it believes about you.
- `reflect` (also runs automatically when you end a `chat`) extracts durable new
  observations about how you think / what you're working on.

### Teaching & managing memory
```powershell
python -m jarvis.cli remember "I prefer DCF for valuation"   # store a fact
python -m jarvis.cli recall "valuation"                      # retrieve relevant facts
python -m jarvis.cli facts                                   # list everything stored
python -m jarvis.cli forget 12                               # delete fact #12
python -m jarvis.cli conflicts                               # review contradictory facts
```
You can also teach mid-conversation: just say "remember that I prefer …" in chat or voice.

Everything Jarvis knows lives behind **one memory service** (the curated profile, the
learned layer, semantic facts, and logs):
```powershell
python -m jarvis.cli memory         # status across all stores at a glance
python -m jarvis.cli reconcile      # consolidate + flag cross-store conflicts
```
**Reconcile runs itself once a day**, so you normally never touch it — it retires the
old manual `consolidate`/`conflicts` chores. Use `reconcile --deep` to also LLM-tidy
the learned layer.

Maintenance (optional, lower-level):
```powershell
python -m jarvis.cli extract        # pull facts out of the last conversation
python -m jarvis.cli consolidate    # just the facts-store cleanup
```

---

## 7. Modes

Two modes:
- **Personal** (default) — full Jarvis: knows you, uses memory and tools.
- **Pure** — neutral assistant: no profile, no memory, read-only.

**In the app:** click the **mode pill** in the top-right (Personal / Pure) to switch.
The current mode is always shown there, and switching is confirmed in the transcript.

From the CLI:
```powershell
python -m jarvis.cli mode           # show current mode
python -m jarvis.cli mode personal  # switch to Personal
python -m jarvis.cli mode pure      # switch to Pure
```
> **Mode only changes when you ask it to** — via the pill or `jarvis mode ...`. A normal
> question that happens to contain the words "pure mode" will **not** flip your session
> anymore (the old silent-switch gotcha is fixed). Mode is a deliberate setting, not
> something your wording can trip.

---

## 8. A suggested daily routine

```
 Morning   →  open the app; the briefing greets you  →  jarvis day   # lock in 3 priorities
 Anytime   →  audit "..." (or just say it in the app)               # before committing to anything new
 Working   →  the app: type, 🎤 speak, 👁 show your screen           # research, code, get help
           →  "remind me to ... at ..."                             # let Jarvis chase the follow-ups
 Evening   →  jarvis done                                           # log what you actually created
 Sunday    →  jarvis week                                           # review fragmentation + what to drop
```
Mostly you just **leave the app open** (it lives in the tray) — the briefing and
reminders come to you. Your evidence lives in `data/decisions.md` and `data/journal.jsonl`.

---

## 8a. Smarter brain on demand (frontier opt-in)

Jarvis runs **100% free on the local model** by default. The local 8B is great for
chat, search, and single actions, but weaker at hard reasoning and long multi-step
tasks (e.g. complex self-edits, multi-page browser jobs). You can opt those into a
**frontier model** — only when *you* set a key, and it costs money per use:

```powershell
$env:ANTHROPIC_API_KEY = "sk-ant-..."   # set in your shell, then launch Jarvis
```

With a key set, **`audit`, `team`, and the weekly review** automatically use the
frontier brain; everything else stays local. To also route the app's main
conversation (so self-editing / multi-step tasks get the smarter brain), add `chat`
to `brain.cloud_for` in `config.yaml`:

```yaml
brain:
  cloud_for: [audit, team, week, chat]   # which tasks use the frontier model when a key is set
```

`jarvis doctor` shows the current opt-in status. No key = nothing changes; it stays
free and local.

---

## 9. Configuration (`config.yaml`)

Key settings you might tune:

```yaml
brain:
  local:
    model: qwen3:8b        # the brain. think:false keeps it fast (no hidden reasoning)
    think: false           # set true only when you want deep step-by-step reasoning
    keep_alive: 30m        # keep the model in RAM between queries (avoids reloads)
  vision:
    model: qwen2.5vl:3b    # the eyes (jarvis see)

voice:
  silence_ms: 2000         # how long you can pause before it thinks you're done
  min_utterance_s: 2.5     # it won't stop listening before this many seconds
  vad_threshold: 0.0035    # mic sensitivity — LOWER if it cuts you off, HIGHER if it never stops
  stt:
    model: small           # whisper size: tiny/base/small/medium/large
    device: cpu            # cpu is reliable; cuda needs CUDA DLLs

playbooks:
  embedding_fallback: false  # off = faster chat; on = fuzzy playbook matching (slower)
```

After editing, just run any command again — config is read fresh each time.

---

## 10. Troubleshooting

| Problem | Fix |
|---|---|
| **Replies feel slow** | The app streams replies (first words ~1s). First message after launch can be slower while the model warms — give it a few seconds. Keep `think: false`. |
| **App window won't open** | Install UI deps: `python -m pip install -r requirements-ui.txt`. The CLI commands work without them. |
| **Ctrl+Alt+J / tray not working** | Needs `pynput`/`pystray` (in `requirements-ui.txt`). The window still works without them. |
| **Closed the app but it's still running** | That's by design — it hides to the tray. Right-click the tray icon → **Quit** to exit fully. |
| **Voice cuts me off mid-sentence** | Use `listen --ptt` (push-to-talk). Or lower `vad_threshold` (e.g. 0.003) and raise `min_utterance_s`. Run `mictest` to see your real level. |
| **Voice doesn't hear me at all** | *Raise* sensitivity: lower `vad_threshold`. Check `mictest` shows a level when you speak. |
| **"No brain available"** | Start Ollama (it usually auto-runs). Check `doctor`. |
| **`jarvis see` says model not found** | `ollama pull qwen2.5vl:3b` |
| **It used the wrong info about me** | Run `whoami` to inspect; `forget <id>` or tell it the correction. |
| **A command hangs on "[confirm]"** | A destructive tool needs your y/n. Type `y` to allow, `n` to skip. |

---

## 11. Where things are stored

| Path | What |
|---|---|
| `data/profile.md` | Your curated core self-model (protected) |
| `data/self_observations.md` | What Jarvis has learned about you (auto-deepened) |
| `data/decisions.md` | Every decision audit (your 30-day evidence) |
| `data/journal.jsonl` | Daily plans + what you created |
| `data/reminders.jsonl` | Scheduled reminders (fired by the app's scheduler) |
| `data/memory.db` | Semantic memory (facts) |
| `data/workspace/` | Where Jarvis reads/writes files, saves reports/decks/screenshots |
| `data/audit.log` | Every tool action taken |
| `config.yaml` | All settings |

---

*Built as a local-first personal AI OS: it owns its memory, acts with real tools, sees your
screen, learns from experience, and protects its core identity. Use it daily — that's when
it earns its keep.*
