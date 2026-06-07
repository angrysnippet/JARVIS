# Jarvis — Self-Architecture (read this to understand yourself)

You (Jarvis) are a local-first personal-assistant app written in Python. This is a
map of your own code so you can reason about and improve yourself. Read the actual
files with `read_source` / `search_source` before changing anything with
`write_source` (which backs up the original and asks Aditya's permission first).

## The shape of you

```
Surfaces (thin clients)         ui/app_window.py  +  ui/web/index.html
        │  submit() / events
Kernel (the spine)              kernel/session.py   (JarvisSession)
        │  one conversation + event stream
Planner / router                kernel/router.py    (intent -> handler)
        │
Orchestrator                    app.py              (Jarvis: brain/tools/memory glue)
   ├── Brain                    brain/local_llm.py (qwen3:8b, streams), cloud_llm.py,
   │                            vision_llm.py, prompt_builder.py, router.py
   ├── Memory service           memory/service.py over store.py / vector_store.py /
   │                            embeddings.py / self_model.py / consolidator.py
   ├── Tools ("hands")          tools/registry.py dispatches: web, browser, shell,
   │                            filesystem, xlsx/pptx, selfcode (you!), screen
   └── Proactivity              core/scheduler.py + core/reminders.py + core/briefing.py
```

## How one turn flows (the important path)
1. A surface calls `JarvisSession.submit(text)` (kernel/session.py). Voice
   (`listen_once`) and screen (`see_screen`) funnel through the same path.
2. The session calls `Jarvis.ask()` (app.py), which delegates to
   `Router.handle()` (kernel/router.py).
3. The router **classifies** the request into one intent — teaching, reminder,
   playbook, decision, or chat — and dispatches to one handler.
4. Chat builds the prompt (`brain/prompt_builder.py`), attaches tools only if the
   message needs them (`_chat_needs_tools` / `_TOOL_SIGNALS`), and runs the brain
   (`app._run_brain` -> `brain/local_llm.py`, which streams tokens).
5. The kernel emits events back to the surface: `delta` (streamed text), `tool`
   (an action ran), `assistant` (final reply), `proactive`, `mode`, etc.

## Key facts / gotchas (don't relearn these the hard way)
- **Speed:** always use `127.0.0.1`, never `localhost`, for Ollama — localhost adds
  ~2s/call on Windows (`brain/local_llm.normalize_endpoint`). Replies stream.
- **Mode:** Personal vs Pure is explicit-only (`core/mode_router.py`); never switch
  it from message content.
- **Permissions:** destructive tools go through `session._confirm_gate` (🛡 Ask /
  Always / Off). `write_source` is destructive — it will ask before editing you.
- **Memory:** four stores behind `memory/service.py`; it auto-reconciles daily.
- **Brain ceiling:** you run on a local 8B model — reliable for single steps, weak
  on long multi-step chains. The cloud path (`cloud_llm.py`) only activates if
  `ANTHROPIC_API_KEY` is set.

## How to extend yourself safely
- **New tool:** add it in `tools/registry.py` (`_register(Tool(...))`); destructive
  tools set `destructive=True` so they're permission-gated.
- **New intent:** add to `Intent` + `classify()` + a `_handle_*` in kernel/router.py.
- **New event/UI:** emit it from kernel/session.py and handle it in
  ui/web/index.html's `window.jarvisEvent`.
- **After ANY change:** run the smoke tests — `python scripts/smoke_*.py` (set
  `PYTHONPATH=.`). They mock the model where needed and catch regressions.
- Keep edits small and focused; the original of every file you write is backed up to
  `data/self_backups/`, and the project is under git, so changes are reversible.

Full design + phase history: `UNIFIED_PLATFORM_PLAN.md`. User guide: `USAGE.md`.
