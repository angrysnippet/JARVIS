"""Computer control ("computer use") — OS-level mouse + keyboard.

This is the hand that lets Jarvis operate ANY application, not just the browser:
move/click the pointer, type, press key combos, scroll, and grab the screen. It
is the highest-risk capability, so every *acting* method is registered as
destructive and runs only through the 🛡 permission gate (Ask/Always/Off) + audit
log. Built on pynput (already a dependency) + Pillow screen capture.

Honest limitation: reliable "see the screen then click the right thing" needs
strong vision + reasoning. On the local 8B + 3B vision it is slow and error-prone;
it gets dependable with the frontier brain opt-in.
"""
from __future__ import annotations

import time
from pathlib import Path


class ComputerTool:
    def __init__(self, workspace: Path):
        self.workspace = Path(workspace)
        self._mouse = None
        self._kb = None

    def _ensure(self) -> None:
        if self._mouse is None:
            from pynput.keyboard import Controller as KC
            from pynput.mouse import Controller as MC
            self._mouse = MC()
            self._kb = KC()

    # --- read-only ---
    def screen_size(self) -> str:
        try:
            from PIL import ImageGrab
            img = ImageGrab.grab()
            return f"{img.width}x{img.height}"
        except Exception as e:
            return f"ERROR: {e}"

    def mouse_position(self) -> str:
        self._ensure()
        return f"{self._mouse.position[0]},{self._mouse.position[1]}"

    def screen_grab(self, path: str = "screen.png") -> str:
        try:
            from ..core.screen import capture_png
            png = capture_png()
            p = self.workspace / path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(png)
            return f"saved screenshot to {path} ({len(png)} bytes)"
        except Exception as e:
            return f"ERROR: {e}"

    # --- acting (destructive, permission-gated) ---
    def mouse_move(self, x: int, y: int) -> str:
        self._ensure()
        try:
            self._mouse.position = (int(x), int(y))
            return f"moved pointer to {int(x)},{int(y)}"
        except Exception as e:
            return f"ERROR: {e}"

    def mouse_click(self, x=None, y=None, button: str = "left",
                    double: bool = False) -> str:
        from pynput.mouse import Button
        self._ensure()
        try:
            if x is not None and y is not None:
                self._mouse.position = (int(x), int(y))
                time.sleep(0.06)
            b = {"left": Button.left, "right": Button.right,
                 "middle": Button.middle}.get(button, Button.left)
            self._mouse.click(b, 2 if double else 1)
            return f"clicked {button}{' x2' if double else ''} at {self._mouse.position}"
        except Exception as e:
            return f"ERROR: {e}"

    def mouse_scroll(self, dy: int = -3, dx: int = 0) -> str:
        self._ensure()
        try:
            self._mouse.scroll(int(dx), int(dy))
            return f"scrolled dx={dx} dy={dy}"
        except Exception as e:
            return f"ERROR: {e}"

    def type_text(self, text: str) -> str:
        self._ensure()
        try:
            self._kb.type(str(text))
            return f"typed {len(str(text))} chars"
        except Exception as e:
            return f"ERROR: {e}"

    def press_key(self, keys: str) -> str:
        """Press a key or combo, e.g. 'enter', 'ctrl+c', 'alt+tab', 'win+r'."""
        from pynput.keyboard import Key
        self._ensure()
        special = {
            "enter": Key.enter, "return": Key.enter, "tab": Key.tab,
            "esc": Key.esc, "escape": Key.esc, "space": Key.space,
            "backspace": Key.backspace, "delete": Key.delete, "del": Key.delete,
            "up": Key.up, "down": Key.down, "left": Key.left, "right": Key.right,
            "home": Key.home, "end": Key.end, "pageup": Key.page_up,
            "pagedown": Key.page_down, "ctrl": Key.ctrl, "control": Key.ctrl,
            "alt": Key.alt, "shift": Key.shift, "win": Key.cmd, "cmd": Key.cmd,
            "super": Key.cmd, "caps": Key.caps_lock,
            **{f"f{i}": getattr(Key, f"f{i}") for i in range(1, 13)},
        }
        names = [n.strip().lower() for n in str(keys).replace(" ", "").split("+")
                 if n.strip()]
        if not names:
            return "ERROR: no key given"
        try:
            resolved = [special.get(n, n) for n in names]
            if len(resolved) == 1:
                k = resolved[0]
                self._kb.press(k)
                self._kb.release(k)
            else:
                *mods, last = resolved
                for m in mods:
                    self._kb.press(m)
                self._kb.press(last)
                self._kb.release(last)
                for m in reversed(mods):
                    self._kb.release(m)
            return f"pressed {keys}"
        except Exception as e:
            return f"ERROR: {e}"
