"""Configuration loading and path resolution.

Reads ``config.yaml`` from the project root, resolves the data directory, and
exposes the well-known file/dir locations described in Part 10 of the spec.
API keys come from the environment, never from the config file.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.yaml"


def _deep_get(d: dict, *keys, default=None):
    cur: Any = d
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k]
    return cur


@dataclass
class Config:
    raw: dict = field(default_factory=dict)
    data_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "data")

    # --- well-known paths (Part 10 of the spec) ---
    @property
    def profile_path(self) -> Path:
        return self.data_dir / "profile.md"

    @property
    def personal_system_path(self) -> Path:
        return self.data_dir / "personal_system.md"

    @property
    def self_observations_path(self) -> Path:
        # The living, auto-learned layer of the self-model (deepened by reflection).
        return self.data_dir / "self_observations.md"

    @property
    def pure_system_path(self) -> Path:
        return self.data_dir / "pure_system.md"

    @property
    def state_path(self) -> Path:
        return self.data_dir / "state.json"

    @property
    def audit_log_path(self) -> Path:
        return self.data_dir / "audit.log"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "memory.db"

    @property
    def chroma_dir(self) -> Path:
        return self.data_dir / "chroma"

    @property
    def workspace_dir(self) -> Path:
        sub = _deep_get(self.raw, "tools", "workspace_subdir", default="workspace")
        return self.data_dir / sub

    @property
    def playbooks_dir(self) -> Path:
        return PROJECT_ROOT / "playbooks"

    # --- convenience accessors ---
    def get(self, *keys, default=None):
        return _deep_get(self.raw, *keys, default=default)

    @property
    def default_mode(self) -> str:
        return self.get("mode", "default", default="personal")

    @property
    def cloud_model(self) -> str:
        return self.get("brain", "cloud", "model", default="claude-opus-4-8")

    @property
    def anthropic_api_key(self) -> str | None:
        return os.environ.get("ANTHROPIC_API_KEY")

    @property
    def tavily_api_key(self) -> str | None:
        return os.environ.get("TAVILY_API_KEY")

    def ensure_dirs(self) -> None:
        """Create data/workspace dirs that must exist at runtime."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        (self.workspace_dir / "outputs").mkdir(exist_ok=True)
        (self.workspace_dir / "scripts").mkdir(exist_ok=True)
        (self.workspace_dir / "temp").mkdir(exist_ok=True)


def _load_dotenv() -> None:
    """Load KEY=VALUE lines from a local .env into the environment (without
    overriding already-set vars). Keeps secrets like ANTHROPIC_API_KEY out of
    config.yaml and out of any chat — the file is git-ignored."""
    env_path = PROJECT_ROOT / ".env"
    if not env_path.exists():
        return
    try:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key, value = key.strip(), value.strip().strip('"').strip("'")
            if key:
                os.environ.setdefault(key, value)
    except OSError:
        pass


def load_config(path: Path | str | None = None) -> Config:
    _load_dotenv()
    cfg_path = Path(path) if path else DEFAULT_CONFIG_PATH
    raw: dict = {}
    if cfg_path.exists():
        raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}

    data_dir_value = raw.get("data_dir", "data")
    data_dir = Path(data_dir_value)
    if not data_dir.is_absolute():
        data_dir = PROJECT_ROOT / data_dir

    cfg = Config(raw=raw, data_dir=data_dir)
    cfg.ensure_dirs()
    return cfg
