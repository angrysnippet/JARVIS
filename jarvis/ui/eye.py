"""Floating Jarvis Eye — a desktop icon you click to show Jarvis your screen.

A small, frameless, always-on-top eye sits on your desktop (next to the orb). Open
whatever page/app you want, click the eye: it hides itself, captures the screen,
asks the local vision model, then shows + speaks what Jarvis sees. Drag to move,
right-click for options (custom question, speak toggle, quit).

Tkinter + Pillow (already used by the orb), no new dependency.
"""
from __future__ import annotations

import math
import threading
import time
import tkinter as tk

from PIL import Image, ImageDraw, ImageTk

EYE = 150                     # eye image size (px)
CAPTION_H = 150               # caption area height below the eye
TRANSPARENT = "black"


def render_eye(size: int, state: str, t: float) -> Image.Image:
    """Draw the eye on a black (keyed-transparent) background."""
    img = Image.new("RGB", (size, size), TRANSPARENT)
    d = ImageDraw.Draw(img)
    c = size / 2
    # socket disc
    r = size * 0.46
    d.ellipse([c - r, c - r, c + r, c + r], fill=(17, 24, 39))
    ring = {"idle": (37, 99, 235), "looking": (56, 160, 246),
            "done": (34, 197, 94), "error": (239, 68, 68)}.get(state, (37, 99, 235))
    d.ellipse([c - r, c - r, c + r, c + r], outline=ring, width=3)
    # almond white
    ew, eh = size * 0.34, size * 0.20
    d.ellipse([c - ew, c - eh, c + ew, c + eh], fill=(229, 231, 235))
    # iris + pupil (pupil drifts subtly while looking)
    dx = math.sin(t * 2.2) * size * 0.05 if state == "looking" else 0
    ir = size * 0.13
    d.ellipse([c + dx - ir, c - ir, c + dx + ir, c + ir], fill=ring)
    pr = size * 0.06
    d.ellipse([c + dx - pr, c - pr, c + dx + pr, c + pr], fill=(10, 14, 22))
    d.ellipse([c + dx - pr * 0.4, c - pr * 0.7,
               c + dx + pr * 0.1, c - pr * 0.2], fill=(255, 255, 255))
    # scanning ring while looking
    if state == "looking":
        p = (t * 1.5) % 1.0
        rr = r * (0.4 + p * 0.7)
        a = int(180 * (1 - p))
        col = tuple(int(x * (a / 255) + 11 * (1 - a / 255)) for x in (56, 160, 246))
        d.ellipse([c - rr, c - rr, c + rr, c + rr], outline=col, width=2)
    return img


class JarvisEye:
    def __init__(self, jarvis, daemon=None):
        self.jarvis = jarvis
        self.daemon = daemon            # for TTS (optional)
        self.state = "idle"
        self.caption = "Click me, then I'll read your screen"
        self.speak = True
        self.busy = False
        self._t0 = time.time()
        self._photo = None
        self._drag = None
        self._build()
        self._animate()

    def _build(self):
        self.root = tk.Tk()
        self.root.title("Jarvis Eye")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        try:
            self.root.attributes("-transparentcolor", TRANSPARENT)
        except tk.TclError:
            pass
        self.root.config(bg=TRANSPARENT)

        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w, h = EYE, EYE + CAPTION_H
        # sit to the left of where the orb usually is (bottom-right)
        self.root.geometry(f"{w}x{h}+{sw - w - 300}+{sh - h - 80}")

        self.eye_label = tk.Label(self.root, bg=TRANSPARENT, bd=0,
                                  highlightthickness=0, cursor="hand2")
        self.eye_label.place(x=0, y=0, width=EYE, height=EYE)
        self.cap_label = tk.Label(self.root, bg=TRANSPARENT, fg="#e5e7eb",
                                  font=("Segoe UI", 9), wraplength=EYE + 120,
                                  justify="center")
        self.cap_label.place(x=-60, y=EYE, width=EYE + 120, height=CAPTION_H)

        for wdg in (self.eye_label,):
            wdg.bind("<ButtonPress-1>", self._press)
            wdg.bind("<B1-Motion>", self._move)
            wdg.bind("<ButtonRelease-1>", self._release)
            wdg.bind("<Button-3>", self._menu)
            wdg.bind("<Double-Button-1>", lambda e: self.look())
        self.root.bind("<Escape>", lambda e: self.quit())

        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label="👁  What's on my screen?", command=self.look)
        self.menu.add_command(label="Ask about screen…", command=self._ask_dialog)
        self.menu.add_separator()
        self.menu.add_command(label="Toggle speak", command=self._toggle_speak)
        self.menu.add_command(label="Quit", command=self.quit)

    # drag vs click
    def _press(self, e):
        self._drag = (e.x_root, e.y_root, self.root.winfo_x(), self.root.winfo_y(), False)

    def _move(self, e):
        if not self._drag:
            return
        x0, y0, wx, wy, _ = self._drag
        dx, dy = e.x_root - x0, e.y_root - y0
        if abs(dx) > 4 or abs(dy) > 4:
            self._drag = (x0, y0, wx, wy, True)
            self.root.geometry(f"+{wx + dx}+{wy + dy}")

    def _release(self, e):
        moved = self._drag and self._drag[4]
        self._drag = None
        if not moved:
            self.look()

    def _menu(self, e):
        self.menu.tk_popup(e.x_root, e.y_root)

    def _animate(self):
        t = time.time() - self._t0
        img = render_eye(EYE, self.state, t)
        self._photo = ImageTk.PhotoImage(img)
        self.eye_label.config(image=self._photo)
        if self.cap_label.cget("text") != self.caption:
            self.cap_label.config(text=self.caption)
        self.root.after(60, self._animate)

    # the look turn
    def look(self, question: str | None = None):
        if self.busy:
            return
        threading.Thread(target=self._look, args=(question,), daemon=True).start()

    def _look(self, question):
        self.busy = True
        try:
            self.state = "looking"
            self.caption = "Looking at your screen…"
            # hide self so the eye isn't in the screenshot, then capture
            self.root.after(0, self.root.withdraw)
            time.sleep(0.25)
            from ..core.screen import capture_png
            try:
                png = capture_png()
            finally:
                self.root.after(0, self.root.deiconify)
            from ..brain.vision_llm import LocalVision
            local = self.jarvis.config.get("brain", "local", default={})
            vis = LocalVision(
                local.get("endpoint", "http://localhost:11434/api/chat"),
                self.jarvis.config.get("brain", "vision", "model", default="qwen2.5vl:3b"))
            if not vis.has_model():
                self.state, self.caption = "error", "vision model missing — run: ollama pull qwen2.5vl:3b"
                return
            prompt = question or (
                "Look at this screen and tell me concisely what's on it and anything I "
                "likely need help with (errors, problems, next steps).")
            out = vis.see(prompt, png)
            self.state = "done"
            self.caption = out[:400] + ("…" if len(out) > 400 else "")
            if self.speak and self.daemon and self.daemon.tts and not out.startswith("ERROR"):
                self.daemon.tts.speak(out)
        except Exception as e:
            self.state, self.caption = "error", str(e)[:160]
        finally:
            self.busy = False
            time.sleep(0.3)
            if self.state != "error":
                self.state = "idle"

    def _ask_dialog(self):
        win = tk.Toplevel(self.root)
        win.title("Ask about your screen")
        win.attributes("-topmost", True)
        tk.Label(win, text="What should I look for?").pack(padx=10, pady=(10, 2))
        entry = tk.Entry(win, width=44)
        entry.pack(padx=10, pady=4)
        entry.focus_set()

        def go(_=None):
            q = entry.get().strip()
            win.destroy()
            if q:
                self.look(q)
        entry.bind("<Return>", go)
        tk.Button(win, text="Look", command=go).pack(pady=(2, 10))

    def _toggle_speak(self):
        self.speak = not self.speak
        self.caption = f"Speak {'on' if self.speak else 'off'}"

    def quit(self):
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def run_eye(jarvis, config):
    daemon = None
    try:
        from ..daemon import build_voice_daemon
        daemon = build_voice_daemon(jarvis, config, speak_replies=True)
    except Exception:
        daemon = None
    JarvisEye(jarvis, daemon=daemon).run()
