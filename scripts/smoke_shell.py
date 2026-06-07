"""Smoke test for the shell/code-execution hand + its guardrails.

Run: python scripts/smoke_shell.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jarvis.tools.audit import AuditLog
from jarvis.tools.filesystem import FileSystemTool
from jarvis.tools.registry import ToolRegistry
from jarvis.tools.shell import ShellTool
from jarvis.tools.web import WebTool

WORKSPACE = Path("data/workspace").resolve()
WORKSPACE.mkdir(parents=True, exist_ok=True)


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        raise SystemExit(1)


def main() -> int:
    sh = ShellTool(WORKSPACE)

    out = sh.run_shell("Write-Output (2 + 3)")
    check("run_shell executes", "5" in out and "code 0" in out, out.splitlines()[0])

    py = sh.run_python("print(sum(range(11)))")
    check("run_python executes", "55" in py, py.splitlines()[0])

    err = sh.run_python("raise ValueError('boom')")
    check("python error captured", err.startswith("ERROR") and "boom" in err)

    blocked = sh.run_shell("shutdown /s /t 0")
    check("blocklist refuses catastrophic cmd", blocked.startswith("REFUSED"), blocked[:50])

    blocked2 = sh.run_shell("rm -rf /")
    check("blocklist refuses rm -rf /", blocked2.startswith("REFUSED"))

    slow = sh.run_python("import time; time.sleep(5)", timeout=1)
    check("timeout enforced", "timed out" in slow, slow[:50])

    # Confirm-gating through the registry: a denying confirm_fn must block execution.
    audit = AuditLog(Path("data/audit.log"))
    denied = ToolRegistry(FileSystemTool(WORKSPACE), WebTool(), audit,
                          confirm_fn=lambda n, a: False, mode="personal")
    res = denied.dispatch("run_shell", {"command": "Write-Output hacked"})
    check("destructive tool blocked when not confirmed", "not confirmed" in res, res[:60])

    allowed = ToolRegistry(FileSystemTool(WORKSPACE), WebTool(), audit,
                           confirm_fn=lambda n, a: True, mode="personal")
    res2 = allowed.dispatch("run_shell", {"command": "Write-Output ok"})
    check("destructive tool runs when confirmed", "ok" in res2 and "code 0" in res2)

    # Pure (read-only) mode must NOT expose execution tools.
    pure = ToolRegistry(FileSystemTool(WORKSPACE), WebTool(), audit, mode="pure")
    pure_names = {t["name"] for t in pure.anthropic_schemas()}
    check("pure mode hides run_shell/run_python",
          "run_shell" not in pure_names and "run_python" not in pure_names)

    print("\nALL SHELL SMOKE TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
