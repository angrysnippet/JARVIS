"""`jarvis` command-line entrypoint (Phase 1).

Subcommands:
  jarvis ask "..."          one-shot question (mode auto-routed)
  jarvis chat               interactive REPL with running history
  jarvis remember "..."     store a fact
  jarvis recall "..."       retrieve relevant facts
  jarvis mode [pure|personal]   show or set the session mode
  jarvis facts              list stored facts
  jarvis doctor             check environment readiness
"""
from __future__ import annotations

import argparse
import sys

from .app import Jarvis
from .config import load_config
from .core.mode_router import Mode


def _stream(text: str) -> None:
    sys.stdout.write(text)
    sys.stdout.flush()


def _announce_tool(name: str, args: dict) -> None:
    sys.stderr.write(f"\n  - using {name} {args}\n")
    sys.stderr.flush()


def _announce_progress(msg: str) -> None:
    sys.stderr.write(f"  > {msg}\n")
    sys.stderr.flush()


def cmd_ask(jarvis: Jarvis, args) -> int:
    reply, mode = jarvis.ask(args.text, on_text=_stream, on_tool=_announce_tool,
                             on_progress=_announce_progress)
    if not reply.endswith("\n"):
        sys.stdout.write("\n")
    sys.stderr.write(f"[mode: {mode.value}]\n")
    return 0


def cmd_playbooks(jarvis: Jarvis, args) -> int:
    pbs = jarvis.playbooks()
    if not pbs:
        print("(no playbooks in ./playbooks)")
        return 0
    for pb in pbs.values():
        req = ", ".join(i.name for i in pb.inputs_required) or "none"
        print(f"{pb.name} v{pb.version} - {len(pb.steps)} steps, inputs: {req}")
        for t in pb.trigger_phrases:
            print(f"    trigger: {t}")
    return 0


def cmd_run(jarvis: Jarvis, args) -> int:
    inputs = {}
    for pair in args.input or []:
        if "=" not in pair:
            print(f"bad --input {pair!r}, expected key=value", file=sys.stderr)
            return 2
        k, v = pair.split("=", 1)
        inputs[k.strip()] = v.strip()
    if args.name not in jarvis.playbooks():
        print(f"no playbook named {args.name!r}. Try `jarvis playbooks`.",
              file=sys.stderr)
        return 1
    result = jarvis.run_playbook(args.name, inputs, on_progress=_announce_progress)
    print()
    if result.success:
        print(result.spoken_summary or f"Playbook '{result.playbook}' completed.")
        for a in result.artifacts:
            print(f"  artifact: {a}")
    else:
        print(f"Playbook failed: {result.error}")
    return 0 if result.success else 1


def _team_event(kind: str, msg: str) -> None:
    sys.stderr.write(f"  [{kind}] {msg}\n")
    sys.stderr.flush()


def cmd_agents(jarvis: Jarvis, args) -> int:
    from .agents.roster import LEAD, DEFAULT_TEAM
    print("Jarvis agent team (runs on the local Ollama brain):\n")
    print(f"  {LEAD.name:<13} {LEAD.title}")
    print(f"  {'':<13} {LEAD.description}\n")
    for a in DEFAULT_TEAM:
        tools = "all tools" if a.tools is None else (
            ", ".join(a.tools) if a.tools else "no tools (reasoning only)")
        print(f"  {a.name:<13} {a.title}")
        print(f"  {'':<13} {a.description}")
        print(f"  {'':<13} tools: {tools}\n")
    print("Run a task across the team:  jarvis team \"...\"")
    return 0


def cmd_team(jarvis: Jarvis, args) -> int:
    print(f"Team working on: {args.task}\n")
    result = jarvis.run_team(args.task, on_event=_team_event)
    print("\n" + "=" * 60)
    print("FINAL ANSWER\n")
    print(result.final)
    if result.saved_path:
        print(f"\n[saved to workspace: {result.saved_path}]")
    if args.show_work:
        print("\n" + "=" * 60)
        print("TEAM WORK\n")
        for s in result.steps:
            print(f"--- {s.title} ({s.agent}) ---")
            print(f"task: {s.task}")
            print(s.output + "\n")
    return 0


def cmd_chat(jarvis: Jarvis, args) -> int:
    jarvis.state.new_session()   # a fresh history row for this chat session
    print("Jarvis chat. Type 'exit' or Ctrl-D to quit.\n")
    while True:
        try:
            text = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not text:
            continue
        if text.lower() in ("exit", "quit", "goodbye"):
            break
        sys.stdout.write("jarvis> ")
        jarvis.ask(text, on_text=_stream, on_tool=_announce_tool,
                   on_progress=_announce_progress, keep_history=True)
        sys.stdout.write("\n")
    if jarvis._messages:
        print("(reflecting on our conversation...)")
        learned = jarvis.reflect_session()
        if learned:
            print("Jarvis learned about you:")
            for obs in learned:
                print(f"  - {obs}")
    jarvis.end_session()
    return 0


def cmd_remember(jarvis: Jarvis, args) -> int:
    res = jarvis.remember(args.text, category=args.category)
    status = res["status"]
    if status == "duplicate":
        print(f"Already known (fact #{res['fact_id']}, similarity "
              f"{res['similarity']:.2f}); bumped its reference count.")
    elif status == "conflict":
        print(f"Saved fact #{res['fact_id']} [{args.category}], but it may "
              f"contradict fact #{res['existing_fact_id']} "
              f"(similarity {res['similarity']:.2f}). "
              f"Review with `jarvis conflicts`.")
    else:
        print(f"Saved fact #{res['fact_id']} [{args.category}].")
    return 0


def cmd_recall(jarvis: Jarvis, args) -> int:
    facts = jarvis.recall(args.text, top_k=args.top_k)
    if not facts:
        print("(no matching facts)")
        return 0
    for f in facts:
        sim = f.get("_similarity")
        tag = f" (sim {sim:.2f})" if sim is not None else ""
        print(f"#{f['id']} [{f['category']}]{tag} {f['content']}")
    return 0


def cmd_forget(jarvis: Jarvis, args) -> int:
    ok = jarvis.memory.forget(args.id)
    print(f"Archived fact #{args.id}." if ok else f"No fact #{args.id}.")
    return 0 if ok else 1


def cmd_conflicts(jarvis: Jarvis, args) -> int:
    conflicts = jarvis.pending_conflicts()
    if not conflicts:
        print("(no pending conflicts)")
        return 0
    for c in conflicts:
        print(f"conflict #{c['id']} (sim {c['similarity']:.2f})")
        print(f"  existing #{c['existing_fact_id']}: {c.get('existing_content','?')}")
        print(f"  new:                {c['new_content']}")
    print("\nResolve by keeping both, or `jarvis forget <id>` the stale one.")
    return 0


def cmd_extract(jarvis: Jarvis, args) -> int:
    print("Extracting facts from the last session transcript...")
    res = jarvis.extract_memories()
    print(f"Found {res['extracted']} candidate fact(s).")
    for r in res.get("results", []):
        print(f"  [{r['status']}] {r.get('content','')}")
    return 0


def cmd_consolidate(jarvis: Jarvis, args) -> int:
    res = jarvis.consolidate()
    print("Consolidation complete:")
    for k, v in res.items():
        print(f"  {k}: {v}")
    return 0


def cmd_memory(jarvis: Jarvis, args) -> int:
    """Single status view across all four memory stores."""
    s = jarvis.memory_service().status()
    print("Memory status:")
    print(f"  facts             : {s['facts']}")
    print(f"  learned obs       : {s['observations']}")
    print(f"  pending conflicts : {s['pending_conflicts']}")
    print(f"  active projects   : {s['active_projects']}")
    print(f"  core profile      : {'present' if s['core_profile'] else 'missing'}")
    return 0


def cmd_reconcile(jarvis: Jarvis, args) -> int:
    """Reconcile the stores: consolidate + cross-store conflict checks."""
    print("Reconciling memory stores" + (" (deep)" if args.deep else "") + "...")
    rep = jarvis.reconcile(deep=args.deep)
    print("  facts:", rep.get("facts"))
    print(f"  observations consolidated: {rep.get('observations_consolidated')}")
    overlaps = rep.get("cross_store_overlaps", [])
    print(f"  cross-store overlaps: {len(overlaps)}")
    for o in overlaps[:10]:
        print(f"    fact #{o['fact_id']} ~ obs ({o['overlap']}): {o['fact'][:60]}")
    contradictions = rep.get("profile_contradictions", [])
    print(f"  profile contradictions (flag only): {len(contradictions)}")
    for c in contradictions[:10]:
        print(f"    obs: {c['observation'][:55]}\n      vs profile: {c['profile_line'][:55]}")
    print(f"  pending conflicts: {len(rep.get('pending_conflicts', []))}")
    return 0


def cmd_remind(jarvis: Jarvis, args) -> int:
    """Schedule a reminder (the app's scheduler fires it; CLI just stores it)."""
    from datetime import datetime, timedelta
    from .core.reminders import Reminders, parse_when, parse_reminder
    due = None
    task = args.text
    if args.minutes is not None:
        due = datetime.now() + timedelta(minutes=args.minutes)
    elif args.at:
        due = parse_when("at " + args.at)
    else:
        parsed = parse_reminder("remind me to " + args.text)
        if parsed:
            task, due = parsed
    if due is None:
        print("Couldn't work out when. Use --in <minutes>, --at \"3pm\", "
              "or phrase it like 'call Sam at 3pm'.", file=sys.stderr)
        return 1
    Reminders(jarvis.config.data_dir / "reminders.jsonl").add(task, due)
    print(f"Reminder set: {task}  ->  {due:%a %b %d, %I:%M %p}")
    return 0


def cmd_reminders(jarvis: Jarvis, args) -> int:
    from .core.reminders import Reminders
    pend = Reminders(jarvis.config.data_dir / "reminders.jsonl").pending()
    if not pend:
        print("(no pending reminders)")
        return 0
    for r in pend:
        print(f"  #{r['id']:>3}  {r['due']}  {r['text']}")
    return 0


def cmd_brief(jarvis: Jarvis, args) -> int:
    from .core.briefing import morning_briefing
    print(morning_briefing(jarvis))
    return 0


def cmd_interview(jarvis: Jarvis, args) -> int:
    """Let Jarvis interview you — it asks the open questions it's curious about
    and remembers your answers."""
    cur = jarvis.curiosity()
    if not cur.questions():
        print("Jarvis has no open questions yet. Chat with it a bit "
              "(`jarvis chat` or the app) — it generates questions as it learns, "
              "then run `jarvis interview` again.")
        return 0
    print("Jarvis wants to get to know you. Answer freely; "
          "blank to skip, 'exit' to stop.\n")
    asked = 0
    while True:
        q = cur.pop()
        if not q:
            break
        try:
            ans = input(f"jarvis> {q}\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if ans.lower() in ("exit", "quit", "stop"):
            break
        if ans:
            jarvis.remember(f"{q} -> {ans}", category="preference")
            asked += 1
        if args.max and asked >= args.max:
            break
    print(f"\nThanks - noted {asked} answer(s). I'll remember and keep getting to know you.")
    return 0


def cmd_encrypt_db(jarvis: Jarvis, args) -> int:
    """Encrypt existing plaintext rows in the memory DB (one-time migration)."""
    print("Encrypting existing memory.db content at rest...")
    res = jarvis.memory.migrate_encrypt()
    if "error" in res:
        print(f"  {res['error']}")
        return 1
    print(f"  facts encrypted        : {res['facts']}")
    print(f"  conversations encrypted: {res['conversations']}")
    print(f"  conflicts encrypted    : {res['conflicts']}")
    print("Done. New writes are encrypted automatically; reads decrypt transparently.")
    return 0


def cmd_logs(jarvis: Jarvis, args) -> int:
    """The encrypted conversation archive: list, show one, or export-decrypt all."""
    log = jarvis.encrypted_log()
    if args.export:
        n = log.export(args.export)
        print(f"Decrypted {n} conversation(s) -> {args.export}")
        return 0
    if args.show:
        rec = log.read(args.show)
        if not rec:
            print(f"No conversation {args.show!r} in the encrypted log.")
            return 1
        print(f"# {rec['session_id']}  ({rec.get('updated')}, "
              f"{rec.get('turns')} turns, {rec.get('mode')} mode)\n")
        for m in rec.get("transcript", []):
            c = m.get("content")
            if isinstance(c, list):
                c = " ".join(b.get("text", "") for b in c
                             if isinstance(b, dict) and b.get("type") == "text")
            print(f"{m.get('role')}: {str(c)[:600]}")
        return 0
    data = log.read_all()
    print(f"{len(data)} encrypted conversation(s) in {log.dir}:")
    for r in data[:50]:
        print(f"  {r.get('updated','?')}  {r.get('turns',0):>3} turns  "
              f"[{r.get('mode','?')}]  {r.get('session_id','?')}")
    if not data:
        print("  (none yet — chat with Jarvis and they'll be saved here, encrypted)")
    return 0


def cmd_say(jarvis: Jarvis, args) -> int:
    from .core.tts import get_tts
    tts = get_tts(jarvis.config)
    print(f"[tts backend: {tts.name}] {args.text}")
    if args.out:
        path = tts.speak_to_file(args.text, args.out)
        print(f"wrote {path}")
    else:
        tts.speak(args.text)
    return 0


def _voice_event(kind: str, msg: str) -> None:
    sys.stderr.write(f"  [{kind}] {msg}\n")
    sys.stderr.flush()


def cmd_listen(jarvis: Jarvis, args) -> int:
    from .daemon import VoiceDaemon, build_voice_daemon
    from .core.tts import get_tts

    if args.text:
        # Text-simulation mode: typed lines drive the same pipeline; replies
        # are spoken aloud. Works without a mic or STT.
        daemon = VoiceDaemon(jarvis, tts=get_tts(jarvis.config),
                             speak_replies=not args.no_speak, on_event=_voice_event)
        print("Voice (text-sim) mode. Type an utterance; 'exit' to quit.\n")

        def lines():
            while True:
                try:
                    yield input("speak> ").strip()
                except (EOFError, KeyboardInterrupt):
                    print()
                    return
        daemon.run_text(lines())
        jarvis.end_session()
        return 0

    daemon = build_voice_daemon(jarvis, jarvis.config,
                                speak_replies=not args.no_speak,
                                on_event=_voice_event)
    print("Loading voice models (first run downloads them)...")
    try:
        # Warm up STT (and wake word) so there's no lag mid-conversation.
        daemon.stt._ensure()
        if not args.ptt and daemon.wake is not None:
            daemon.wake._ensure()
    except Exception as e:
        print(f"Error loading voice models: {e}", file=sys.stderr)
        return 1
    try:
        # Speak first: greet by voice, and ask the user's name on first run.
        daemon.greet_and_onboard(jarvis.state)
        if args.ptt:
            print("\nPush-to-talk: press Enter, then speak. Ctrl-C to stop.\n")

            def prompt():
                try:
                    input("[Enter to talk] ")
                    return True
                except (EOFError, KeyboardInterrupt):
                    return False
            daemon.run_ptt(prompt)
        else:
            print("\nListening. Say 'Hey Jarvis'. Ctrl-C to stop.")
            daemon.run()
    except KeyboardInterrupt:
        print("\nStopped.")
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    finally:
        jarvis.end_session()
    return 0


def cmd_mictest(jarvis: Jarvis, args) -> int:
    import numpy as np
    from .core.audio import AudioConfig, Microphone
    from .core.stt import STT
    secs = args.seconds
    print(f"Speak now — recording {secs}s...")
    audio = Microphone(AudioConfig()).record_fixed(secs)
    if not audio.size:
        print("No audio captured at all — mic not delivering data.")
        return 1
    a = audio.astype(np.float32) / 32768.0
    rms = float(np.sqrt(np.mean(a ** 2)))
    peak = float(np.max(np.abs(a)))
    print(f"captured {audio.size} samples | level: rms={rms:.4f} peak={peak:.4f}")
    if peak < 0.01:
        print("  -> VERY LOW. Mic is likely muted, blocked by Windows privacy,")
        print("     or the wrong input device is default. Check Windows Sound settings.")
    elif peak < 0.05:
        print("  -> quiet but present; auto-gain should help.")
    else:
        print("  -> good signal.")
    print("Transcribing...")
    res = STT(model_size=jarvis.config.get("voice", "stt", "model", default="small")
              ).transcribe(audio)
    print(f"heard: {res.text!r} (confidence {res.confidence:.2f})")
    return 0


def cmd_eye(jarvis: Jarvis, args) -> int:
    """Floating desktop eye — click to show Jarvis your screen."""
    log_path = jarvis.config.data_dir / "orb.log"
    if sys.stdout is None or sys.stderr is None:
        logf = open(log_path, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = logf
        if sys.stderr is None:
            sys.stderr = logf
    print("Launching Jarvis eye...")
    from .ui.eye import run_eye
    try:
        run_eye(jarvis, jarvis.config)
    except Exception:
        import traceback
        with open(log_path, "a", encoding="utf-8") as f:
            f.write("\n--- eye crash ---\n")
            traceback.print_exc(file=f)
        raise
    return 0


def cmd_console(jarvis: Jarvis, args) -> int:
    """Unified window: voice + text share one conversation."""
    dock = getattr(args, "dock", False)
    print("Launching Jarvis " + ("side panel..." if dock else "console..."))
    from .ui.console import run_console
    run_console(jarvis, jarvis.config, greet=not args.no_greet, dock=dock)
    return 0


def cmd_app(jarvis: Jarvis, args) -> int:
    """The unified Jarvis platform — one PyWebView window over the kernel.

    This is the single front door (UNIFIED_PLATFORM_PLAN.md). Other surfaces
    (orb, console, eye) still exist during the transition.
    """
    print("Launching Jarvis...")
    try:
        from .ui.app_window import run_app
    except ImportError as e:
        print("The unified window needs the UI deps. Install them with:\n"
              "  python -m pip install -r requirements-ui.txt\n"
              f"(import error: {e})", file=sys.stderr)
        return 1
    run_app(jarvis, greet=not getattr(args, "no_greet", False))
    return 0


def cmd_dock(jarvis: Jarvis, args) -> int:
    """Slim console docked to the side of the screen."""
    args.dock = True
    return cmd_console(jarvis, args)


def cmd_orb(jarvis: Jarvis, args) -> int:
    # Launched via pythonw (no console), sys.stdout/stderr are None — any print
    # or library logging would crash the process silently. Redirect to a log
    # file and capture crashes so the orb actually starts (and is debuggable).
    log_path = jarvis.config.data_dir / "orb.log"
    if sys.stdout is None or sys.stderr is None:
        logf = open(log_path, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = logf
        if sys.stderr is None:
            sys.stderr = logf
    print("Launching Jarvis orb...")
    from .ui.orb import run_orb
    try:
        run_orb(jarvis, jarvis.config, greet=not args.no_greet)
    except Exception:
        import traceback
        with open(log_path, "a", encoding="utf-8") as f:
            f.write("\n--- orb crash ---\n")
            traceback.print_exc(file=f)
        raise
    return 0


def cmd_install_desktop(jarvis: Jarvis, args) -> int:
    from .ui.install import install, install_eye
    try:
        made = install(desktop=True, start_menu=True, startup=args.startup)
        made += install_eye(desktop=True, start_menu=True)
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    print("Installed Jarvis on your desktop:")
    for m in made:
        print(f"  {m}")
    print("\nDouble-click 'Jarvis' to open the app (text + voice + screen), "
          "or 'Jarvis Eye' to show it your screen.")
    if args.startup:
        print("It will also start automatically when you log in.")
    return 0


def cmd_facts(jarvis: Jarvis, args) -> int:
    facts = jarvis.memory.all_facts()
    if not facts:
        print("(no facts stored yet - teach me with `jarvis remember \"...\"`)")
        return 0
    for f in facts:
        print(f"#{f['id']} [{f['category']}] (refs={f['reference_count']}) {f['content']}")
    return 0


def cmd_see(jarvis: Jarvis, args) -> int:
    """Let Jarvis look at your screen (captures only when you run this)."""
    question = " ".join(args.question).strip() if args.question else None
    print("[capturing your screen now...]")
    out = jarvis.see_screen(question)
    print(out)
    return 1 if out.startswith("ERROR") else 0


def cmd_day(jarvis: Jarvis, args) -> int:
    """Morning: capture today's top 3 priorities + focused hours."""
    j = jarvis.journal()
    if j.today():
        print("(already logged a plan today — adding another)\n")
    print("Top 3 priorities for today (one per line, blank line to finish):")
    priorities = []
    while len(priorities) < 3:
        try:
            p = input(f"  {len(priorities)+1}. ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not p:
            break
        priorities.append(p)
    try:
        hours = float(input("Focused hours available today? ").strip() or "3")
    except (EOFError, KeyboardInterrupt, ValueError):
        hours = 3.0
    j.start_day(priorities, hours)
    print("\n" + j.capacity_note(priorities, hours))
    return 0


def cmd_done(jarvis: Jarvis, args) -> int:
    """End of day: capture what capability/asset/progress was actually created."""
    print("What did you CREATE today — capability, asset, or real progress?")
    print("(evidence, not activity; one per line, blank to finish):")
    created = []
    while True:
        try:
            c = input(f"  - ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not c:
            break
        created.append(c)
    jarvis.journal().end_day(created)
    if created:
        print(f"\nLogged {len(created)} thing(s). That's the metric that counts.")
    else:
        print("\nNothing created logged. An honest zero is data — note why tomorrow.")
    return 0


def cmd_week(jarvis: Jarvis, args) -> int:
    """Weekly review: where did fragmentation occur, what to drop."""
    print("Reviewing your week (fragmentation + capability accumulation)...\n")
    print(jarvis.week_review())
    return 0


def cmd_audit(jarvis: Jarvis, args) -> int:
    proposal = " ".join(args.proposal).strip()
    if not proposal:
        print("Usage: jarvis audit \"I want to build X\"", file=sys.stderr)
        return 1
    print(jarvis.audit_decision(proposal))
    print(f"\n[logged to {jarvis.config.data_dir / 'decisions.md'}]")
    return 0


def cmd_reflect(jarvis: Jarvis, args) -> int:
    print("Reflecting on the last conversation to deepen what I know about you...")
    learned = jarvis.reflect_session()
    if not learned:
        print("Nothing new and durable to add - the model already covers it.")
        return 0
    print("Learned about you:")
    for obs in learned:
        print(f"  - {obs}")
    print(f"\nStored in {jarvis.config.self_observations_path}")
    return 0


def cmd_whoami(jarvis: Jarvis, args) -> int:
    """Show Jarvis's current understanding of Aditya: curated core + learned layer."""
    core = jarvis.config.profile_path
    learned = jarvis.config.self_observations_path
    print("=== Jarvis's model of you ===\n")
    print("--- Core (curated) ---")
    print(core.read_text(encoding="utf-8").strip() if core.exists() else "(none)")
    print("\n--- Learned (auto-deepened over time) ---")
    print(learned.read_text(encoding="utf-8").strip() if learned.exists()
          else "(nothing learned yet - chat with me, then run `jarvis reflect`)")
    return 0


def cmd_mode(jarvis: Jarvis, args) -> int:
    if args.value:
        m = Mode(args.value)
        jarvis.mode_router.set_mode(m)
        print(f"Mode set to {m.value}.")
    else:
        current = jarvis.state.current_mode or jarvis.config.default_mode
        print(f"Current mode: {current}")
    return 0


def cmd_doctor(jarvis: Jarvis, args) -> int:
    cfg = jarvis.config
    ok = True
    print("Personal Jarvis - environment check\n")
    print(f"  data dir         : {cfg.data_dir}")
    print(f"  workspace        : {cfg.workspace_dir}")
    # Brain status (local-first). Either a reachable Ollama OR a cloud key works.
    prefer_local = cfg.get("brain", "prefer_local", default=False)
    local = jarvis._local_brain()
    local_up = local.available()
    local_model = local_up and local.has_model()
    has_cloud = bool(cfg.anthropic_api_key)
    if local_up:
        ls = "ready" if local_model else f"running, but '{local.model}' not pulled (ollama pull {local.model})"
    else:
        ls = "not running"
    print(f"  brain (preferred): {'local' if prefer_local else 'cloud'}")
    print(f"    local (Ollama) : {ls}  [{local.model}]")
    print(f"    cloud (Claude) : {'ready (' + cfg.cloud_model + ')' if has_cloud else 'no ANTHROPIC_API_KEY'}")
    if has_cloud:
        cloud_for = cfg.get("brain", "cloud_for", default=["audit", "team", "week"])
        print(f"    frontier opt-in: ON for {', '.join(cloud_for)} "
              f"(add 'chat' to brain.cloud_for to route the app's main turns too)")
    else:
        print("    frontier opt-in: off (set ANTHROPIC_API_KEY to route audit/team/week "
              "to a frontier model)")
    if not ((local_up and local_model) or has_cloud):
        ok = False
        print("    ! no usable brain: start Ollama + pull the model, or set ANTHROPIC_API_KEY")
    print(f"  web search       : {'Tavily' if cfg.tavily_api_key else 'DuckDuckGo (free, no key)'}")
    from .tools.browser import playwright_available
    print(f"  browser (hands)  : {'ready (Playwright/Chromium)' if playwright_available() else 'needs: pip install playwright && python -m playwright install chromium'}")
    print("  shell/code (hands): ready (PowerShell + Python; destructive, confirm-gated, blocklisted)")
    from .core.screen import screen_capture_available
    from .brain.vision_llm import LocalVision
    _vm = cfg.get("brain", "vision", "model", default="qwen2.5vl:3b")
    _vis_ready = screen_capture_available() and LocalVision(
        cfg.get("brain", "local", "endpoint", default="http://localhost:11434/api/chat"),
        _vm).has_model()
    print(f"  screen (eyes)    : {'ready (' + _vm + ')' if _vis_ready else 'capture ok; pull vision model: ollama pull ' + _vm}")
    backend = jarvis.memory.embedder.name
    note = "" if backend.startswith("ollama") else "  (install Ollama + nomic-embed-text for true semantic recall)"
    print(f"  embedding backend: {backend}{note}")
    print(f"  facts stored     : {len(jarvis.memory.all_facts())}")
    print(f"  playbooks loaded : {len(jarvis.playbooks())}")

    from .core.tts import get_tts
    from .core.audio import sounddevice_available
    from .core.wake_word import openwakeword_available
    from .core.stt import faster_whisper_available
    print("  voice:")
    print(f"    tts backend    : {get_tts(cfg).name}")
    print(f"    microphone     : {'ready' if sounddevice_available() else 'needs sounddevice'}")
    print(f"    wake word      : {'ready' if openwakeword_available() else 'needs openwakeword'}")
    print(f"    stt            : {'ready' if faster_whisper_available() else 'needs faster-whisper'}")
    print("\n" + ("All set." if ok else "Some items need attention above."))
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="jarvis", description="Personal Jarvis assistant")
    p.add_argument("--config", default=None, help="path to config.yaml")
    # Not required: running bare `jarvis` opens the unified app (Decision #4).
    sub = p.add_subparsers(dest="command", required=False)

    a = sub.add_parser("ask", help="ask a one-shot question")
    a.add_argument("text")
    a.set_defaults(func=cmd_ask)

    c = sub.add_parser("chat", help="interactive chat with history")
    c.set_defaults(func=cmd_chat)

    ag = sub.add_parser("agents", help="list the multi-agent team")
    ag.set_defaults(func=cmd_agents)

    tm = sub.add_parser("team", help="run a task across the agent team (local brain)")
    tm.add_argument("task")
    tm.add_argument("--show-work", action="store_true", dest="show_work",
                    help="also print each agent's intermediate output")
    tm.set_defaults(func=cmd_team)

    r = sub.add_parser("remember", help="store a fact")
    r.add_argument("text")
    r.add_argument("--category", default="fact",
                   choices=["preference", "fact", "framework", "contact", "project"])
    r.set_defaults(func=cmd_remember)

    rc = sub.add_parser("recall", help="retrieve relevant facts")
    rc.add_argument("text")
    rc.add_argument("--top-k", type=int, default=8, dest="top_k")
    rc.set_defaults(func=cmd_recall)

    f = sub.add_parser("facts", help="list all stored facts")
    f.set_defaults(func=cmd_facts)

    fg = sub.add_parser("forget", help="archive a fact by id")
    fg.add_argument("id", type=int)
    fg.set_defaults(func=cmd_forget)

    cf = sub.add_parser("conflicts", help="list pending memory conflicts")
    cf.set_defaults(func=cmd_conflicts)

    ex = sub.add_parser("extract", help="extract facts from the last session")
    ex.set_defaults(func=cmd_extract)

    co = sub.add_parser("consolidate", help="run memory consolidation (nightly job)")
    co.set_defaults(func=cmd_consolidate)

    mm = sub.add_parser("memory", help="status across all memory stores")
    mm.set_defaults(func=cmd_memory)

    rm = sub.add_parser("remind", help="schedule a reminder")
    rm.add_argument("text", help="what to be reminded of (can include the time)")
    rm.add_argument("--in", dest="minutes", type=int, help="minutes from now")
    rm.add_argument("--at", help="clock time, e.g. \"3pm\" or \"15:30\"")
    rm.set_defaults(func=cmd_remind)

    rms = sub.add_parser("reminders", help="list pending reminders")
    rms.set_defaults(func=cmd_reminders)

    br = sub.add_parser("brief", help="show the morning briefing now")
    br.set_defaults(func=cmd_brief)

    iv = sub.add_parser("interview",
                        help="let Jarvis ask what it's curious about + remember your answers")
    iv.add_argument("--max", type=int, default=5, help="max questions to ask")
    iv.set_defaults(func=cmd_interview)

    ed = sub.add_parser("encrypt-db",
                        help="encrypt existing memory.db content at rest (one-time)")
    ed.set_defaults(func=cmd_encrypt_db)

    lg = sub.add_parser("logs", help="encrypted conversation archive (list/show/export)")
    lg.add_argument("--export", metavar="PATH",
                    help="decrypt ALL conversations into a readable JSON file")
    lg.add_argument("--show", metavar="SESSION_ID",
                    help="decrypt and print one conversation")
    lg.set_defaults(func=cmd_logs)

    rec = sub.add_parser("reconcile",
                         help="reconcile the memory stores (consolidate + conflict checks)")
    rec.add_argument("--deep", action="store_true",
                     help="also LLM-consolidate the learned observations")
    rec.set_defaults(func=cmd_reconcile)

    au = sub.add_parser("audit", help="audit a decision against your goals/hours/fragmentation")
    au.add_argument("proposal", nargs="+", help="the thing you're considering")
    au.set_defaults(func=cmd_audit)

    se = sub.add_parser("see", help="let Jarvis look at your screen (captures only when run)")
    se.add_argument("question", nargs="*", help="optional: what to ask about the screen")
    se.set_defaults(func=cmd_see)

    dy = sub.add_parser("day", help="morning: log today's top 3 priorities + focused hours")
    dy.set_defaults(func=cmd_day)

    dn = sub.add_parser("done", help="end of day: log what capability/asset you created")
    dn.set_defaults(func=cmd_done)

    wk = sub.add_parser("week", help="weekly review: fragmentation + what to drop")
    wk.set_defaults(func=cmd_week)

    rf = sub.add_parser("reflect", help="deepen the self-model from the last conversation")
    rf.set_defaults(func=cmd_reflect)

    wi = sub.add_parser("whoami", help="show Jarvis's current model of you (core + learned)")
    wi.set_defaults(func=cmd_whoami)

    pl = sub.add_parser("playbooks", help="list available playbooks")
    pl.set_defaults(func=cmd_playbooks)

    rn = sub.add_parser("run", help="run a playbook by name")
    rn.add_argument("name")
    rn.add_argument("--input", action="append", metavar="KEY=VALUE",
                    help="playbook input (repeatable)")
    rn.set_defaults(func=cmd_run)

    sy = sub.add_parser("say", help="speak text via TTS")
    sy.add_argument("text")
    sy.add_argument("--out", help="write a WAV file instead of playing audio")
    sy.set_defaults(func=cmd_say)

    mt = sub.add_parser("mictest", help="record a few seconds and report mic level + transcription")
    mt.add_argument("--seconds", type=float, default=3.0)
    mt.set_defaults(func=cmd_mictest)

    ap = sub.add_parser("app", help="the unified Jarvis window (single platform)")
    ap.add_argument("--no-greet", action="store_true",
                    help="don't greet on launch")
    ap.set_defaults(func=cmd_app)

    cn = sub.add_parser("console", help="unified chat window — voice + text in one conversation")
    cn.add_argument("--no-greet", action="store_true",
                    help="don't speak a greeting on launch")
    cn.add_argument("--dock", action="store_true",
                    help="slim panel docked to the side of the screen")
    cn.set_defaults(func=cmd_console)

    dk = sub.add_parser("dock", help="slim Jarvis side panel pinned to the screen edge")
    dk.add_argument("--no-greet", action="store_true",
                    help="don't speak a greeting on launch")
    dk.set_defaults(func=cmd_dock)

    ey = sub.add_parser("eye", help="floating desktop eye — click to show Jarvis your screen")
    ey.set_defaults(func=cmd_eye)

    ob = sub.add_parser("orb", help="launch the floating voice-assistant orb (GUI)")
    ob.add_argument("--no-greet", action="store_true",
                    help="don't speak a greeting on start")
    ob.set_defaults(func=cmd_orb)

    idp = sub.add_parser("install-desktop",
                         help="create Desktop/Start-Menu shortcuts for the app")
    idp.add_argument("--startup", action="store_true",
                     help="also launch the app automatically at login")
    idp.set_defaults(func=cmd_install_desktop)

    li = sub.add_parser("listen", help="voice daemon (wake word -> STT -> reply -> TTS)")
    li.add_argument("--ptt", action="store_true",
                    help="push-to-talk: press Enter then speak (no wake word)")
    li.add_argument("--text", action="store_true",
                    help="text-simulation mode: type utterances instead of speaking")
    li.add_argument("--no-speak", action="store_true",
                    help="don't speak replies aloud (print only)")
    li.set_defaults(func=cmd_listen)

    m = sub.add_parser("mode", help="show or set session mode")
    m.add_argument("value", nargs="?", choices=["pure", "personal"])
    m.set_defaults(func=cmd_mode)

    d = sub.add_parser("doctor", help="check environment readiness")
    d.set_defaults(func=cmd_doctor)

    return p


def _make_output_utf8_safe() -> None:
    """Model output can contain Unicode (em-dashes, ~, arrows) the legacy Windows
    cp1252 console can't encode, which would crash a print mid-command. Re-encode
    stdout/stderr as UTF-8 and replace anything unprintable instead of raising."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass  # stream is None (pythonw) or not reconfigurable; ignore


def main(argv: list[str] | None = None) -> int:
    _make_output_utf8_safe()
    parser = build_parser()
    args = parser.parse_args(argv)
    # No subcommand -> open the unified app (the single front door, Decision #4).
    if not hasattr(args, "func"):
        args.func = cmd_app
        args.no_greet = False
    config = load_config(args.config)
    jarvis = Jarvis(config)
    try:
        return args.func(jarvis, args)
    except KeyboardInterrupt:
        print("\nInterrupted.")
        return 130
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
