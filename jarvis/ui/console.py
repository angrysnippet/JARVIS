"""Jarvis Console — one unified window where voice and text are the SAME chat.

Type in the box or click the mic and speak: either way the message lands in the
same transcript and the same conversation (shared context via keep_history), and
Jarvis replies in the transcript and optionally out loud. This is the "everything
connected" surface — voice, text, and screen vision through one window.

Built on Tkinter (already used by the orb, no new dependency). All brain/voice
work runs on background threads; UI updates are marshalled back to the Tk main
thread via root.after so the window never freezes.
"""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import scrolledtext

BG = "#0b0f17"
PANEL = "#111827"
YOU = "#7dd3fc"        # light blue
JARVIS = "#e5e7eb"     # near-white
SYS = "#6b7280"        # gray
ACCENT = "#2563eb"


class JarvisConsole:
    def __init__(self, jarvis, daemon=None, greet: bool = True, dock: bool = False):
        self.jarvis = jarvis
        self.daemon = daemon
        self.greet = greet
        self.dock = dock
        self.collapsed = False
        self.busy = False
        self.speak_replies = True
        self._build()
        self._warm_up()

    # --- window -----------------------------------------------------------
    def _build(self):
        self.root = tk.Tk()
        self.root.title("Jarvis")
        self.root.config(bg=BG)

        # A normal OS window in BOTH modes -> real minimize / maximize / close
        # buttons and a taskbar entry. Dock mode just opens it slim on the right
        # edge; you can still resize, move, minimize, and maximize it freely.
        self.root.minsize(300, 360)
        if self.dock:
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            w, h = 380, sh - 90
            self.root.geometry(f"{w}x{h}+{sw - w - 8}+10")
            self.root.attributes("-topmost", True)   # handy by default; unpin with 📌
        else:
            self.root.geometry("560x680")

        self.body = tk.Frame(self.root, bg=BG)
        self.body.pack(fill="both", expand=True)

        header = tk.Frame(self.body, bg=BG)
        header.pack(fill="x", padx=14, pady=(12, 6))
        tk.Label(header, text="● Jarvis", bg=BG, fg=ACCENT,
                 font=("Segoe UI Semibold", 14)).pack(side="left")
        if self.dock:
            # pin toggle: keep-on-top on/off (turn off before maximizing if you like)
            self._pin = tk.BooleanVar(value=True)
            tk.Checkbutton(
                header, text="📌", variable=self._pin, bg=BG, fg=SYS,
                selectcolor=PANEL, activebackground=BG, bd=0, font=("Segoe UI", 10),
                command=lambda: self.root.attributes("-topmost", self._pin.get())
            ).pack(side="right")
        self.status = tk.Label(header, text="starting…", bg=BG, fg=SYS,
                               font=("Segoe UI", 9))
        self.status.pack(side="right", padx=6)

        self.transcript = scrolledtext.ScrolledText(
            self.body, wrap="word", bg=PANEL, fg=JARVIS, bd=0,
            font=("Segoe UI", 11), padx=12, pady=10, insertbackground=JARVIS,
            state="disabled", relief="flat")
        self.transcript.pack(fill="both", expand=True, padx=14, pady=6)
        self.transcript.tag_config("you", foreground=YOU,
                                   font=("Segoe UI Semibold", 11))
        self.transcript.tag_config("jarvis", foreground=JARVIS)
        self.transcript.tag_config("sys", foreground=SYS,
                                   font=("Segoe UI", 9, "italic"))

        bar = tk.Frame(self.body, bg=BG)
        bar.pack(fill="x", padx=14, pady=(4, 12))

        self.entry = tk.Entry(bar, bg=PANEL, fg=JARVIS, bd=0, relief="flat",
                              font=("Segoe UI", 11), insertbackground=JARVIS)
        self.entry.pack(side="left", fill="x", expand=True, ipady=8, padx=(0, 6))
        self.entry.bind("<Return>", lambda e: self._send_typed())
        self.entry.focus_set()

        self.mic_btn = self._button(bar, "🎤", self._speak, "Click and speak")
        self.see_btn = self._button(bar, "👁", self._see, "Let Jarvis see your screen")
        self.send_btn = self._button(bar, "Send", self._send_typed, "Send message")

        self.speak_var = tk.BooleanVar(value=True)
        tk.Checkbutton(bar, text="🔊", variable=self.speak_var, bg=BG, fg=JARVIS,
                       selectcolor=PANEL, activebackground=BG, bd=0,
                       command=self._toggle_speak,
                       font=("Segoe UI", 11)).pack(side="left", padx=(6, 0))

        self.root.bind("<Escape>", lambda e: self.quit())
        self.root.protocol("WM_DELETE_WINDOW", self.quit)

    def _button(self, parent, text, cmd, tip=""):
        b = tk.Button(parent, text=text, command=cmd, bg=PANEL, fg=JARVIS,
                      activebackground=ACCENT, activeforeground="white", bd=0,
                      relief="flat", font=("Segoe UI", 11), padx=12, pady=6,
                      cursor="hand2")
        b.pack(side="left", padx=2)
        return b

    # --- thread-safe UI helpers ------------------------------------------
    def _ui(self, fn):
        self.root.after(0, fn)

    def _append(self, who: str, text: str, tag: str):
        def do():
            self.transcript.config(state="normal")
            if who:
                self.transcript.insert("end", f"{who}  ", tag)
            self.transcript.insert("end", text + "\n\n",
                                   "jarvis" if tag == "jarvis" else tag)
            self.transcript.see("end")
            self.transcript.config(state="disabled")
        self._ui(do)

    def _set_status(self, text: str):
        self._ui(lambda: self.status.config(text=text))

    def _set_busy(self, busy: bool):
        self.busy = busy
        state = "disabled" if busy else "normal"
        self._ui(lambda: [w.config(state=state) for w in
                          (self.mic_btn, self.see_btn, self.send_btn)])

    # --- warm up + greet --------------------------------------------------
    def _warm_up(self):
        def work():
            name = None
            try:
                name = self.jarvis.state.get("user_name")
                if self.daemon and self.daemon.stt:
                    self.daemon.stt._ensure()      # preload Whisper so first mic is instant
            except Exception:
                pass
            self._set_status("ready")
            hello = (f"Hello {name}. Type or click the mic to talk."
                     if name else "Hello. Type or click the mic to talk.")
            self._append("Jarvis", hello, "jarvis")
            if self.greet and self.speak_var.get() and self.daemon and self.daemon.tts:
                try:
                    self.daemon.tts.speak(hello)
                except Exception:
                    pass
        threading.Thread(target=work, daemon=True).start()

    # --- the shared turn (voice and text both call this) ------------------
    def _handle(self, text: str, spoken: bool):
        text = (text or "").strip()
        if not text:
            self._set_busy(False)
            return
        self._append("You:", text, "you")
        self._set_status("thinking…")

        def work():
            try:
                # keep_history=True -> voice and text share ONE conversation.
                reply, _ = self.jarvis.ask(text, keep_history=True)
                reply = (reply or "(no reply)").strip()
                self._append("Jarvis", reply, "jarvis")
                if self.speak_var.get() and self.daemon and self.daemon.tts:
                    self._set_status("speaking…")
                    try:
                        self.daemon.tts.speak(reply)
                    except Exception:
                        pass
            except Exception as e:
                self._append("", f"error: {e}", "sys")
            finally:
                self._set_status("ready")
                self._set_busy(False)
        threading.Thread(target=work, daemon=True).start()

    # --- input sources ----------------------------------------------------
    def _send_typed(self):
        if self.busy:
            return
        text = self.entry.get().strip()
        self.entry.delete(0, "end")
        if text:
            self._set_busy(True)
            self._handle(text, spoken=False)

    def _speak(self):
        if self.busy:
            return
        if not (self.daemon and self.daemon.stt and self.daemon.mic):
            self._append("", "voice unavailable — type instead.", "sys")
            return
        self._set_busy(True)

        def work():
            try:
                self._set_status("listening… speak, then pause")
                try:
                    audio = self.daemon.mic.record_until_silence(self.daemon.vad)
                except Exception:
                    audio = self.daemon.mic.record_fixed(5.0)
                self._set_status("transcribing…")
                result = self.daemon.stt.transcribe(audio)
                text = (result.text or "").strip()
                if not text:
                    self._append("", "didn't catch that — try again or type.", "sys")
                    self._set_status("ready")
                    self._set_busy(False)
                    return
                self._handle(text, spoken=True)     # _handle releases busy
            except Exception as e:
                self._append("", f"voice error: {e}", "sys")
                self._set_status("ready")
                self._set_busy(False)
        threading.Thread(target=work, daemon=True).start()

    def _see(self):
        if self.busy:
            return
        self._set_busy(True)
        self._append("", "looking at your screen…", "sys")
        self._set_status("looking…")

        def work():
            try:
                out = self.jarvis.see_screen()
                self._append("Jarvis 👁", out, "jarvis")
                if self.speak_var.get() and self.daemon and self.daemon.tts \
                        and not out.startswith("ERROR"):
                    try:
                        self.daemon.tts.speak(out)
                    except Exception:
                        pass
            except Exception as e:
                self._append("", f"vision error: {e}", "sys")
            finally:
                self._set_status("ready")
                self._set_busy(False)
        threading.Thread(target=work, daemon=True).start()

    def _toggle_speak(self):
        self.speak_replies = self.speak_var.get()

    # --- lifecycle --------------------------------------------------------
    def quit(self):
        try:
            self.jarvis.end_session()
        except Exception:
            pass
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def run_console(jarvis, config, greet: bool = True, dock: bool = False):
    """Build voice components (lazy) and launch the unified console window."""
    daemon = None
    try:
        from ..daemon import build_voice_daemon
        daemon = build_voice_daemon(jarvis, config, speak_replies=True)
    except Exception:
        daemon = None        # text-only if voice deps aren't available
    JarvisConsole(jarvis, daemon=daemon, greet=greet, dock=dock).run()
