"""Animated voice-assistant orb renderer (numpy + Pillow).

Renders a glowing circular orb on a black background (the window keys black out
to transparent, so the orb floats). The look changes with assistant state:

  idle      soft blue, slow gentle breathing pulse
  listening bright cyan, faster pulse + an outer ring
  thinking  purple, a rotating arc sweeping around the orb
  speaking  teal, lively multi-frequency pulse (like a voice waveform)

Frames are produced as PIL RGB images; the window converts them to PhotoImage.
"""
from __future__ import annotations

import math

import numpy as np
from PIL import Image

# State -> (core RGB, accent RGB)
PALETTE = {
    "idle":      ((56, 122, 246), (96, 165, 250)),
    "loading":   ((100, 116, 139), (148, 163, 184)),
    "listening": ((34, 211, 238), (165, 243, 252)),
    "thinking":  ((167, 139, 250), (216, 180, 254)),
    "speaking":  ((45, 212, 191), (153, 246, 228)),
    "error":     ((239, 68, 68), (252, 165, 165)),
}


class OrbRenderer:
    def __init__(self, size: int = 240):
        self.size = size
        cx = cy = (size - 1) / 2.0
        yy, xx = np.mgrid[0:size, 0:size]
        # Normalised radius: 0 at centre, ~1 at the window edge.
        self.dist = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2) / (size / 2.0)
        self.ang = np.arctan2(yy - cy, xx - cx)  # -pi..pi

    def render(self, state: str, t: float, level: float = 0.0) -> Image.Image:
        core_rgb, accent_rgb = PALETTE.get(state, PALETTE["idle"])
        core = np.asarray(core_rgb, dtype=np.float32)
        accent = np.asarray(accent_rgb, dtype=np.float32)
        d = self.dist

        # --- breathing pulse: base orb radius oscillates ---
        if state == "listening":
            r = 0.52 + 0.05 * math.sin(t * 5.0)
        elif state == "speaking":
            r = 0.50 + 0.06 * math.sin(t * 7.0) + 0.04 * math.sin(t * 13.0) \
                + 0.10 * level
        elif state == "thinking":
            r = 0.50 + 0.02 * math.sin(t * 4.0)
        elif state == "loading":
            r = 0.46 + 0.015 * math.sin(t * 3.0)
        else:  # idle
            r = 0.48 + 0.03 * math.sin(t * 1.8)
        r = float(max(0.2, min(0.7, r)))

        # --- solid-ish core with a soft edge ---
        core_mask = np.clip(1.0 - d / r, 0.0, 1.0) ** 1.4

        # --- outer glow halo ---
        glow = np.exp(-((d - r) * 4.5) ** 2)
        glow[d < r] = 0.0  # halo only outside the core

        img = (core[None, None, :] * core_mask[..., None]
               + accent[None, None, :] * glow[..., None] * 0.7)

        # --- listening: a crisp pulsing ring ---
        if state == "listening":
            ring_r = r + 0.10 + 0.04 * math.sin(t * 5.0)
            ring = np.exp(-((d - ring_r) * 16.0) ** 2)
            img += accent[None, None, :] * ring[..., None] * 0.8

        # --- thinking: a rotating bright arc ---
        if state == "thinking":
            sweep = (t * 3.0) % (2 * math.pi)
            da = np.abs(((self.ang - sweep + math.pi) % (2 * math.pi)) - math.pi)
            arc = np.exp(-(da * 1.6) ** 2)
            band = np.exp(-((d - r) * 10.0) ** 2)
            img += accent[None, None, :] * (arc * band)[..., None] * 1.1

        # --- bright specular highlight near the top for a 3D feel ---
        hl = np.exp(-(((self.dist) - 0.18) * 6.0) ** 2)
        img += np.array([255, 255, 255], np.float32)[None, None, :] \
            * hl[..., None] * 0.06 * core_mask[..., None]

        np.clip(img, 0, 255, out=img)
        return Image.fromarray(img.astype(np.uint8), "RGB")


def selftest(path: str = "data/workspace/temp/orb_preview.png") -> str:
    """Render a few states side by side to a PNG (headless verification)."""
    import os
    r = OrbRenderer(200)
    states = ["idle", "listening", "thinking", "speaking"]
    strip = Image.new("RGB", (200 * len(states), 200), (0, 0, 0))
    for i, s in enumerate(states):
        strip.paste(r.render(s, t=0.4, level=0.6), (i * 200, 0))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    strip.save(path)
    return path


if __name__ == "__main__":
    print("wrote", selftest())
