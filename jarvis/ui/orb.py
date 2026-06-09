"""Floating Jarvis orb — a circular, frameless, always-on-top assistant.

A glowing animated orb sits on your desktop. It is now a THIN CLIENT of the
kernel (JarvisSession), so clicking/talking gives it everything the main app has:
streaming replies, screen-vision (👁), web/browser/shell tools, OS mouse+keyboard
control, and the 🛡 permission gate. Click to talk, right-click for the menu
(type, look at screen, action permissions), drag to move. Click while it's busy
to stop it.

The eye is built right IN: normally the orb is just a glowing orb, but when Jarvis
is asked to look at the screen it opens an eye in the orb's centre — the lids part,
the eyeball scans around as it reads, and it blinks — then closes back to a plain
orb when it's done. Driven entirely by the kernel's vision state.
"""
from __future__ import annotations

import json
import math
import threading
import time
import tkinter as tk

from PIL import Image, ImageChops, ImageDraw, ImageTk

from ..kernel import JarvisSession
from .orb_render import OrbRenderer

ORB = 240                    # orb image size (px)
CAPTION_H = 84               # caption area height below the orb
TRANSPARENT = "black"        # this colour is keyed out to transparency

# Iris colour while the eye is open, by vision state.
EYE_IRIS = {
    "looking": (96, 178, 255),   # bright blue while scanning
    "done":    (52, 211, 153),   # green when it's read the screen
    "error":   (248, 113, 113),  # red on failure
}


def render_eye_overlay(size: int, openness: float, lx: float, ly: float,
                       iris_rgb: tuple[int, int, int]) -> "Image.Image | None":
    """An eye to overlay on the orb's centre.

    ``openness`` 0..1 (0 = lids shut, eye gone), ``lx``/``ly`` in -1..1 give the
    gaze direction (so the eyeball can scan). Returns an RGBA image, or None when
    the eye is effectively closed (so the orb shows plain).
    """
    if openness <= 0.04:
        return None
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = size / 2.0
    ew = size * 0.33                       # eye half-width (horizontal)
    eh = size * 0.20 * openness            # half-height shrinks as the lids close
    ir = size * 0.16                       # iris radius
    lx = max(-1.0, min(1.0, lx))
    ly = max(-1.0, min(1.0, ly))
    ix = c + lx * (ew - ir * 0.7)          # iris travels within the eye
    iy = c + ly * (size * 0.05)

    # sclera (eye white) + faint rim for depth
    d.ellipse([c - ew, c - eh, c + ew, c + eh], fill=(236, 241, 250, 255))
    # iris, darker ring, pupil, highlight
    d.ellipse([ix - ir, iy - ir, ix + ir, iy + ir], fill=iris_rgb + (255,))
    ring = tuple(int(x * 0.62) for x in iris_rgb)
    d.ellipse([ix - ir, iy - ir, ix + ir, iy + ir], outline=ring + (255,), width=2)
    pr = ir * 0.46
    d.ellipse([ix - pr, iy - pr, ix + pr, iy + pr], fill=(9, 13, 21, 255))
    hr = pr * 0.5
    d.ellipse([ix - pr * 0.45 - hr, iy - pr * 0.55 - hr,
               ix - pr * 0.45 + hr, iy - pr * 0.55 + hr], fill=(255, 255, 255, 235))

    # Clip everything to the almond eye outline, so as the lids close (eh -> 0)
    # the eye narrows to a slit and vanishes — a natural blink/close.
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse([c - ew, c - eh, c + ew, c + eh], fill=255)
    img.putalpha(ImageChops.multiply(img.getchannel("A"), mask))
    return img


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
        self.eye_state = "idle"     # idle|looking|done|error (the in-orb eye)
        self._eye_open = 0.0        # animated 0..1 lid openness (eased)
        self._drag = None
        self._app_proc = None       # the full Jarvis app window, if launched from here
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
        w, h = ORB, ORB + CAPTION_H
        self.root.geometry(f"{w}x{h}+{sw - w - 40}+{sh - h - 80}")

        self.orb_label = tk.Label(self.root, bg=TRANSPARENT, bd=0,
                                  highlightthickness=0, cursor="hand2")
        self.orb_label.place(x=0, y=0, width=ORB, height=ORB)

        self.cap_label = tk.Label(self.root, bg=TRANSPARENT, fg="#e5e7eb",
                                  font=("Segoe UI", 10), wraplength=ORB - 10,
                                  justify="center")
        self.cap_label.place(x=0, y=ORB, width=ORB, height=CAPTION_H)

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
        self.menu.add_command(label="Look at my screen", command=self._look)
        actions = tk.Menu(self.menu, tearoff=0)
        for label, pol in (("Ask before each (default)", "ask"),
                           ("Always allow (this run)", "always"),
                           ("Off (no actions)", "off")):
            actions.add_command(label=label,
                                command=lambda p=pol: self.session.set_action_policy(p))
        self.menu.add_cascade(label="Computer actions", menu=actions)
        self.menu.add_separator()
        self.menu.add_command(label="Open Jarvis app", command=self._open_app)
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

    # --- animation loop (main thread) ---
    def _animate(self):
        t = time.time() - self._t0
        img = self.renderer.render(self.state, t, self.level)

        # The in-orb eye: ease the lids open while a look is happening, blink
        # periodically, and sweep the eyeball around as if scanning the screen.
        want_open = 1.0 if self.eye_state in ("looking", "done", "error") else 0.0
        self._eye_open += (want_open - self._eye_open) * 0.20
        blink = 1.0
        lx = ly = 0.0
        if self.eye_state == "looking":
            ph = t % 2.8                       # a quick blink every ~2.8s
            if ph < 0.18:
                blink = abs(math.cos(ph / 0.18 * math.pi))
            lx = 0.72 * math.sin(t * 1.6) + 0.18 * math.sin(t * 0.5 + 1.0)
            ly = 0.45 * math.sin(t * 1.1 + 0.6)
        open_now = self._eye_open * blink
        eye = render_eye_overlay(ORB, open_now, lx, ly,
                                 EYE_IRIS.get(self.eye_state, EYE_IRIS["looking"]))
        if eye is not None:
            img = img.convert("RGBA")
            img.alpha_composite(eye)
            img = img.convert("RGB")

        self._photo = ImageTk.PhotoImage(img)
        self.orb_label.config(image=self._photo)
        if self.cap_label.cget("text") != self.caption:
            self.cap_label.config(text=self.caption)
        if self.state == "speaking":
            self.level = 0.5 + 0.5 * abs(math.sin(t * 9))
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

    def _open_app(self):
        """Launch the full Jarvis app window as its own process. The orb keeps
        running; the app is a separate pywebview window (its own event loop), so
        it can't share this Tk process — we spawn it detached."""
        if self._app_proc is not None and self._app_proc.poll() is None:
            self.caption = "Jarvis app is already open."
            return
        import os
        import subprocess
        import sys
        from ..config import PROJECT_ROOT
        code = ("import sys; sys.argv=['jarvis', 'app']; "
                "from jarvis.cli import main; main()")
        try:
            kwargs = {"cwd": str(PROJECT_ROOT),
                      "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
            if os.name == "nt":          # detach so it outlives/decouples from the orb
                kwargs["creationflags"] = (subprocess.CREATE_NEW_PROCESS_GROUP
                                           | 0x00000008)  # DETACHED_PROCESS
            else:
                kwargs["start_new_session"] = True
            self._app_proc = subprocess.Popen([sys.executable, "-c", code], **kwargs)
            self.caption = "Opening Jarvis app..."
            self._log("launched Jarvis app")
        except Exception as e:
            self.caption = f"Couldn't open app: {str(e)[:80]}"
            self._log(f"open app failed: {e}")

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
