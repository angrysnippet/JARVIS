"""Floating Jarvis orb — a circular, frameless, always-on-top voice assistant.

A glowing animated orb sits on your desktop (like Google Assistant / Siri).
Click it to talk: it records, transcribes, asks the local brain, shows the
exchange as a caption, and speaks the reply. Drag to move, right-click for the
menu. The voice work runs on a background thread so the animation stays smooth.
"""
from __future__ import annotations

import threading
import time
import tkinter as tk

from PIL import ImageTk

from .orb_render import OrbRenderer

ORB = 240                    # orb image size (px)
CAPTION_H = 84               # caption area height below the orb
TRANSPARENT = "black"        # this colour is keyed out to transparency


class JarvisOrb:
    def __init__(self, jarvis, daemon=None, greet: bool = True):
        self.jarvis = jarvis
        self.daemon = daemon
        self.greet = greet
        self.renderer = OrbRenderer(ORB)

        self.state = "loading"      # loading|idle|listening|thinking|speaking|error
        self.caption = "starting..."
        self.level = 0.0
        self.busy = False
        self._cancel = threading.Event()   # set by a click mid-turn to interrupt
        self._t0 = time.time()
        self._photo = None
        self._drag = None
        self.log_path = jarvis.config.data_dir / "orb.log"
        self.record_seconds = float(jarvis.config.get(
            "voice", "record_seconds", default=5.0))

        self._log("orb starting")
        self._build_window()
        self._warm_up()
        self._animate()

    def _log(self, msg: str) -> None:
        try:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
        except Exception:
            pass

    # --- window ---
    def _build_window(self):
        self.root = tk.Tk()
        self.root.title("Jarvis")
        self.root.overrideredirect(True)               # frameless
        self.root.attributes("-topmost", True)
        try:
            self.root.attributes("-transparentcolor", TRANSPARENT)
        except tk.TclError:
            pass                                       # non-Windows: square window
        self.root.config(bg=TRANSPARENT)

        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w, h = ORB, ORB + CAPTION_H
        self.root.geometry(f"{w}x{h}+{sw - w - 40}+{sh - h - 80}")

        self.orb_label = tk.Label(self.root, bg=TRANSPARENT, bd=0,
                                  highlightthickness=0, cursor="hand2")
        self.orb_label.place(x=0, y=0, width=ORB, height=ORB)

        self.cap_label = tk.Label(self.root, bg=TRANSPARENT, fg="#e5e7eb",
                                  font=("Segoe UI", 10), wraplength=ORB - 10,
                                  justify="center")
        self.cap_label.place(x=0, y=ORB, width=ORB, height=CAPTION_H)

        # interactions — bind on both the orb and the caption so clicks register
        for wdg in (self.orb_label, self.cap_label):
            wdg.bind("<ButtonPress-1>", self._press)
            wdg.bind("<B1-Motion>", self._drag_move)
            wdg.bind("<ButtonRelease-1>", self._release)
            wdg.bind("<Button-3>", self._menu)
            wdg.bind("<Double-Button-1>", lambda e: self.activate())
        self.root.bind("<Escape>", lambda e: self.quit())
        self.root.bind("<space>", lambda e: self.activate())

        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label="Talk to Jarvis", command=self.activate)
        self.menu.add_command(label="Stop", command=self.interrupt)
        self.menu.add_command(label="Type to Jarvis", command=self._type_dialog)
        self.menu.add_separator()
        self.menu.add_command(label="Quit", command=self.quit)

    # --- drag vs click ---
    def _press(self, e):
        # If a turn is in progress, mouse-down stops it immediately -- don't wait
        # for release or worry about drag jitter; "stop talking" must be instant.
        if self.busy:
            self._log("orb pressed while busy -> interrupt")
            self.interrupt()
            self._drag = None
            return
        self._drag = (e.x_root, e.y_root, self.root.winfo_x(),
                      self.root.winfo_y(), False)

    def _drag_move(self, e):
        if not self._drag:
            return
        x0, y0, wx, wy, _ = self._drag
        dx, dy = e.x_root - x0, e.y_root - y0
        if abs(dx) > 4 or abs(dy) > 4:
            self._drag = (x0, y0, wx, wy, True)        # mark as a real drag
            self.root.geometry(f"+{wx + dx}+{wy + dy}")

    def _release(self, e):
        drag = self._drag
        self._drag = None
        if drag is None:            # press was consumed as an interrupt (busy)
            return
        if drag[4]:                 # a drag, not a click
            return
        self._log("orb clicked")
        self.activate()

    def _menu(self, e):
        self.menu.tk_popup(e.x_root, e.y_root)

    # --- animation loop (main thread) ---
    def _animate(self):
        t = time.time() - self._t0
        img = self.renderer.render(self.state, t, self.level)
        self._photo = ImageTk.PhotoImage(img)
        self.orb_label.config(image=self._photo)
        if self.cap_label.cget("text") != self.caption:
            self.cap_label.config(text=self.caption)
        # fake a lively "voice level" while speaking
        if self.state == "speaking":
            self.level = 0.5 + 0.5 * abs(__import__("math").sin(t * 9))
        self.root.after(40, self._animate)

    # --- warm up STT model so the first click is instant ---
    def _warm_up(self):
        def work():
            try:
                self._log("warm-up: loading STT model")
                if self.daemon and self.daemon.stt:
                    self.daemon.stt._ensure()
                name = self.jarvis.state.get("user_name")
                self.state = "idle"
                self.caption = (f"Hi {name} — click me to talk" if name
                                else "Click me to talk")
                self._log(f"warm-up done; ready (user={name})")
                if self.greet and self.daemon and self.daemon.tts:
                    hi = f"Hello {name}." if name else "Hello."
                    self.daemon.tts.speak(hi + " Click me whenever you need me.")
            except Exception as e:
                import traceback
                self._log("warm-up error: " + traceback.format_exc())
                self.state, self.caption = "error", f"voice unavailable: {e}"
        threading.Thread(target=work, daemon=True).start()

    # --- the talk turn ---
    def activate(self):
        if self.busy:
            self._log("activate ignored: busy")
            return
        if self.state == "loading":
            self.caption = "Still loading — one moment..."
            self._log("activate ignored: still loading")
            return
        if not (self.daemon and self.daemon.stt and self.daemon.mic):
            self.caption = "No mic — use 'Type to Jarvis' (right-click)."
            self._log("activate: no mic/stt")
            return
        threading.Thread(target=self._talk_turn, daemon=True).start()

    def interrupt(self):
        """Stop whatever Jarvis is doing right now (a click during a turn).

        Cuts speech off immediately by killing the TTS playback and flags the
        worker thread to bail out before it speaks or continues.
        """
        if not self.busy:
            return
        self._log("interrupt requested")
        self._cancel.set()
        if self.daemon and self.daemon.tts:
            try:
                self.daemon.tts.stop()
            except Exception:
                pass
        self.state = "idle"
        self.caption = "Stopped. Click me to talk"

    def _talk_turn(self):
        import numpy as np
        self.busy = True
        self._cancel.clear()
        try:
            self.state = "listening"
            self.caption = "Listening... speak, then pause (click to stop)"
            self._log("recording until silence")
            # Listen until the user stops talking (trailing silence), capped at
            # the mic's max_utterance_s -- not a fixed window, so long questions
            # aren't cut off. Falls back to a fixed window if VAD recording fails.
            try:
                audio = self.daemon.mic.record_until_silence(self.daemon.vad)
            except Exception:
                self._log("record_until_silence failed; falling back to fixed")
                audio = self.daemon.mic.record_fixed(self.record_seconds)
            if self._cancel.is_set():
                return
            rms = float(np.sqrt(np.mean((audio.astype(np.float32) / 32768) ** 2))) \
                if audio.size else 0.0
            self._log(f"captured {audio.size} samples, rms={rms:.4f}")
            self.state = "thinking"
            self.caption = "Thinking... (click to stop)"
            result = self.daemon.stt.transcribe(audio)
            text = (result.text or "").strip()
            self._log(f"transcribed: {text!r} (conf {result.confidence:.2f})")
            if not text:
                self.state = "idle"
                self.caption = ("Didn't hear you — click and speak louder"
                                if rms < 0.003 else "Didn't catch words — retry")
                return
            if self._cancel.is_set():
                return
            self.caption = f"You: {text}"
            reply, _ = self.jarvis.ask(text)
            reply = reply or "(no reply)"
            self._log(f"reply: {reply[:80]!r}")
            if self._cancel.is_set():           # stopped while the brain was thinking
                return
            self.caption = f"Jarvis: {reply[:160]}"
            self.state = "speaking"
            if self.daemon.tts:
                self.daemon.tts.speak(reply)    # interruptible: stop() cuts it off
        except Exception as e:
            import traceback
            self._log("talk_turn error: " + traceback.format_exc())
            self.state, self.caption = "error", str(e)[:120]
        finally:
            self.busy = False
            time.sleep(0.4)
            if self.state != "error":
                self.state = "idle"

    # --- typed fallback ---
    def _type_dialog(self):
        win = tk.Toplevel(self.root)
        win.title("Ask Jarvis")
        win.attributes("-topmost", True)
        tk.Label(win, text="Ask Jarvis:").pack(padx=10, pady=(10, 2))
        entry = tk.Entry(win, width=50)
        entry.pack(padx=10, pady=4)
        entry.focus_set()

        def send(_=None):
            text = entry.get().strip()
            win.destroy()
            if text:
                threading.Thread(target=self._handle_typed, args=(text,),
                                 daemon=True).start()
        entry.bind("<Return>", send)
        tk.Button(win, text="Send", command=send).pack(pady=(2, 10))

    def _handle_typed(self, text):
        self.busy = True
        self._cancel.clear()
        try:
            self.caption = f"You: {text}"
            self.state = "thinking"
            reply, _ = self.jarvis.ask(text)
            reply = reply or "(no reply)"
            if self._cancel.is_set():
                return
            self.caption = f"Jarvis: {reply[:160]}"
            self.state = "speaking"
            if self.daemon and self.daemon.tts:
                self.daemon.tts.speak(reply)
        except Exception as e:
            self.state, self.caption = "error", str(e)[:120]
        finally:
            self.busy = False
            time.sleep(0.4)
            if self.state != "error":
                self.state = "idle"

    def quit(self):
        try:
            self.jarvis.end_session()
        except Exception:
            pass
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def run_orb(jarvis, config, greet: bool = True):
    from ..daemon import build_voice_daemon
    daemon = build_voice_daemon(jarvis, config, speak_replies=True)
    JarvisOrb(jarvis, daemon=daemon, greet=greet).run()
