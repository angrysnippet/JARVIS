"""Floating Jarvis orb — a circular, frameless, always-on-top assistant.

A glowing animated orb sits on your desktop. It is now a THIN CLIENT of the
kernel (JarvisSession), so clicking/talking gives it everything the main app has:
streaming replies, screen-vision (👁), web/browser/shell tools, OS mouse+keyboard
control, and the 🛡 permission gate. Click to talk, right-click for the menu
(type, look at screen, action permissions), drag to move. Click while it's busy
to stop it.

The eye is built right in: a small animated eye sits to the orb's left. Click it
to have Jarvis read your screen (the same kernel vision path as the menu / app),
and it blinks/scans/greens-up to mirror what the look turn is doing.
"""
from __future__ import annotations

import json
import threading
import time
import tkinter as tk

from PIL import ImageTk

from ..kernel import JarvisSession
from .eye import render_eye
from .orb_render import OrbRenderer

ORB = 240                    # orb image size (px)
CAPTION_H = 84               # caption area height below the orb
EYE = 96                     # integrated eye size (px), sits left of the orb
EYE_GAP = 10                 # space between the eye and the orb
TRANSPARENT = "black"        # this colour is keyed out to transparency


def _enable_dpi_awareness() -> None:
    """Make this process DPI-aware on Windows (no-op elsewhere).

    Tk isn't DPI-aware, so under display scaling Windows lies to it: winfo_screen*
    report logical pixels and our geometry math lands in the wrong place (the orb
    drifts off the bottom-right corner / behind other windows). Declaring the
    process DPI-aware makes those queries return real physical pixels. Must run
    before the first Tk root is created.
    """
    import ctypes
    try:                                    # Windows 8.1+: per-process, system DPI
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        try:                                # older Windows fallback
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass                            # non-Windows or already set — fine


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
        self._reply = ""            # streamed reply accumulator
        self._t0 = time.time()
        self._photo = None
        self._eye_photo = None
        self.eye_state = "idle"     # idle|looking|done|error (the built-in eye)
        self._drag = None
        self.log_path = jarvis.config.data_dir / "orb.log"

        # The kernel: one brain/tools/memory, shared with every other surface.
        self.session = JarvisSession(jarvis, on_event=self._on_event, daemon=daemon)
        self.session.set_confirm(self._confirm)   # Tk dialog for 🛡 Ask
        self.session.speak_enabled = True          # the orb is a voice surface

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
        _enable_dpi_awareness()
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
        # The eye sits to the left of the orb, both inside one window.
        orb_x = EYE + EYE_GAP
        w, h = orb_x + ORB, ORB + CAPTION_H
        self.root.geometry(f"{w}x{h}+{sw - w - 40}+{sh - h - 80}")

        self.orb_label = tk.Label(self.root, bg=TRANSPARENT, bd=0,
                                  highlightthickness=0, cursor="hand2")
        self.orb_label.place(x=orb_x, y=0, width=ORB, height=ORB)

        # the built-in eye — vertically centred against the orb
        self.eye_label = tk.Label(self.root, bg=TRANSPARENT, bd=0,
                                  highlightthickness=0, cursor="hand2")
        self.eye_label.place(x=0, y=(ORB - EYE) // 2, width=EYE, height=EYE)

        self.cap_label = tk.Label(self.root, bg=TRANSPARENT, fg="#e5e7eb",
                                  font=("Segoe UI", 10), wraplength=w - 10,
                                  justify="center")
        self.cap_label.place(x=0, y=ORB, width=w, height=CAPTION_H)

        for wdg in (self.orb_label, self.cap_label):
            wdg.bind("<ButtonPress-1>", self._press)
            wdg.bind("<B1-Motion>", self._drag_move)
            wdg.bind("<ButtonRelease-1>", self._release)
            wdg.bind("<Button-3>", self._menu)
            wdg.bind("<Double-Button-1>", lambda e: self.activate())
        # the eye: click = look at screen; drag still moves the whole window
        self.eye_label.bind("<ButtonPress-1>", self._eye_press)
        self.eye_label.bind("<B1-Motion>", self._drag_move)
        self.eye_label.bind("<ButtonRelease-1>", self._eye_release)
        self.eye_label.bind("<Button-3>", self._menu)
        self.eye_label.bind("<Double-Button-1>", lambda e: self._look())
        self.root.bind("<Escape>", lambda e: self.quit())
        self.root.bind("<space>", lambda e: self.activate())

        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label="Talk to Jarvis", command=self.activate)
        self.menu.add_command(label="Stop", command=self.interrupt)
        self.menu.add_command(label="Type to Jarvis", command=self._type_dialog)
        self.menu.add_command(label="Look at my screen", command=self._look)
        actions = tk.Menu(self.menu, tearoff=0)
        for label, pol in (("Ask before each (default)", "ask"),
                           ("Always allow (this run)", "always"),
                           ("Off (no actions)", "off")):
            actions.add_command(label=label,
                                command=lambda p=pol: self.session.set_action_policy(p))
        self.menu.add_cascade(label="Computer actions", menu=actions)
        self.menu.add_separator()
        self.menu.add_command(label="Quit", command=self.quit)

    # --- drag vs click ---
    def _press(self, e):
        if self.busy:                       # mouse-down while busy = stop instantly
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
            self._drag = (x0, y0, wx, wy, True)
            self.root.geometry(f"+{wx + dx}+{wy + dy}")

    def _release(self, e):
        drag = self._drag
        self._drag = None
        if drag is None or drag[4]:         # interrupt-press or a real drag
            return
        self._log("orb clicked")
        self.activate()

    def _menu(self, e):
        self.menu.tk_popup(e.x_root, e.y_root)

    # --- the built-in eye: drag to move, click (no drag) to look ---
    def _eye_press(self, e):
        self._drag = (e.x_root, e.y_root, self.root.winfo_x(),
                      self.root.winfo_y(), False)

    def _eye_release(self, e):
        drag = self._drag
        self._drag = None
        if drag is None or drag[4]:     # a real drag, not a click
            return
        self._log("eye clicked")
        self._look()

    # --- animation loop (main thread) ---
    def _animate(self):
        t = time.time() - self._t0
        img = self.renderer.render(self.state, t, self.level)
        self._photo = ImageTk.PhotoImage(img)
        self.orb_label.config(image=self._photo)
        self._eye_photo = ImageTk.PhotoImage(render_eye(EYE, self.eye_state, t))
        self.eye_label.config(image=self._eye_photo)
        if self.cap_label.cget("text") != self.caption:
            self.cap_label.config(text=self.caption)
        if self.state == "speaking":
            self.level = 0.5 + 0.5 * abs(__import__("math").sin(t * 9))
        self.root.after(40, self._animate)

    # --- thread-safe confirm dialog (the 🛡 "Ask" path) ---
    def _confirm(self, name: str, args: dict) -> bool:
        res, done = {}, threading.Event()

        def ask():
            try:
                from tkinter import messagebox
                res["v"] = messagebox.askyesno(
                    "Jarvis - allow this action?",
                    f"Allow Jarvis to run:\n\n{name}\n{json.dumps(args)[:300]}",
                    parent=self.root)
            except Exception:
                res["v"] = False
            finally:
                done.set()

        try:
            self.root.after(0, ask)
        except Exception:
            return False
        done.wait(timeout=120)
        return bool(res.get("v", False))

    # --- warm up brain + STT so the first interaction is instant ---
    def _warm_up(self):
        def work():
            try:
                if self.daemon and self.daemon.stt:
                    self.daemon.stt._ensure()
            except Exception:
                pass
            self.session.warm_up()       # emits 'ready' (handled in _on_event)
        threading.Thread(target=work, daemon=True).start()

    # --- actions ---
    def activate(self):
        if self.state == "loading":
            return
        # If Jarvis just offered a capability, a click means "yes, do it".
        if self.session.has_pending:
            self.caption = "On it..."
            self.session.accept()
            return
        if self.busy:
            return
        if not self.session.has_voice:
            self.caption = "No mic — use 'Type to Jarvis' (right-click)."
            return
        self.session.listen_async()

    def interrupt(self):
        if not self.busy:
            return
        self._log("interrupt requested")
        self.session.stop_speaking()
        self.busy = False
        self.state, self.caption = "idle", "Stopped. Click me to talk"

    def _look(self):
        if self.busy:
            return
        self.eye_state = "looking"
        self.session.see_async()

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
                self.session.submit_async(text)
        entry.bind("<Return>", send)
        tk.Button(win, text="Send", command=send).pack(pady=(2, 10))

    # --- kernel events -> orb state/caption (runs on worker threads) ---
    def _on_event(self, ev: dict):
        t = ev.get("type")
        if t == "ready":
            self.state, self.busy = "idle", False
            name = self.jarvis.state.get("user_name")
            self.caption = (f"Hi {name} — click me to talk" if name
                            else "Click me to talk")
            if self.greet and self.daemon and self.daemon.tts and ev.get("greeting"):
                try:
                    self.daemon.tts.speak(ev["greeting"])
                except Exception:
                    pass
        elif t == "user":
            self._reply = ""
            self.busy, self.state = True, "thinking"
            self.caption = f"You: {ev.get('text','')[:140]}"
        elif t == "status":
            st = ev.get("state")
            self.busy = True
            self.state = "listening" if st == "listening" else "thinking"
            self.caption = ev.get("text") or "Working..."
            if st == "looking":
                self.eye_state = "looking"
        elif t == "tool":
            self.state = "thinking"
            self.caption = f"using {ev.get('name')}..."
        elif t == "delta":
            self._reply += ev.get("text", "")
            self.state = "speaking"
            self.caption = f"Jarvis: {self._reply[:160]}"
        elif t == "assistant":
            self.caption = f"Jarvis: {(ev.get('text') or '')[:160]}"
            self.state, self.busy = "speaking", False
            if ev.get("mode") == "vision":
                bad = str(ev.get("text") or "").startswith("ERROR")
                self.eye_state = "error" if bad else "done"
                threading.Timer(2.0, self._eye_to_idle).start()
            threading.Timer(1.2, self._to_idle).start()
        elif t == "suggest":
            self.busy, self.state = False, "idle"
            self.caption = f"{ev.get('offer','')}  (click = yes)"
        elif t == "proactive":
            kind = "Briefing" if ev.get("kind") == "briefing" else "Reminder"
            self.caption = f"[{kind}] {(ev.get('text') or '')[:150]}"
            self.state = "speaking"
            threading.Timer(1.2, self._to_idle).start()
        elif t == "notice":
            self.caption = ev.get("text", "")
            self.busy = False
            threading.Timer(0.8, self._to_idle).start()
        elif t == "error":
            self.state, self.busy = "error", False
            self.caption = (ev.get("text") or "error")[:140]
            if self.eye_state == "looking":
                self.eye_state = "error"
                threading.Timer(2.0, self._eye_to_idle).start()
        elif t == "action_policy":
            self.caption = f"Computer actions: {ev.get('policy')}"

    def _to_idle(self):
        if not self.busy and self.state in ("speaking", "error"):
            self.state = "idle"

    def _eye_to_idle(self):
        if self.eye_state in ("done", "error"):
            self.eye_state = "idle"

    def quit(self):
        try:
            self.session.shutdown()
        except Exception:
            pass
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def run_orb(jarvis, config, greet: bool = True):
    from ..daemon import build_voice_daemon
    try:
        daemon = build_voice_daemon(jarvis, config, speak_replies=False)
    except Exception:
        daemon = None
    JarvisOrb(jarvis, daemon=daemon, greet=greet).run()
