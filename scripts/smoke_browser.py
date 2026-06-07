"""Smoke test for the browser 'hands' — real Chromium + registry dispatch.

Run: python scripts/smoke_browser.py   (PYTHONPATH=. or run from repo root)
Requires: pip install playwright && python -m playwright install chromium
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jarvis.tools.audit import AuditLog
from jarvis.tools.browser import BrowserTool
from jarvis.tools.filesystem import FileSystemTool
from jarvis.tools.registry import ToolRegistry
from jarvis.tools.web import WebTool

WORKSPACE = Path("data/workspace").resolve()
WORKSPACE.mkdir(parents=True, exist_ok=True)


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        raise SystemExit(1)


def main() -> int:
    b = BrowserTool(workspace=WORKSPACE)
    check("playwright available", b.available())

    nav = b.navigate("example.com")
    check("navigate example.com", "Example Domain" in nav, nav.splitlines()[0][:60])

    body = b.read()
    check("read body text", "example domain" in body.lower() and "examples" in body.lower())

    links = b.links()
    check("list links", "http" in links, links.splitlines()[0][:60])

    shot = b.screenshot("browser_smoke.png")
    png = WORKSPACE / "browser_smoke.png"
    check("screenshot saved", png.exists() and png.stat().st_size > 1000,
          f"{png.stat().st_size if png.exists() else 0} bytes")
    b.close()

    # Now prove the same hands work through the registry the brain actually uses.
    reg = ToolRegistry(
        fs=FileSystemTool(WORKSPACE),
        web=WebTool(),
        audit=AuditLog(Path("data/audit.log")),
        confirm_fn=lambda name, args: True,   # auto-confirm destructive in this test
        mode="personal",
    )
    names = {t["name"] for t in reg.anthropic_schemas()}
    for expected in ("browser_navigate", "browser_read", "browser_links",
                     "browser_click", "browser_type", "browser_screenshot"):
        check(f"registry exposes {expected}", expected in names)

    out = reg.dispatch("browser_navigate", {"url": "https://example.com"})
    check("registry dispatch navigate", "Example Domain" in out)
    reg.browser.close()

    print("\nALL BROWSER SMOKE TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
