"""Shell & code execution (Layer 8) — Jarvis's most powerful, most dangerous hand.

Lets the brain run PowerShell commands and Python snippets on the machine. This is
the engine behind "automate my PC", but be clear-eyed: it is NOT a sandbox. Commands
run as the current user with full privileges. The guardrails here reduce accidents;
they are not a security boundary against a determined adversary.

Guardrails:
  * Every call is marked destructive in the registry -> gated by confirm_fn (the CLI
    prompts before running) and written to the audit log.
  * A hard blocklist refuses catastrophic patterns (disk format, recursive root
    delete, shutdown, fork bombs, ...) even when confirmed -- this is the backstop
    for auto-confirm/agentic mode where no human is watching each step.
  * Timeout (default 60s, capped) so a command can't hang the assistant.
  * Output is captured and truncated so it can't flood the context.
  * Working directory defaults to the Jarvis workspace.

PowerShell commands are passed via -EncodedCommand (base64 UTF-16LE) so arbitrary
quotes/newlines in the command can't break argument parsing or inject extra args.
"""
from __future__ import annotations

import base64
import re
import subprocess
import sys
import time
from pathlib import Path

MAX_OUTPUT = 6000          # cap captured stdout+stderr
DEFAULT_TIMEOUT = 60
MAX_TIMEOUT = 300

# Catastrophic patterns refused even if the user confirms. Case-insensitive substring
# / regex match against the command text. Deliberately conservative -- a guardrail
# against accidents and runaway agents, not a real sandbox.
_BLOCKLIST = [
    r"rm\s+-rf\s+/(?:\s|$|\*)",        # rm -rf / , rm -rf /*
    r"rm\s+-rf\s+~",
    r"\bmkfs\b",
    r"\bdiskpart\b",
    r"format\s+[a-z]:",                 # format c:
    r"del\s+/[sq].*[a-z]:\\",           # del /s /q c:\
    r"remove-item.*-recurse.*\b[a-z]:\\(\s|$|\*|')",  # recurse-delete a drive root
    r"\bshutdown\b",
    r"\b(restart|stop)-computer\b",
    r"\bcipher\s+/w",
    r"reg\s+delete\s+hk(lm|ey_local)",
    r":\(\)\s*\{\s*:\|\s*:\s*&\s*\}\s*;\s*:",  # bash fork bomb
    r"set-mppreference.*-disablerealtimemonitoring",  # disable Defender
]


def _blocked(command: str) -> str | None:
    low = command.lower()
    for pat in _BLOCKLIST:
        if re.search(pat, low):
            return (f"REFUSED: command matches a blocked catastrophic pattern "
                    f"({pat!r}). Run it manually if you truly intend it.")
    return None


def _clip(text: str) -> str:
    text = text or ""
    if len(text) > MAX_OUTPUT:
        return text[:MAX_OUTPUT] + f"\n... [truncated, {len(text)} chars total]"
    return text


def _format(label: str, proc: subprocess.CompletedProcess) -> str:
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    parts = [f"{label} exited with code {proc.returncode}"]
    if out:
        parts.append("STDOUT:\n" + out)
    if err:
        parts.append("STDERR:\n" + err)
    if not out and not err:
        parts.append("(no output)")
    body = "\n\n".join(parts)
    return ("ERROR: " if proc.returncode != 0 else "") + _clip(body)


class ShellTool:
    def __init__(self, workspace: Path):
        self.workspace = Path(workspace).resolve()

    def _cwd(self, cwd: str | None) -> Path:
        if not cwd:
            return self.workspace
        p = Path(cwd)
        return p if p.is_absolute() else (self.workspace / p)

    def run_shell(self, command: str, cwd: str | None = None,
                  timeout: int | None = None) -> str:
        """Run a PowerShell command and return its exit code + captured output."""
        blocked = _blocked(command)
        if blocked:
            return blocked
        timeout = min(timeout or DEFAULT_TIMEOUT, MAX_TIMEOUT)
        encoded = base64.b64encode(command.encode("utf-16-le")).decode("ascii")
        argv = ["powershell", "-NoProfile", "-NonInteractive",
                "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded]
        try:
            proc = subprocess.run(argv, capture_output=True, text=True,
                                  timeout=timeout, cwd=str(self._cwd(cwd)))
            return _format("command", proc)
        except subprocess.TimeoutExpired:
            return f"ERROR: command timed out after {timeout}s."
        except Exception as e:
            return f"ERROR: {type(e).__name__}: {e}"

    def run_python(self, code: str, timeout: int | None = None) -> str:
        """Execute a Python snippet (handy for data/quant work) and capture output."""
        blocked = _blocked(code)
        if blocked:
            return blocked
        timeout = min(timeout or DEFAULT_TIMEOUT, MAX_TIMEOUT)
        tmp = self.workspace / f".jarvis_exec_{int(time.time()*1000)}.py"
        try:
            tmp.write_text(code, encoding="utf-8")
            proc = subprocess.run([sys.executable, str(tmp)], capture_output=True,
                                  text=True, timeout=timeout, cwd=str(self.workspace))
            return _format("python", proc)
        except subprocess.TimeoutExpired:
            return f"ERROR: python snippet timed out after {timeout}s."
        except Exception as e:
            return f"ERROR: {type(e).__name__}: {e}"
        finally:
            try:
                tmp.unlink()
            except Exception:
                pass
