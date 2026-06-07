"""The unified Jarvis window — a thin PyWebView client over the kernel.

This is *the* surface (UNIFIED_PLATFORM_PLAN.md Phase 5): one window, plus a
system-tray presence and a global hotkey so Jarvis is always one action away.

It owns no conversation logic. It renders the HTML frontend (`web/index.html`),
forwards user input to `JarvisSession.submit`, pushes kernel events into the
page, and supplies a native confirm dialog for destructive tools.

Surface behaviour:
  * Closing the window HIDES it to the tray (the kernel keeps running); the tray
    menu's Quit really exits.
  * Left-click the tray icon, or press Ctrl+Alt+J anywhere, to summon the window.
Tray/hotkey are best-effort: if pystray/pynput are missing the app still runs as
a plain window.
"""
from __future__ import annotations

import json
from pathlib import Path

from ..app import Jarvis
from ..kernel import JarvisSession

_WEB = Path(__file__).parent / "web" / "index.html"
HOTKEY = "<ctrl>+<alt>+j"


class _Api:
    """Methods exposed to JavaScript as ``window.pywebview.api.*``."""

    def __init__(self) -> None:
        self.session: JarvisSession | None = None

    def ready(self):
        if self.session:
            self.session.warm_up()
        return True

    def send(self, text: str):
        if self.session and text and text.strip():
            self.session.submit_async(text.strip())
        return True

    def listen(self):
        """🎤 — record one spoken utterance and run it through the kernel."""
        if self.session:
            self.session.listen_async()
        return True

    def see(self, question: str | None = None):
        """👁 — let Jarvis look at the screen."""
        if self.session:
            self.session.see_async(question or None)
        return True

    def set_speak(self, enabled: bool):
        """🔊 — toggle speaking replies aloud."""
        if self.session:
            self.session.set_speak(bool(enabled))
        return True

    def set_mode(self, mode: str):
        """Switch Personal/Pure (explicit only)."""
        if self.session:
            return self.session.set_mode(mode)
        return mode

    def set_action_policy(self, policy: str):
        """🛡 — ask / always / off for computer actions."""
        if self.session:
            return self.session.set_action_policy(policy)
        return policy

    def accept(self):
        """Run the capability Jarvis just offered."""
        if self.session:
            self.session.accept()
        return True

    def decline(self):
        if self.session:
            self.session.decline()
        return True

    def stop(self):
        """Stop whatever Jarvis is saying."""
        if self.session:
            self.session.stop_speaking()
        return True

    def history_list(self, limit: int = 50):
        """Past conversations (most recent first) for the History panel."""
        if self.session:
            return self.session.history_list(int(limit or 50))
        return []

    def history_get(self, session_id: str):
        """Full transcript of one past conversation."""
        if self.session and session_id:
            return self.session.history_get(session_id)
        return None


def _tray_image():
    """A small blue orb for the tray icon (PIL Image)."""
    from PIL import Image, ImageDraw
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([6, 6, size - 6, size - 6], fill=(37, 99, 235, 255))
    d.ellipse([18, 16, 40, 38], fill=(150, 220, 255, 180))   # highlight
    return img


def _start_tray(on_show, on_quit):
    """Run a tray icon in its own thread. Returns the icon (or None)."""
    try:
        import pystray
        menu = pystray.Menu(
            pystray.MenuItem("Show Jarvis", lambda i, it: on_show(), default=True),
            pystray.MenuItem("Quit", lambda i, it: on_quit()),
        )
        icon = pystray.Icon("jarvis", _tray_image(), "Jarvis", menu)
        icon.run_detached()
        return icon
    except Exception:
        return None


def _start_hotkey(on_show):
    """Global Ctrl+Alt+J -> summon the window. Returns the listener (or None)."""
    try:
        from pynput import keyboard
        gh = keyboard.GlobalHotKeys({HOTKEY: on_show})
        gh.start()
        return gh
    except Exception:
        return None


def run_app(jarvis: Jarvis, *, greet: bool = True,
            tray: bool = True, hotkey: bool = True) -> None:
    import webview

    api = _Api()
    window = webview.create_window(
        "Jarvis",
        url=str(_WEB),
        js_api=api,
        width=480,
        height=760,
        min_size=(380, 480),
        background_color="#0b0f17",
    )

    def on_event(ev: dict) -> None:
        try:
            window.evaluate_js(f"window.jarvisEvent({json.dumps(ev)})")
        except Exception:
            pass

    def confirm_fn(name: str, args: dict) -> bool:
        detail = json.dumps(args)[:300]
        msg = f"Allow Jarvis to run '{name}'?\n\n{detail}"
        try:
            return bool(window.evaluate_js(f"confirm({json.dumps(msg)})"))
        except Exception:
            return False

    # Build the voice components (best-effort: heavy deps load lazily on use;
    # if voice isn't available the window still works as text + screen-vision).
    daemon = None
    try:
        from ..daemon import build_voice_daemon
        daemon = build_voice_daemon(jarvis, jarvis.config, speak_replies=False)
    except Exception:
        daemon = None

    session = JarvisSession(jarvis, on_event=on_event, daemon=daemon)
    session.set_confirm(confirm_fn)
    session.start_proactive()    # briefing + reminders fire themselves
    api.session = session

    state = {"quitting": False, "tray": None, "hotkey": None}

    def show_window():
        try:
            window.show()
            window.restore()
            window.evaluate_js(
                "var i=document.getElementById('input'); if(i){i.focus();}")
        except Exception:
            pass

    def do_quit():
        state["quitting"] = True
        for k in ("tray", "hotkey"):
            try:
                if state[k]:
                    state[k].stop()
            except Exception:
                pass
        try:
            window.destroy()
        except Exception:
            pass

    def on_closing():
        # Hide to tray instead of quitting (kernel keeps running). Returning
        # False cancels the close; tray Quit sets quitting=True to allow it.
        if state["quitting"] or not state["tray"]:
            return True
        window.hide()
        return False

    window.events.closing += on_closing
    window.events.closed += lambda: session.shutdown()

    if tray:
        state["tray"] = _start_tray(show_window, do_quit)
    if hotkey:
        state["hotkey"] = _start_hotkey(show_window)

    webview.start()
