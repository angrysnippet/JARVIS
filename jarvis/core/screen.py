"""Screen capture (Layer 1, perception) — Jarvis's eyes.

Captures the screen ONLY when explicitly invoked (a command or an orb button), so
the user is always in control: it never watches passively. Uses Pillow's ImageGrab
(already installed, no new dependency) and downscales before sending to the vision
model so inference stays fast and the token cost stays low.
"""
from __future__ import annotations

import io

MAX_WIDTH = 1280          # downscale wide screens; plenty for reading UI/code


def screen_capture_available() -> bool:
    try:
        from PIL import ImageGrab  # noqa: F401
        return True
    except Exception:
        return False


def capture_png(max_width: int = MAX_WIDTH, bbox: tuple | None = None) -> bytes:
    """Grab the screen (or a region) and return downscaled PNG bytes.

    bbox = (left, top, right, bottom) to capture a region; None = full screen.
    Raises RuntimeError if capture isn't available (no display / Pillow missing).
    """
    try:
        from PIL import ImageGrab
    except Exception as e:
        raise RuntimeError("screen capture needs Pillow (PIL.ImageGrab).") from e
    try:
        img = ImageGrab.grab(bbox=bbox)
    except Exception as e:
        raise RuntimeError(f"could not capture the screen: {e}") from e
    if img.mode != "RGB":
        img = img.convert("RGB")
    if max_width and img.width > max_width:
        h = int(img.height * max_width / img.width)
        img = img.resize((max_width, h))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
