# Jarvis — Unified Platform Plan (for review)

**Status:** DRAFT for Aditya's review. Nothing here is built yet. The goal of this
document is to agree on *one structure* before writing any code.

**The one-line goal:** turn the ~30 modules and 5 separate entry points we already
built into **one application** — a single icon you click, one window, one brain,
one memory, that is fast and feels like a single assistant instead of a toolbox.

> How to use this doc: read it, strike out what you disagree with, write notes in
> the margins / inline. The sections marked **▶ DECISION** are the ones I need your
> call on before building. We do not write code until you sign off.

---

## Part 1 — What we have today (the inventory)

Everything below already exists and works. The problem is **organization, not
capability.** Nothing here gets thrown away — it gets re-homed under one spine.

| Layer | Modules | State |
|---|---|---|
| **Brain** | `local_llm` (qwen3:8b), `cloud_llm` (Claude, unused), `router`, `vision_llm` (qwen2.5vl), `prompt_builder` | Works |
| **Memory** | `memory/store`, `vector_store`, `embeddings`, `writer`, `consolidator`, `self_model`, `profile.md`, `personal_system.md`, `teaching`, `state` | Works (4 stores, not reconciled) |
| **Judgment** | `decision` (auditor), `journal` (day/done/week), `mode_router` | Works (mode bug) |
| **Hands** | `registry`, `filesystem`, `web`, `shell`, `browser`, `xlsx`, `pptx`, `screen`, `custom/*` (stubs) | Works (email/calendar missing) |
| **Orchestration** | `playbooks/*`, `agents/*` (team), `app.ask()`, `daemon` | Works |
| **Perception/IO** | `audio`, `stt`, `tts`, `wake_word` | Works |
| **Surfaces** | `cli` (~20 cmds), `ui/console`, `ui/orb`, `ui/eye`, `ui/dock` | Works (5 separate loops) |

### The three root causes of "scattered"
1. **5 surfaces, 5 copies of the loop.** `orb`, `console`, `eye`, `daemon`, `cli`
   each re-implement "input → think → act → speak." A fix has to be made 5 times.
2. **`app.ask()` is an if-chain, not a router.** Teaching → playbook → audit → brain
   run in sequence. There is no single decision point that says "this request is X,
   send it to handler Y."
3. **4 memory stores, no single front door.** `profile.md`, `self_observations.md`,
   `memory.db`, journal/decision logs — each read separately, reconciled by hand.

---

## Part 2 — The target: one platform, one spine

### 2.1 The picture

```
        ┌──────────────────────────────────────────────────────┐
        │  SURFACES  (thin clients — render + capture only)      │
        │  Main Window · System Tray · Global Hotkey · Orb       │
        └───────────────────────┬───────────────────────────────┘
                                 │  submit(input)  /  events out
        ┌───────────────────────▼───────────────────────────────┐
        │  KERNEL  —  JarvisSession (the single runtime)          │
        │  • one conversation + context object (shared by all)    │
        │  • event bus: text / voice / screen / proactive trigger │
        │  • PLANNER → routes every request to ONE handler        │
        └──┬──────────┬──────────┬──────────┬────────────────────┘
           │          │          │          │
      ┌────▼───┐ ┌────▼────┐ ┌───▼────┐ ┌───▼─────────┐
      │ BRAIN  │ │ MEMORY  │ │ HANDS  │ │ PROACTIVE   │
      │ tiered │ │ service │ │registry│ │ scheduler   │
      └────────┘ └─────────┘ └────────┘ └─────────────┘
```

### 2.2 The five structural changes

**① One kernel — `JarvisSession`.**
A single object that owns the brain, memory, tools, context, and the live
conversation. Surfaces no longer "do" anything — they call
`session.submit(text_or_audio)` and subscribe to `session.events` to render
updates. The orb, the window, voice, even the CLI all become **thin clients of the
same kernel.** This single change kills the 5-copies-of-the-loop problem.

**② One planner/router (replaces the if-chain).**
A single entry, `session.handle(request)`, classifies intent and dispatches to
exactly one handler:
`chat · tool-use · playbook · team · decision-audit · vision · memory-op`.
Classification is rules-first (instant), model-fallback only when ambiguous.
This is what makes it feel like *one mind* instead of many modes.

**③ One memory service.**
All four stores sit behind a single API (`memory.recall()`, `memory.learn()`,
`memory.reconcile()`). Callers never touch raw files. Drift is fixed automatically
on a schedule instead of by hand (`consolidate`/`conflicts` become internal).

**④ One event/state model.**
Voice, typed text, a screen capture, and a proactive trigger all enter the **same
conversation object** through the event bus. (Today only `console` shares voice+text;
everywhere else they're separate.)

**⑤ A proactive scheduler (new — the thing that makes it "Jarvis").**
The system today is 100% reactive. The scheduler lets Jarvis *initiate*: fire the
morning briefing, surface a reminder, run a watcher. Small to start, huge in feel.

---

## Part 3 — How every existing piece "sinks in" (the migration map)

Nothing is rewritten from scratch. Each module moves to a home under the kernel:

| Today | Becomes | Change required |
|---|---|---|
| `app.ask()` if-chain | **Kernel planner** `session.handle()` | Refactor the chain into a router; logic mostly reused |
| `ui/orb`, `ui/console`, `ui/eye`, `ui/dock` | **Thin views** of one window/kernel | Strip their loops; they only render + forward input |
| `daemon` voice loop | **Voice input adapter** feeding the event bus | Becomes one input source, not its own loop |
| `local_llm`+`cloud_llm`+`router`+`vision_llm` | **Brain service** (single local model `qwen3:8b` + optional cloud + on-demand vision) | Frontier path opt-in (Decision #3); vision is a deliberate swap |
| `memory/*`, `self_model`, `profile`, `teaching`, `state` | **Memory service** (one API) | Wrap behind one front door + auto-reconcile |
| `decision`, `journal` | **Judgment handlers** the planner routes to | Reused as-is, called by router not by chain |
| `mode_router` | **Context flag inside the kernel** | Fix the pure-mode bug; mode = explicit command only |
| `tools/*`, `registry` | **Hands service**, tools loaded *per-intent* | Router tells brain which tools to attach (latency win) |
| `playbooks/*`, `agents/*` | **Orchestration handlers** | Reused; invoked by router |
| `cli` (~20 cmds) | **One `jarvis` command → opens the app**; power cmds stay as flags | Collapse the surface; commands become in-app actions |
| `screen`, `audio`, `stt`, `tts`, `wake_word` | **Perception adapters** on the event bus | Reused; feed kernel events |

**Net effect:** same features, but there is now exactly **one** place each concern
lives, and exactly **one** loop.

---

## Part 4 — Speed: making it fast (you asked for this explicitly)

Today's measured latency (from our notes): simple question ≈ 10s, vision ≈ 20s.
Root causes and the fix for each, in priority order (biggest perceived win first):

**① Stream everything. (the #1 win)**
Stream the brain's tokens to the window as they generate, and speak TTS
**sentence-by-sentence** as text arrives — instead of waiting for the full reply.
First words appear in ~1s instead of after the whole answer.
*(Note: this also fixes a regression I just introduced — the new stop-button code
renders the whole reply to a WAV before playing, which adds delay on long replies.
Streaming TTS removes that.)*

**② One model everywhere — `qwen3:8b` (DECIDED).**
We do NOT tier between a small and large local model — switching brains makes the
assistant feel inconsistent (different quality/personality per turn). `qwen3:8b` is
the best model that stays *fully resident* on the 8 GB GPU (~6.5 GB with context);
anything bigger spills to CPU and becomes slow AND inconsistent. So speed comes from
the other levers here (streaming, warm, trimmed prompt), not from a weaker model.
The only exception is vision (`qwen2.5vl:3b`), a deliberate on-demand swap.
The only quality step *up* from here is the opt-in frontier brain (Decision #3),
not a bigger local model.

**③ Load tools per-intent, not all 13 every turn.**
The 13 tool schemas bloat every prompt. The router already knows the intent, so it
attaches only the relevant tools (often zero, for chat). Smaller prompt = faster.

**④ Trim the always-on prompt.**
The 2222-token self-model is injected every turn. Replace with a tight ~400-token
core + retrieve detail from memory only when the topic calls for it.

**⑤ Warm on launch.**
The kernel pre-loads the brain (keep_alive 30m — already set) and STT when the app
starts, so the first interaction is instant instead of paying a cold load.

**⑥ Parallelize the turn.**
Run memory recall + prompt build concurrently with model readiness; begin STT while
the user is still finishing. Shaves the fixed ~2s overhead.

**⑦ Vision stays on-demand.**
It's model-bound (~20s) and can't co-load with the 8GB text model. Keep it explicit
(the eye/👁), warn while it runs, and optionally route vision to cloud if a key is set.

**Expected result:** with streaming, first words appear ~1s on every reply; full
short replies land in a few seconds; tool tasks ~5–8s; vision unchanged but clearly
signposted. (We trade a little raw speed on simple turns for *consistent* quality by
keeping one brain — your explicit priority.)

> **Hardware baseline (measured):** RTX 5060 Laptop, 8151 MiB VRAM. `qwen3:8b` runs
> ~6.5 GB fully on-GPU = consistent. Bigger local models spill to CPU and are slower
> *and* jittery, so 8B is the deliberate ceiling.

---

## Part 5 — Accessibility: the single icon & how you reach it

- **One desktop/Start icon → "Jarvis".** Click it, the main window opens. That's it.
- **Background kernel + system tray.** The kernel runs once in the background; the
  tray icon means it's always alive and one click away.
- **Global hotkey** (e.g. `Ctrl+Space`) — talk or type from anywhere without
  hunting for the window.
- **The orb becomes an optional floating launcher** wired to the *same* kernel —
  not a separate app with its own brain.
- **One window, modes are just context.** No more choosing between console / orb /
  eye / dock. Voice, text, and screen all live in the one transcript.

---

## Part 6 — Proposed build order (after you approve the design)

Each phase leaves a *working* app — no big-bang rewrite.

1. **Kernel + one window. ✅ DONE (2026-06-07).** `jarvis/kernel/session.py`
   (`JarvisSession`, UI-agnostic, owns the conversation + event stream) + a
   **PyWebView** window (`jarvis/ui/app_window.py` thin client + `ui/web/index.html`
   frontend, JS bridge). CLI: `jarvis app`, and bare `jarvis` opens it. Verified:
   kernel drives a real turn on qwen3:8b headless (user→thinking→assistant events);
   the window renders + the JS event bridge works. Old Tk surfaces still run.
2. **Router. ✅ DONE (2026-06-07).** `jarvis/kernel/router.py` — `Router.classify()`
   maps a request to one `Intent` (teaching / playbook / decision / chat) and
   `handle()` dispatches to one handler. `Jarvis.ask()` is now a thin delegate to
   `router().handle()`; the if-chain is gone. Behavior identical (same order/outputs);
   verified by classification tests + a live chat turn + smoke suite (decision,
   playbook, agents, memory all pass). Per-intent tool loading (Phase 3) plugs in here.
3. **Speed pass. ✅ DONE (2026-06-07) — ttft 9.5s → ~1.0s.** Delivered: (a) **IPv4
   fix** — `localhost` stalled ~2s PER Ollama call on Windows (IPv6 fallback), ~4
   calls/turn = ~6s of pure overhead; `normalize_endpoint()` forces 127.0.0.1
   (biggest win by far). (b) **Token streaming** — `local_llm` now streams
   (`_stream_chat`), kernel emits `delta` events, UI renders a live bubble. (c)
   **Per-intent tools** — router skips tool schemas on pure-chat turns (~0.7s).
   (d) **Warm-on-launch** — `LocalBrain.preload()` loads weights at app start.
   *Dropped: prompt-trim — measured to give ~0s (prefill of the 2300-tok prompt is
   cheap); it would only cost self-model quality.* Verified end-to-end (pure chat
   ttft ~1.0s) + streaming UI + full smoke suite green.
4. **Memory service. ✅ DONE (2026-06-07).** `jarvis/memory/service.py`
   (`MemoryService`) — one front door over the four stores (facts / observations /
   read-only core profile / logs). API: `recall`, `learn_fact`, `learn_from_conversation`,
   `observations`, `core_profile`, `status`, `conflicts`, `reconcile(deep=)`. `reconcile()`
   runs the facts Consolidator + (deep) observation consolidation + cross-store overlap
   detection + profile-contradiction flagging (never edits the curated profile). Wired
   into `Jarvis` (single SelfModel owner; teaching routed through `learn_fact`);
   **auto-reconcile runs at most once/day on shutdown** (state-gated) so the user
   never runs `consolidate` manually. New CLI: `jarvis memory` (status), `jarvis
   reconcile [--deep]`. Verified live + full smoke suite green.
5. **Thin the surfaces. ✅ DONE (2026-06-07) — single icon + tray + hotkey.** The
   unified PyWebView app is now the canonical surface: closing the window hides it
   to a **system tray** (pystray) instead of quitting (kernel keeps running); tray
   menu Show/Quit; **global hotkey Ctrl+Alt+J** (pynput) summons it from anywhere.
   `install.py` now points the primary **"Jarvis" desktop/Start icon at `jarvis app`**
   (was the orb). Deps: pystray, pynput, Pillow (requirements-ui.txt). Verified:
   tray+hotkey start/stop, hide→reshow, page stays live, smoke suite green.
   **✅ Unification finished (2026-06-07):** voice (🎤), screen-vision (👁), and
   spoken replies (🔊) are now IN the unified window, routed through the kernel
   (`JarvisSession.listen_once` / `see_screen` / `set_speak`, daemon injected via
   `build_voice_daemon`). Voice and typed input share one conversation + event
   stream. The single icon now does everything the orb/eye/console did, so those
   Tk surfaces are redundant (left in place but no longer the front door). Verified:
   voice loop (mic→STT→stream→spoken reply), vision (👁→see_screen→transcript), UI
   buttons + states, full smoke suite green.
6. **Proactivity. ✅ DONE (2026-06-07).** `core/reminders.py` (JSON store + NL time
   parser: "in 5 min", "at 3pm", "tomorrow at 9am"), `core/briefing.py` (LLM morning
   briefing over reminders/projects/decisions/self-model focus, anti-fragmentation
   framed, deterministic fallback), `core/scheduler.py` (`ProactiveScheduler`: one
   background thread fires due reminders + a once-a-day briefing within a morning
   window). Wired: kernel `start_proactive()`/`_on_proactive` (emits a `proactive`
   event + adds to history + speaks if 🔊), router `REMINDER` intent ("remind me to
   X at Y"), app starts it on launch, UI renders tagged proactive bubbles. CLI:
   `jarvis remind "..." [--in N|--at "3pm"]`, `jarvis reminders`, `jarvis brief`.
   Verified: smoke_proactive (parse/store/scheduler/router) + live reminder + a live
   briefing that correctly used his self-model; full smoke suite green.

---

## ✅ PLAN COMPLETE (2026-06-07)

All six phases built and verified. The scattered toolbox is now one platform:
single icon → one PyWebView window (text + 🎤 voice + 👁 screen + 🔊 speech) over a
single `JarvisSession` kernel, with a planner/router, one memory service with daily
auto-reconcile, ~1s responses (streaming + IPv4 fix), system tray + Ctrl+Alt+J, and
a proactive scheduler (self-firing briefing + reminders). Legacy orb/eye/console
remain but are no longer the front door. Optional follow-ons: frontier-brain opt-in
(Decision #3, wired-but-off), email/calendar hands, a background watcher.
7. **Real hands (optional, later).** Email + calendar (needs your Gmail setup).

---

## Part 7 — ▶ DECISIONS I need from you

1. **Window tech. ✅ DECIDED — PyWebView (HTML/CSS/JS UI, Python kernel behind it).**
   Verified working on this machine: WebView2 runtime v148 present, `pythonnet` 3.1.0 +
   `import clr` work on Python 3.14, pywebview 6.2.1 creates + renders a window via the
   EdgeChromium backend. Installed: `pywebview`, `pythonnet`, `bottle`. The frontend is
   HTML/CSS/JS; the kernel stays Python and talks to it over pywebview's JS bridge.
2. **Model. ✅ DECIDED — single model `qwen3:8b` everywhere.** No tiering (keeps
   quality consistent); it's the best model that stays fully on the 8 GB GPU. Speed
   comes from streaming + warm-on-launch + trimmed prompt. Vision stays an on-demand
   swap. Bigger local models rejected (CPU spill = slow + jittery).
3. **Frontier brain for hard judgment. ✅ DECIDED — opt-in, default local.** Wire
   `cloud_llm` so `audit`/`team` use a frontier model *only when an API key is set*;
   everything stays free/local by default. Builds the path now, costs nothing until
   you flip it on.
4. **One command vs many. ✅ DECIDED — one app + power flags.** `jarvis` opens the
   app; `audit`/`team`/`doctor` etc. stay as flags for scripting and also exist as
   in-app actions. Less to remember.
5. **Scope of v1 proactivity. ✅ DECIDED — briefing + reminders.** The self-firing
   morning briefing PLUS time-based reminders. (Background watcher deferred to later.)
6. **Global hotkey. ✅ DECIDED — `Ctrl+Alt+J`.** (Avoids the `Ctrl+Space` IME clash;
   override anytime if it conflicts with your tools.)

---

## Part 8 — What this does and does not get you (honest)

**Does:** one icon, one window, one brain, one memory; noticeably faster; partly
proactive; every feature you built, unified and reachable in one place. This is a
real, reliable personal agent that owns your high-value recurring tasks.

**Does not:** the literal Iron Man JARVIS. That needs frontier-level reasoning on
*every* turn + ambient compute + robotics — not reachable on a local 8GB box today.
The ceiling on *judgment quality* stays the local-model ceiling unless we turn on
the frontier-brain path (Decision #3). This plan removes the *structural* and
*speed* problems; the *intelligence* ceiling is a separate, money-gated lever.
