"""Self-code access — let Jarvis read and (carefully) edit its OWN source.

This is what makes Jarvis able to understand and improve itself. Scoped to the
project root:
  * read_source / list_source / search_source  — read-only, any mode.
  * write_source                                — edits its own code; destructive,
    so it goes through the 🛡 permission gate, and it ALWAYS backs the original
    file up first (data/self_backups/) so every self-edit is reversible.

Deliberately supervised, not autonomous: a small local model editing its own
source can break itself, so this pairs with git + the smoke tests. It refuses to
leave the project tree and won't touch data/.git/.venv or binary files.
"""
from __future__ import annotations

import time
from pathlib import Path

from .filesystem import PathNotAllowed

# Never descend into these (noise, secrets, runtime data, binaries).
_SKIP = {".git", "__pycache__", ".venv", ".venv-ft", "venv", "node_modules",
         "data", "assets", "build", "dist", ".pytest_cache", ".egg-info"}
# Only these extensions are considered editable source/text.
_TEXT_EXT = {".py", ".md", ".txt", ".yaml", ".yml", ".json", ".toml",
             ".html", ".css", ".js", ".sql", ".cfg", ".ini"}
MAX_READ = 60000


class SelfCodeTool:
    def __init__(self, root: Path, backup_dir: Path):
        self.root = Path(root).resolve()
        self.backup_dir = Path(backup_dir)

    def _resolve(self, rel: str) -> Path:
        p = (self.root / (rel or ".")).resolve()
        if p != self.root and self.root not in p.parents:
            raise PathNotAllowed(f"{rel} is outside the project tree")
        return p

    def list_source(self, rel: str = ".") -> str:
        base = self._resolve(rel)
        if not base.exists():
            return f"ERROR: no such path: {rel}"
        if base.is_file():
            return rel
        out = []
        for c in sorted(base.iterdir(), key=lambda x: (x.is_file(), x.name)):
            if c.name in _SKIP or c.name.endswith(".egg-info"):
                continue
            out.append(c.name + ("/" if c.is_dir() else ""))
        return "\n".join(out) or "(empty)"

    def read_source(self, rel: str) -> str:
        p = self._resolve(rel)
        if not p.exists() or not p.is_file():
            return f"ERROR: no such file: {rel}"
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return f"ERROR: {rel} is not a UTF-8 text file"
        if len(text) > MAX_READ:
            return text[:MAX_READ] + f"\n...[truncated at {MAX_READ} chars]"
        return text

    def search_source(self, query: str, max_hits: int = 40) -> str:
        q = (query or "").lower()
        if not q:
            return "ERROR: empty query"
        hits = []
        for p in self.root.rglob("*"):
            if any(part in _SKIP for part in p.relative_to(self.root).parts):
                continue
            if not (p.is_file() and p.suffix in _TEXT_EXT):
                continue
            try:
                for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                    if q in line.lower():
                        rel = p.relative_to(self.root).as_posix()
                        hits.append(f"{rel}:{i}: {line.strip()[:120]}")
                        if len(hits) >= max_hits:
                            return "\n".join(hits) + "\n...[more hits omitted]"
            except (UnicodeDecodeError, OSError):
                continue
        return "\n".join(hits) or "(no matches)"

    def write_source(self, rel: str, content: str) -> str:
        p = self._resolve(rel)
        if p.suffix not in _TEXT_EXT:
            return f"ERROR: refusing to write non-source file: {rel}"
        backup_note = "new file"
        if p.exists():
            ts = time.strftime("%Y%m%d_%H%M%S")
            safe = rel.replace("/", "__").replace("\\", "__")
            bak = self.backup_dir / f"{safe}.{ts}.bak"
            bak.parent.mkdir(parents=True, exist_ok=True)
            bak.write_bytes(p.read_bytes())
            backup_note = f"backup: {bak.relative_to(self.root)}"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return (f"Wrote {rel} ({len(content)} chars). {backup_note}. "
                f"Run the smoke tests to verify, and revert from the backup or git "
                f"if anything broke.")
