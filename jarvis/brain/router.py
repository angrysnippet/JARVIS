"""Brain Router (Layer 7) — decide local vs cloud.

Local-first: prefer the free Ollama brain when reachable, escalate to the cloud
only when configured or when local can't serve the request. The local brain now
supports tool use, so tool tasks no longer force the cloud.

The orchestrator (app._run_brain) does the live availability check + fallback;
this function expresses the preference policy.
"""
from __future__ import annotations

from ..config import Config


def choose_brain(config: Config, *, context_tokens: int = 0,
                 force_cloud: bool = False) -> str:
    """Return 'local' or 'cloud' (a preference; caller verifies availability)."""
    if force_cloud:
        return "cloud"

    prefer_local = config.get("brain", "prefer_local", default=False)

    # Very large contexts exceed the local model's window -> prefer cloud.
    local_ctx_limit = config.get("brain", "local", "context_limit", default=8000)
    if context_tokens > local_ctx_limit:
        return "cloud"

    return "local" if prefer_local else "cloud"
