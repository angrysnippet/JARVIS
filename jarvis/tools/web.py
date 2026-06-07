"""Web tools — fetch a URL and search the web, both free by default.

web_fetch uses requests + a crude HTML-to-text reduction. web_search uses Tavily
when TAVILY_API_KEY is set (better quality), otherwise falls back to DuckDuckGo's
HTML endpoint — no key required, so search works out of the box and free.
"""
from __future__ import annotations

import html as _html
import re
import urllib.parse

import requests


class WebTool:
    def __init__(self, tavily_api_key: str | None = None,
                 timeout: int = 20, max_chars: int = 12000):
        self.tavily_api_key = tavily_api_key
        self.timeout = timeout
        self.max_chars = max_chars

    def fetch(self, url: str) -> str:
        try:
            resp = requests.get(
                url,
                timeout=self.timeout,
                headers={"User-Agent": "PersonalJarvis/0.1 (+local assistant)"},
            )
            resp.raise_for_status()
        except requests.RequestException as e:
            return f"ERROR fetching {url}: {e}"

        text = resp.text
        ctype = resp.headers.get("content-type", "")
        if "html" in ctype or text.lstrip().lower().startswith("<!doctype html"):
            text = self._html_to_text(text)
        if len(text) > self.max_chars:
            text = text[: self.max_chars] + "\n...[truncated]"
        return text

    @staticmethod
    def _html_to_text(html: str) -> str:
        html = re.sub(r"(?is)<(script|style|noscript).*?</\1>", " ", html)
        html = re.sub(r"(?is)<br\s*/?>", "\n", html)
        html = re.sub(r"(?is)</(p|div|li|h[1-6]|tr)>", "\n", html)
        text = re.sub(r"(?s)<[^>]+>", " ", html)
        text = re.sub(r"&nbsp;", " ", text)
        text = re.sub(r"&amp;", "&", text)
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
        return text.strip()

    def search(self, query: str, max_results: int = 5) -> str:
        if self.tavily_api_key:
            return self._tavily_search(query, max_results)
        return self._duckduckgo_search(query, max_results)

    def _tavily_search(self, query: str, max_results: int) -> str:
        try:
            resp = requests.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": self.tavily_api_key,
                    "query": query,
                    "max_results": max_results,
                },
                timeout=self.timeout,
            )
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as e:
            return f"ERROR searching '{query}': {e}"

        results = data.get("results", [])
        if not results:
            return f"No results for '{query}'."
        lines = []
        for r in results:
            lines.append(f"- {r.get('title','(no title)')}\n  {r.get('url','')}\n"
                         f"  {r.get('content','')[:300]}")
        return "\n".join(lines)

    # DuckDuckGo HTML endpoint — free, no API key. Parsed with regex (no extra
    # dependency). Used automatically when no Tavily key is set.
    _DDG_LINK = re.compile(
        r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S)
    _DDG_SNIP = re.compile(
        r'class="result__snippet"[^>]*>(.*?)</a>', re.S)

    @staticmethod
    def _clean(s: str) -> str:
        return _html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()

    @classmethod
    def _ddg_real_url(cls, href: str) -> str:
        # DDG wraps links as /l/?uddg=<encoded>. Decode back to the real URL.
        if "uddg=" in href:
            q = urllib.parse.urlparse(href).query
            params = urllib.parse.parse_qs(q)
            if "uddg" in params:
                return params["uddg"][0]
        return href if href.startswith("http") else "https:" + href

    def _duckduckgo_search(self, query: str, max_results: int) -> str:
        try:
            resp = requests.post(
                "https://html.duckduckgo.com/html/",
                data={"q": query},
                headers={"User-Agent": "Mozilla/5.0 (PersonalJarvis/0.1)"},
                timeout=self.timeout,
            )
            resp.raise_for_status()
        except requests.RequestException as e:
            return f"ERROR searching '{query}': {e}"

        links = self._DDG_LINK.findall(resp.text)
        snips = self._DDG_SNIP.findall(resp.text)
        results = []
        for i, (href, title) in enumerate(links[:max_results]):
            title = self._clean(title)
            if not title:
                continue
            url = self._ddg_real_url(href)
            snip = self._clean(snips[i]) if i < len(snips) else ""
            results.append(f"- {title}\n  {url}\n  {snip[:300]}")
        if not results:
            return f"No results for '{query}'."
        return "\n".join(results)
