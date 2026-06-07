"""Make Jarvis feel installed: an app icon, a no-console launcher, and
Desktop / Start-Menu / Startup shortcuts (Windows).

The icon is generated from the orb itself. The launcher is a tiny .vbs that runs
the orb via pythonw (no black console window). Shortcuts are created with the
Windows Script Host COM API via PowerShell.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import numpy as np

from ..config import PROJECT_ROOT
from .orb_render import OrbRenderer


def make_icon(path: Path) -> Path:
    """Render a clean, vibrant orb sphere as a transparent .ico."""
    from PIL import Image
    size = 256
    d = OrbRenderer(size).dist                    # 0 centre .. 1 edge
    R = 0.78
    core = np.clip(1.0 - d / R, 0.0, 1.0)         # 1 centre -> 0 at radius R

    c_edge = np.array([37, 99, 235], np.float32)   # deep blue
    c_mid = np.array([56, 160, 246], np.float32)
    c_center = np.array([150, 220, 255], np.float32)
    t1 = np.clip(core * 1.6, 0, 1)[..., None]
    t2 = np.clip((core - 0.55) / 0.45, 0, 1)[..., None]
    rgb = (c_edge[None, None, :]
           + (c_mid - c_edge)[None, None, :] * t1
           + (c_center - c_mid)[None, None, :] * t2)

    # specular highlight (upper-left) for a 3D sphere feel
    yy, xx = np.mgrid[0:size, 0:size]
    hl = np.exp(-(((xx - size * 0.40) ** 2 + (yy - size * 0.34) ** 2)
                  / (2 * (size * 0.16) ** 2)))
    rgb += (np.array([255, 255, 255], np.float32)[None, None, :]
            * (hl * 0.5 * (core > 0))[..., None])

    alpha = np.clip(core * 4.0, 0.0, 1.0) * 255    # solid sphere, soft edge
    rgba = np.dstack([np.clip(rgb, 0, 255), alpha]).astype(np.uint8)
    out = Image.fromarray(rgba, "RGBA")
    path.parent.mkdir(parents=True, exist_ok=True)
    out.save(path, sizes=[(256, 256), (128, 128), (64, 64), (48, 48),
                          (32, 32), (16, 16)])
    return path


def make_eye_icon(path: Path) -> Path:
    """Render an eye-on-a-disc as a transparent .ico (distinct from the orb sphere)."""
    from PIL import Image, ImageDraw
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = size / 2
    r = size * 0.46
    d.ellipse([c - r, c - r, c + r, c + r], fill=(17, 24, 39, 255),
              outline=(37, 99, 235, 255), width=8)
    ew, eh = size * 0.34, size * 0.20
    d.ellipse([c - ew, c - eh, c + ew, c + eh], fill=(229, 231, 235, 255))
    ir = size * 0.13
    d.ellipse([c - ir, c - ir, c + ir, c + ir], fill=(56, 160, 246, 255))
    pr = size * 0.06
    d.ellipse([c - pr, c - pr, c + pr, c + pr], fill=(10, 14, 22, 255))
    d.ellipse([c - pr * 0.4, c - pr * 0.7, c + pr * 0.1, c - pr * 0.2],
              fill=(255, 255, 255, 255))
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, sizes=[(256, 256), (128, 128), (64, 64), (48, 48),
                          (32, 32), (16, 16)])
    return path


def _pythonw() -> str:
    exe = Path(sys.executable)
    candidate = exe.with_name("pythonw.exe")
    return str(candidate if candidate.exists() else exe)


def make_launcher(path: Path) -> Path:
    """Write a .vbs that launches the unified app with no console window."""
    pyw = _pythonw().replace('"', '""')
    root = str(PROJECT_ROOT).replace('"', '""')
    vbs = (
        'Set s = CreateObject("WScript.Shell")\r\n'
        f's.CurrentDirectory = "{root}"\r\n'
        f's.Run """{pyw}"" -m jarvis.cli app", 0, False\r\n'
    )
    path.write_text(vbs, encoding="utf-8")
    return path


def _create_shortcut(lnk: Path, target: str, args: str, icon: Path,
                     workdir: Path) -> None:
    ps = f"""
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut('{lnk}')
$sc.TargetPath = '{target}'
$sc.Arguments = '{args}'
$sc.IconLocation = '{icon}'
$sc.WorkingDirectory = '{workdir}'
$sc.WindowStyle = 7
$sc.Description = 'Jarvis voice assistant'
$sc.Save()
"""
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def install(desktop: bool = True, start_menu: bool = True,
            startup: bool = False) -> list[str]:
    """Create the icon, launcher, and shortcuts. Returns a list of what was made."""
    if os.name != "nt":
        raise RuntimeError("Desktop install is Windows-only.")

    assets = PROJECT_ROOT / "assets"
    icon = make_icon(assets / "jarvis.ico")
    # Point shortcuts straight at pythonw (no console window) instead of going
    # through a .vbs/wscript hop, which antivirus/SmartScreen often blocks
    # silently. A .vbs launcher is still written as an optional manual fallback.
    launcher = make_launcher(assets / "Jarvis.vbs")
    made = [f"icon: {icon}", f"launcher (fallback): {launcher}"]

    target = _pythonw()
    args = "-m jarvis.cli app"        # the single unified window (Decision #4)
    locations = []
    if desktop:
        locations.append(Path(os.path.expanduser("~/Desktop")) / "Jarvis.lnk")
    if start_menu:
        locations.append(Path(os.environ["APPDATA"]) /
                         "Microsoft/Windows/Start Menu/Programs/Jarvis.lnk")
    if startup:
        locations.append(Path(os.environ["APPDATA"]) /
                         "Microsoft/Windows/Start Menu/Programs/Startup/Jarvis.lnk")

    for lnk in locations:
        lnk.parent.mkdir(parents=True, exist_ok=True)
        _create_shortcut(lnk, target, args, icon, PROJECT_ROOT)
        made.append(f"shortcut: {lnk}")
    return made


def install_eye(desktop: bool = True, start_menu: bool = True) -> list[str]:
    """Create the floating-eye icon + shortcuts (target: `jarvis eye`)."""
    if os.name != "nt":
        raise RuntimeError("Desktop install is Windows-only.")
    assets = PROJECT_ROOT / "assets"
    icon = make_eye_icon(assets / "jarvis_eye.ico")
    made = [f"icon: {icon}"]
    target, args = _pythonw(), "-m jarvis.cli eye"
    locations = []
    if desktop:
        locations.append(Path(os.path.expanduser("~/Desktop")) / "Jarvis Eye.lnk")
    if start_menu:
        locations.append(Path(os.environ["APPDATA"]) /
                         "Microsoft/Windows/Start Menu/Programs/Jarvis Eye.lnk")
    for lnk in locations:
        lnk.parent.mkdir(parents=True, exist_ok=True)
        _create_shortcut(lnk, target, args, icon, PROJECT_ROOT)
        made.append(f"shortcut: {lnk}")
    return made
