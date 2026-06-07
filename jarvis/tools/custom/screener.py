"""Screener.in tool (scaffold).

Looks up listed Indian companies / financials for a query. Requires Screener
access. Ships disabled — returns a clear message until SCREENER_API_KEY (or a
session cookie) is set, then a real client can be implemented here.
"""
from __future__ import annotations

from .base import CustomDataTool


class ScreenerTool(CustomDataTool):
    name = "screener"
    requires_env = ("SCREENER_API_KEY",)

    def search(self, query: str) -> str:
        if not self.available():
            return f"ERROR: {self._unconfigured_msg()}"
        # TODO: implement the authenticated Screener.in lookup (players, market
        # cap range, segment disclosure). Scaffolded for Phase 6 build-out.
        return (f"ERROR: screener search for {query!r} not yet implemented "
                f"(credentials present).")
