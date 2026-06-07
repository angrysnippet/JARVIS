"""Filesystem tool — read anywhere under workspace, write only under workspace.

Implements the Layer 8 safety allowlist: writes are confined to the workspace
directory. Reads are also confined to the workspace by default to keep Pure mode
honest; the CLI can widen this later if needed.
"""
from __future__ import annotations

from pathlib import Path


class PathNotAllowed(Exception):
    pass


def resolve_within_workspace(workspace: Path, rel_or_abs: str) -> Path:
    """Resolve a path and confirm it stays inside the workspace. Shared by all
    file-writing tools (filesystem, xlsx, pptx) to enforce the Layer 8 allowlist."""
    workspace = workspace.resolve()
    p = Path(rel_or_abs)
    if not p.is_absolute():
        p = workspace / p
    p = p.resolve()
    if workspace not in p.parents and p != workspace:
        raise PathNotAllowed(
            f"Path {p} is outside the allowed workspace {workspace}"
        )
    return p


class FileSystemTool:
    def __init__(self, workspace_dir: Path):
        self.workspace = workspace_dir.resolve()

    def _resolve_within_workspace(self, rel_or_abs: str) -> Path:
        return resolve_within_workspace(self.workspace, rel_or_abs)

    def read_file(self, path: str, max_chars: int = 20000) -> str:
        p = self._resolve_within_workspace(path)
        if not p.exists():
            return f"ERROR: file not found: {path}"
        text = p.read_text(encoding="utf-8", errors="replace")
        if len(text) > max_chars:
            return text[:max_chars] + f"\n...[truncated, {len(text)} chars total]"
        return text

    def write_file(self, path: str, content: str) -> str:
        p = self._resolve_within_workspace(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"Wrote {len(content)} chars to {p.relative_to(self.workspace)}"

    def list_dir(self, path: str = ".") -> str:
        p = self._resolve_within_workspace(path)
        if not p.exists():
            return f"ERROR: not found: {path}"
        if p.is_file():
            return str(p.relative_to(self.workspace))
        entries = sorted(
            (child.name + ("/" if child.is_dir() else "")) for child in p.iterdir()
        )
        return "\n".join(entries) if entries else "(empty)"
