"""JarvisSession — the kernel that drives one shared conversation.

Design (UNIFIED_PLATFORM_PLAN.md Part 2):
  * ONE object owns the live conversation + the underlying `Jarvis` orchestrator.
  * Surfaces are thin clients: they push input via `submit()` and render the
    `Event`s the kernel emits. The kernel never imports any UI toolkit.
  * Every input source (typed text, voice, a proactive trigger) flows through the
    same `submit()` path, so voice and text share one conversation and one
    event stream.

Event contract (the dicts passed to `on_event`):
  {"type": "user",      "text": str}                  # the user's message (echoed
                                                       #   by the kernel so ALL
                                                       #   surfaces render it the
                                                       #   same way)
  {"type": "status",    "state": "thinking"|"progress"|"listening"|"looking", "text": str}
  {"type": "tool",      "name": str, "args": dict}     # Jarvis ran a tool (action log)
  {"type": "action_policy", "policy": "ask"|"always"|"off"}  # 🛡 permission changed
  {"type": "delta",     "text": str}                   # a streamed token chunk
  {"type": "assistant", "text": str, "mode": str}      # the final reply (authoritative)
  {"type": "notice",    "text": str}                   # a muted system line
  {"type": "proactive", "kind": "briefing"|"reminder", "text": str}  # Jarvis initiates
  {"type": "suggest",   "kind": str, "label": str, "offer": str}  # offers a capability
  {"type": "mode",      "mode": "personal"|"pure"}     # mode switched (explicit)
  {"type": "error",     "text": str}
  {"type": "ready",     "greeting": str, "voice": bool, "mode": str}  # warm-up finished

Voice and screen-vision are additional INPUT SOURCES that funnel through the same
`submit()` path, so a spoken question and a typed one share one conversation and
one event stream (the whole point of the unified platform).
"""
from __future__ import annotations

import threading
from typing import Any, Callable

from ..app import Jarvis

Event = dict[str, Any]

REFLECT_EVERY = 4   # deepen the self-model every N replies (plus on shutdown)


def _tidy_truncation(text: str) -> str:
    """If a reply was cut off by the length cap (ends mid-sentence), trim back to
    the last complete sentence so it doesn't read/sound abruptly clipped. Only
    trims when a sentence boundary exists reasonably late in the text — otherwise
    the reply is left as-is."""
    t = (text or "").rstrip()
    if not t or t[-1] in ".!?\"')]}…":
        return t
    cut = max(t.rfind(c) for c in ".!?")
    # Only trim if it keeps most of the reply (avoid gutting a short answer).
    if cut >= 40 and cut >= int(len(t) * 0.6):
        return t[:cut + 1]
    return t


class JarvisSession:
    def __init__(self, jarvis: Jarvis,
                 on_event: Callable[[Event], None] | None = None,
                 daemon=None):
        self.jarvis = jarvis
        # Each kernel = one interactive session: rotate to a fresh session id so
        # this conversation is logged as its own history row (and the previous
        # session's row is preserved, not overwritten).
        try:
            jarvis.state.new_session()
        except Exception:
            pass
        self._on_event = on_event or (lambda ev: None)
        self.daemon = daemon                 # voice components (mic/stt/tts), optional
        self.speak_enabled = False           # 🔊 toggle: speak typed replies too
        self.action_policy = "ask"           # 🛡 ask | always | off (computer actions)
        self._ui_confirm = lambda name, args: False   # surface-supplied confirm UI
        self._turn_lock = threading.Lock()   # serialize turns; one brain at a time
        self._warmed = False
        self._scheduler = None               # proactive scheduler, started on demand
        self._pending = None                 # a capability Jarvis offered, awaiting accept()
        self._turns_since_reflect = 0        # drives periodic learning (REFLECT_EVERY)
        self._reflecting = False             # guard: one reflection at a time

    @property
    def has_voice(self) -> bool:
        d = self.daemon
        return bool(d and getattr(d, "mic", None) and getattr(d, "stt", None))

    # --- wiring helpers (used by surfaces during construction) ---
    def set_event_handler(self, fn: Callable[[Event], None]) -> None:
        self._on_event = fn

    def set_confirm(self, fn: Callable[[str, dict], bool]) -> None:
        """Surfaces supply their own confirm UI for destructive tools. We wrap it
        in a permission gate (Ask / Always / Off) so the user controls when Jarvis
        may act on the computer ('whenever I allow')."""
        self._ui_confirm = fn
        self.jarvis.confirm_fn = self._confirm_gate

    def set_action_policy(self, policy: str) -> str:
        """ask = confirm each action (default); always = allow freely this run;
        off = refuse all destructive actions."""
        if policy in ("ask", "always", "off"):
            self.action_policy = policy
            self.emit("action_policy", policy=policy)
        return self.action_policy

    def _confirm_gate(self, name: str, args: dict) -> bool:
        if self.action_policy == "off":
            self.emit("notice", text=f"Blocked {name} (actions are off — turn on 🛡 to allow).")
            return False
        if self.action_policy == "always":
            return True
        return self._ui_confirm(name, args)

    def emit(self, type: str, **data: Any) -> None:
        try:
            self._on_event({"type": type, **data})
        except Exception:
            pass   # a misbehaving surface must never break a turn

    # --- lifecycle ---
    def warm_up(self) -> None:
        """Pre-load the brain so the first real turn is fast. Best-effort.

        Runs on a background thread; emits a `ready` event (with a greeting) as
        soon as the surface can be used, then warms the model behind it.
        """
        def work() -> None:
            name = None
            try:
                name = self.jarvis.state.get("user_name")
            except Exception:
                pass
            greeting = (f"Hello {name}. How can I help?" if name
                        else "Hello. I'm Jarvis - how can I help?")
            self.emit("ready", greeting=greeting, voice=self.has_voice,
                      mode=self.get_mode(), action_policy=self.action_policy)
            # load the model into VRAM now (keep_alive holds it) so the first real
            # turn skips the ~6s cold-load. Best-effort; first turn surfaces errors.
            try:
                local = self.jarvis._local_brain()
                if local.available() and local.has_model():
                    self._warmed = local.preload()
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    # --- the one input path ---
    def submit(self, text: str, *, speak: bool = False, offer: bool = True) -> None:
        """Run one turn synchronously, emitting events as it goes. All input
        sources (text, voice, triggers) funnel through here. ``speak`` (or the
        🔊 toggle) reads the reply aloud.

        ``offer``: when a message clearly needs a capability (screen, web,
        computer), Jarvis OFFERS it instead of answering blind ("Want me to look
        at your screen?") and waits for accept(); set offer=False to skip that."""
        text = (text or "").strip()
        if not text:
            return
        self.stop_speaking()                 # cut off any in-progress reply

        if offer:
            from ..core.suggest import suggest
            sug = suggest(text)
            if sug is not None:
                self._pending = {"kind": sug.kind, "query": text, "speak": speak}
                self.emit("user", text=text)
                self.emit("suggest", kind=sug.kind, label=sug.label, offer=sug.offer)
                if speak or self.speak_enabled:
                    self._speak(sug.offer)
                return
        self._pending = None

        with self._turn_lock:
            self.emit("user", text=text)
            self.emit("status", state="thinking", text="Thinking...")
            try:
                reply, mode = self.jarvis.ask(
                    text,
                    on_text=lambda d: self.emit("delta", text=d),
                    on_tool=lambda n, a: self.emit("tool", name=n, args=a),
                    on_progress=lambda m: self.emit(
                        "status", state="progress", text=m),
                    keep_history=True,
                )
                reply = _tidy_truncation(reply) or "(no reply)"
                self.emit("assistant", text=reply,
                          mode=getattr(mode, "value", str(mode)))
                self.jarvis.persist_conversation()   # crash-safe: save every turn
                if speak or self.speak_enabled:
                    self._speak(reply)
            except Exception as e:
                self.emit("error", text=str(e))
        # Learn from the conversation periodically so the orb/app deepen the
        # self-model too (not just the CLI). Runs after the lock, in the background.
        self._turns_since_reflect += 1
        if self._turns_since_reflect >= REFLECT_EVERY:
            self._turns_since_reflect = 0
            self._learn_async()

    def submit_async(self, text: str, *, speak: bool = False) -> None:
        """Non-blocking submit — for UI threads that must not stall."""
        threading.Thread(target=self.submit, args=(text,),
                         kwargs={"speak": speak}, daemon=True).start()

    # --- capability offers (Jarvis suggests the right feature itself) ---
    @property
    def has_pending(self) -> bool:
        return self._pending is not None

    def accept(self) -> None:
        """Run the capability Jarvis just offered (screen / web / computer)."""
        p, self._pending = self._pending, None
        if not p:
            return

        def work():
            if p["kind"] == "vision":
                self.see_screen(p["query"])
            else:   # search / computer -> a normal turn with tools attached
                self.submit(p["query"], speak=p["speak"], offer=False)
        threading.Thread(target=work, daemon=True).start()

    def decline(self) -> None:
        self._pending = None
        self.emit("notice", text="Okay - tell me how you'd like to proceed.")

    # --- voice input (mic -> STT -> the same submit path) ---
    def listen_once(self) -> None:
        """Record one spoken utterance and submit it. Speaks the reply back."""
        if not self.has_voice:
            self.emit("notice", text="Voice isn't available (mic/STT not set up).")
            return
        self.stop_speaking()
        try:
            self.emit("status", state="listening", text="Listening... speak now")
            audio = self.daemon.mic.record_until_silence(self.daemon.vad)
            self.emit("status", state="thinking", text="Transcribing...")
            result = self.daemon.stt.transcribe(audio)
            text = (result.text or "").strip()
        except Exception as e:
            self.emit("error", text=f"voice capture failed: {e}")
            return
        if not text:
            self.emit("notice", text="Didn't catch that — try again.")
            return
        self.submit(text, speak=True)

    def listen_async(self) -> None:
        threading.Thread(target=self.listen_once, daemon=True).start()

    # --- screen vision (eye -> same transcript) ---
    def see_screen(self, question: str | None = None) -> None:
        user_text = "👁 " + (question or "What's on my screen?")
        self.emit("user", text=user_text)
        self.emit("status", state="looking", text="Looking at your screen...")
        try:
            # Stream the description so the eye fills in live instead of waiting
            # for the whole reply — the same delta path the text brain uses.
            result = self.jarvis.see_screen(
                question, on_text=lambda d: self.emit("delta", text=d))
        except Exception as e:
            result = f"ERROR: {e}"
        self.emit("assistant", text=result, mode="vision")
        # Record the look in the transcript + history (it goes through a different
        # path than submit(), so it must save itself) — so eye conversations show
        # up in History too, and follow-up turns have the description as context.
        if not str(result).startswith("ERROR"):
            try:
                self.jarvis._messages.append({"role": "user", "content": user_text})
                self.jarvis._messages.append({"role": "assistant", "content": result})
                self.jarvis.persist_conversation()
            except Exception:
                pass
            if self.speak_enabled:
                self._speak(result)

    def see_async(self, question: str | None = None) -> None:
        threading.Thread(target=self.see_screen, args=(question,),
                         daemon=True).start()

    # --- history (past conversations, for the History view) ---
    def history_list(self, limit: int = 50) -> list[dict]:
        """Most-recent-first index of past conversations. Plain dicts so a UI
        surface can render them directly."""
        try:
            return self.jarvis.memory.list_conversations(limit=limit)
        except Exception:
            return []

    def history_get(self, session_id: str) -> dict | None:
        """The full transcript + metadata for one past conversation."""
        try:
            return self.jarvis.memory.get_conversation(session_id)
        except Exception:
            return None

    # --- mode (explicit switch only; never from message content) ---
    def get_mode(self) -> str:
        return self.jarvis.mode_router.current().value

    def set_mode(self, mode: str) -> str:
        from ..core.mode_router import Mode
        try:
            m = Mode(mode)
        except ValueError:
            return self.get_mode()
        self.jarvis.mode_router.set_mode(m)
        self.emit("mode", mode=m.value)
        return m.value

    # --- spoken output ---
    def set_speak(self, enabled: bool) -> None:
        self.speak_enabled = bool(enabled)
        if not enabled:
            self.stop_speaking()

    def _speak(self, text: str) -> None:
        tts = getattr(self.daemon, "tts", None)
        if not tts:
            return
        threading.Thread(target=lambda: tts.speak(text), daemon=True).start()

    def stop_speaking(self) -> None:
        tts = getattr(self.daemon, "tts", None)
        if tts:
            try:
                tts.stop()
            except Exception:
                pass

    # --- proactivity (Phase 6): briefing + reminders that fire themselves ---
    def start_proactive(self) -> None:
        """Launch the background scheduler so Jarvis can initiate (briefing +
        due reminders). Best-effort; never blocks app launch."""
        if self._scheduler is not None:
            return
        try:
            from ..core.briefing import morning_briefing
            from ..core.reminders import Reminders
            from ..core.scheduler import ProactiveScheduler
            cfg = self.jarvis.config
            reminders = Reminders(cfg.data_dir / "reminders.jsonl")
            self._scheduler = ProactiveScheduler(
                reminders,
                self._on_proactive,
                briefing_fn=lambda: morning_briefing(self.jarvis),
                briefing_time=cfg.get("proactive", "briefing_time", default="08:00"),
                window_hours=cfg.get("proactive", "briefing_window_hours", default=5),
                state=self.jarvis.state,
            )
            self._scheduler.start()
        except Exception:
            self._scheduler = None

    def _on_proactive(self, kind: str, text: str) -> None:
        """A scheduler-fired message: show it, remember it, optionally speak it."""
        self.emit("proactive", kind=kind, text=text)
        try:    # keep it in the conversation so follow-ups have context
            self.jarvis._messages.append({"role": "assistant", "content": text})
            self.jarvis.persist_conversation()
        except Exception:
            pass
        if self.speak_enabled:
            self._speak(text)

    def add_reminder(self, text: str, due) -> dict:
        from ..core.reminders import Reminders
        return Reminders(self.jarvis.config.data_dir / "reminders.jsonl").add(text, due)

    # --- learning (deepen the self-model from the conversation) ---
    def _learn_async(self) -> None:
        if self._reflecting:
            return

        def work():
            self._reflecting = True
            try:
                learned = self.jarvis.reflect_session()   # best-effort, never raises
                for obs in (learned or [])[:3]:
                    self.emit("notice", text=f"\U0001F4A1 Learned: {obs}")
                self.jarvis.grow_curiosity()   # new questions it wants to ask you
            except Exception:
                pass
            finally:
                self._reflecting = False
        threading.Thread(target=work, daemon=True).start()

    def reflect_now(self) -> None:
        """Force a learning pass (e.g. before shutdown)."""
        self._learn_async()

    def shutdown(self) -> None:
        try:
            if self._scheduler:
                self._scheduler.stop()
        except Exception:
            pass
        try:
            self.jarvis.reflect_session()   # final learning pass (synchronous)
        except Exception:
            pass
        try:
            self.jarvis.end_session()
        except Exception:
            pass
