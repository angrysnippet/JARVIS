"""Browser automation (Layer 8) — a real, stateful Playwright session.

This is one of Jarvis's "hands": it drives a live Chromium across multiple tool
calls so the brain can navigate -> read -> click -> type -> extract like a person
would, not just fetch one page. The browser is launched lazily on first use and
kept open for the rest of the session (reused across dispatches).

Degrades gracefully: every method returns an ``ERROR: ...`` string (never raises)
so the tool executor can recover, and ``available()`` is False until you run
``pip install playwright`` and ``python -m playwright install chromium``.

Reliability note: an action layer is only as good as the brain driving it. Simple
"navigate and read" works on any model; multi-step form-filling/booking is much
more reliable on a frontier brain than on a small local one.
"""
from __future__ import annotations

MAX_TEXT = 4000  # cap returned page text so tool results stay manageable


def playwright_available() -> bool:
    try:
        import playwright  # noqa: F401
        return True
    except Exception:
        return False


def _clip(text: str) -> str:
    text = (text or "").strip()
    if len(text) > MAX_TEXT:
        return text[:MAX_TEXT] + f"\n... [truncated, {len(text)} chars total]"
    return text


class BrowserTool:
    """A persistent browser session. Methods return human/agent-readable strings."""

    def __init__(self, headless: bool = True, timeout_ms: int = 20000,
                 workspace=None):
        self.headless = headless
        self.timeout_ms = timeout_ms
        self.workspace = workspace          # for screenshots, kept in-workspace
        self._pw = None
        self._browser = None
        self._page = None

    def available(self) -> bool:
        return playwright_available()

    # --- lifecycle -------------------------------------------------------
    def _ensure(self) -> str | None:
        """Start the browser if needed. Returns an ERROR string, or None on success."""
        if not self.available():
            return ("ERROR: browser automation unavailable. Install with "
                    "`pip install playwright` and `python -m playwright install chromium`.")
        if self._page is not None:
            return None
        try:
            from playwright.sync_api import sync_playwright
            self._pw = sync_playwright().start()
            self._browser = self._pw.chromium.launch(headless=self.headless)
            self._page = self._browser.new_page()
            self._page.set_default_timeout(self.timeout_ms)
            return None
        except Exception as e:
            self.close()
            return f"ERROR starting browser: {type(e).__name__}: {e}"

    def close(self) -> str:
        for obj, meth in ((self._browser, "close"), (self._pw, "stop")):
            try:
                if obj is not None:
                    getattr(obj, meth)()
            except Exception:
                pass
        self._pw = self._browser = self._page = None
        return "browser closed."

    # --- actions ---------------------------------------------------------
    def navigate(self, url: str) -> str:
        err = self._ensure()
        if err:
            return err
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        try:
            self._page.goto(url, timeout=self.timeout_ms, wait_until="domcontentloaded")
            title = self._page.title()
            body = self._page.inner_text("body")
            return f"navigated to {self._page.url}\nTITLE: {title}\n\n{_clip(body)}"
        except Exception as e:
            return f"ERROR navigating {url}: {type(e).__name__}: {e}"

    def read(self, selector: str | None = None) -> str:
        err = self._ensure()
        if err:
            return err
        if self._page.url in ("about:blank", ""):
            return "ERROR: no page loaded. Call browser_navigate first."
        try:
            if selector:
                self._page.wait_for_selector(selector, timeout=self.timeout_ms)
                return _clip(self._page.inner_text(selector))
            return _clip(self._page.inner_text("body"))
        except Exception as e:
            return f"ERROR reading{' ' + selector if selector else ''}: {type(e).__name__}: {e}"

    def links(self, limit: int = 30) -> str:
        err = self._ensure()
        if err:
            return err
        try:
            anchors = self._page.eval_on_selector_all(
                "a[href]",
                "els => els.map(e => ({t: e.innerText.trim(), h: e.href}))"
                ".filter(x => x.t).slice(0, %d)" % limit,
            )
            if not anchors:
                return "no links found on the current page."
            return "\n".join(f"- {a['t'][:80]} -> {a['h']}" for a in anchors)
        except Exception as e:
            return f"ERROR listing links: {type(e).__name__}: {e}"

    def click(self, selector: str | None = None, text: str | None = None) -> str:
        err = self._ensure()
        if err:
            return err
        try:
            if selector:
                self._page.locator(selector).first.click(timeout=self.timeout_ms)
                target = selector
            elif text:
                self._page.get_by_text(text, exact=False).first.click(timeout=self.timeout_ms)
                target = f"text={text!r}"
            else:
                return "ERROR: click needs a selector or text."
            self._page.wait_for_load_state("domcontentloaded", timeout=self.timeout_ms)
            return f"clicked {target}. now at {self._page.url}\nTITLE: {self._page.title()}"
        except Exception as e:
            return f"ERROR clicking: {type(e).__name__}: {e}"

    def type_text(self, selector: str, text: str, submit: bool = False) -> str:
        err = self._ensure()
        if err:
            return err
        try:
            field = self._page.locator(selector).first
            field.fill(text, timeout=self.timeout_ms)
            if submit:
                field.press("Enter")
                self._page.wait_for_load_state("domcontentloaded", timeout=self.timeout_ms)
            return (f"typed into {selector}"
                    + (f", submitted. now at {self._page.url}" if submit else "."))
        except Exception as e:
            return f"ERROR typing into {selector}: {type(e).__name__}: {e}"

    def screenshot(self, path: str) -> str:
        err = self._ensure()
        if err:
            return err
        try:
            from .filesystem import resolve_within_workspace
            target = (resolve_within_workspace(self.workspace, path)
                      if self.workspace is not None else path)
            self._page.screenshot(path=str(target), full_page=True)
            return f"screenshot saved to {target}"
        except Exception as e:
            return f"ERROR taking screenshot: {type(e).__name__}: {e}"
