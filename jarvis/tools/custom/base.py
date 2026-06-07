"""Base for custom data-source tools."""
from __future__ import annotations


class NotConfigured(Exception):
    pass


class CustomDataTool:
    name = "custom"
    requires_env: tuple[str, ...] = ()

    def __init__(self, config=None):
        self.config = config

    def available(self) -> bool:
        import os
        return all(os.environ.get(k) for k in self.requires_env)

    def _unconfigured_msg(self) -> str:
        need = ", ".join(self.requires_env) or "credentials"
        return (f"{self.name} is not configured. Set {need} to enable it. "
                f"Until then this data source is skipped.")
