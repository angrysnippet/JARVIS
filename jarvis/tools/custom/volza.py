"""Volza customs-data tool (scaffold).

Pulls India import/export customs data for a product. Requires Volza access
(account/cookie or API). Ships disabled — returns a clear message until
VOLZA_API_KEY is set, then a real client can be implemented here.
"""
from __future__ import annotations

from .base import CustomDataTool


class VolzaTool(CustomDataTool):
    name = "volza"
    requires_env = ("VOLZA_API_KEY",)

    def search(self, product: str, country: str = "India", years: int = 3) -> str:
        if not self.available():
            return f"ERROR: {self._unconfigured_msg()}"
        # TODO: implement the authenticated Volza pull (import volume trend,
        # top importers, origin countries). Scaffolded for Phase 6 build-out.
        return (f"ERROR: volza search for {product!r} not yet implemented "
                f"(credentials present).")
