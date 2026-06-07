"""Tool registry + executor.

Exposes tool definitions in Anthropic's tool-use schema and dispatches
tool_use calls to the right handler. Handles the Layer 8 safety layer:
audit logging and confirmation prompts for destructive actions.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

from ..config import PROJECT_ROOT
from .audit import AuditLog
from .browser import BrowserTool
from .filesystem import FileSystemTool, PathNotAllowed
from .pptx_tool import PptxTool
from .selfcode import SelfCodeTool
from .shell import ShellTool
from .web import WebTool
from .xlsx_tool import XlsxTool


@dataclass
class Tool:
    name: str
    description: str
    input_schema: dict
    handler: Callable[[dict], str]
    destructive: bool = False


class ToolRegistry:
    """Builds and dispatches the toolset available to the brain.

    confirm_fn(tool_name, args) -> bool  gates destructive tools. The CLI passes
    an interactive prompt; non-interactive callers can pass a lambda returning
    True/False.
    """

    def __init__(self, fs: FileSystemTool, web: WebTool, audit: AuditLog,
                 confirm_fn: Callable[[str, dict], bool] | None = None,
                 mode: str = "personal"):
        self.fs = fs
        self.web = web
        self.audit = audit
        self.confirm_fn = confirm_fn or (lambda name, args: True)
        self.mode = mode
        self.browser = BrowserTool(workspace=fs.workspace)
        self.shell = ShellTool(workspace=fs.workspace)
        # Self-knowledge / self-editing: scoped to the project, backups under data/.
        self.selfcode = SelfCodeTool(PROJECT_ROOT, fs.workspace.parent / "self_backups")
        self._tools: dict[str, Tool] = {}
        self._build()

    def _build(self) -> None:
        read_only = self.mode == "pure"

        self._register(Tool(
            name="read_file",
            description="Read a UTF-8 text file from the Jarvis workspace.",
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string",
                                         "description": "Path relative to the workspace."}},
                "required": ["path"],
            },
            handler=lambda a: self.fs.read_file(a["path"]),
        ))

        self._register(Tool(
            name="list_dir",
            description="List files and folders in a workspace directory.",
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string",
                                         "description": "Directory path relative to the workspace.",
                                         "default": "."}},
            },
            handler=lambda a: self.fs.list_dir(a.get("path", ".")),
        ))

        self._register(Tool(
            name="web_fetch",
            description="Fetch a URL and return its text content.",
            input_schema={
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
            handler=lambda a: self.web.fetch(a["url"]),
        ))

        self._register(Tool(
            name="web_search",
            description="Search the web for a query and return top results "
                        "(free DuckDuckGo by default; Tavily if a key is set).",
            input_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "max_results": {"type": "integer", "default": 5},
                },
                "required": ["query"],
            },
            handler=lambda a: self.web.search(a["query"], a.get("max_results", 5)),
        ))

        # --- Self-knowledge: Jarvis can read/search its OWN source (read-only,
        # any mode). Editing (write_source) is in the destructive block below.
        self._register(Tool(
            name="list_source",
            description="List files/folders in Jarvis's own source tree (the app's "
                        "project root). Use to explore how Jarvis itself is built.",
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string", "default": ".",
                                        "description": "Project-relative dir, e.g. 'jarvis/kernel'."}},
            },
            handler=lambda a: self.selfcode.list_source(a.get("path", ".")),
        ))

        self._register(Tool(
            name="read_source",
            description="Read one of Jarvis's own source files (project-relative "
                        "path, e.g. 'jarvis/kernel/session.py'). Read-only.",
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
            handler=lambda a: self.selfcode.read_source(a["path"]),
        ))

        self._register(Tool(
            name="search_source",
            description="Search Jarvis's own source for a string and return "
                        "file:line matches. Use to find where something is implemented.",
            input_schema={
                "type": "object",
                "properties": {"query": {"type": "string"},
                               "max_hits": {"type": "integer", "default": 40}},
                "required": ["query"],
            },
            handler=lambda a: self.selfcode.search_source(a["query"], a.get("max_hits", 40)),
        ))

        # --- Browser "hands": drive a real Chromium across calls. navigate/read/
        # links are read-only (any mode); click/type/screenshot have side effects
        # so they live in the personal-mode block and are gated as destructive.
        self._register(Tool(
            name="browser_navigate",
            description="Open a URL in a real browser (renders JS) and return the "
                        "page title plus visible text. Use for sites web_fetch can't read.",
            input_schema={
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
            handler=lambda a: self.browser.navigate(a["url"]),
        ))

        self._register(Tool(
            name="browser_read",
            description="Return visible text of the current browser page, or of a "
                        "CSS selector if given. Call browser_navigate first.",
            input_schema={
                "type": "object",
                "properties": {"selector": {"type": "string",
                                            "description": "Optional CSS selector."}},
            },
            handler=lambda a: self.browser.read(a.get("selector")),
        ))

        self._register(Tool(
            name="browser_links",
            description="List visible links (text -> URL) on the current browser page.",
            input_schema={
                "type": "object",
                "properties": {"limit": {"type": "integer", "default": 30}},
            },
            handler=lambda a: self.browser.links(a.get("limit", 30)),
        ))

        if not read_only:
            self._register(Tool(
                name="browser_click",
                description="Click an element on the current browser page, by CSS "
                            "selector or by visible text.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "selector": {"type": "string", "description": "CSS selector."},
                        "text": {"type": "string", "description": "Visible text to click."},
                    },
                },
                handler=lambda a: self.browser.click(a.get("selector"), a.get("text")),
                destructive=True,
            ))

            self._register(Tool(
                name="browser_type",
                description="Type text into an input on the current browser page "
                            "(CSS selector). Set submit=true to press Enter after.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "selector": {"type": "string"},
                        "text": {"type": "string"},
                        "submit": {"type": "boolean", "default": False},
                    },
                    "required": ["selector", "text"],
                },
                handler=lambda a: self.browser.type_text(
                    a["selector"], a["text"], a.get("submit", False)),
                destructive=True,
            ))

            self._register(Tool(
                name="browser_screenshot",
                description="Save a full-page screenshot of the current browser page "
                            "to a workspace-relative .png path.",
                input_schema={
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
                handler=lambda a: self.browser.screenshot(a["path"]),
                destructive=True,
            ))

            # --- Shell/code "hands": run real commands on the machine. NOT a
            # sandbox -- destructive, personal-mode only, confirm-gated, audited,
            # with a hard blocklist for catastrophic commands (see shell.py).
            self._register(Tool(
                name="run_shell",
                description="Run a PowerShell command on the local machine and return "
                            "its exit code and output. Use for automation, files, git, "
                            "system tasks. Defaults to the workspace dir.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "command": {"type": "string"},
                        "cwd": {"type": "string",
                                "description": "Working directory (optional)."},
                        "timeout": {"type": "integer", "default": 60},
                    },
                    "required": ["command"],
                },
                handler=lambda a: self.shell.run_shell(
                    a["command"], a.get("cwd"), a.get("timeout")),
                destructive=True,
            ))

            self._register(Tool(
                name="run_python",
                description="Execute a Python 3 snippet on the local machine (good for "
                            "data/quant work) and return its output. Runs in the workspace.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "code": {"type": "string"},
                        "timeout": {"type": "integer", "default": 60},
                    },
                    "required": ["code"],
                },
                handler=lambda a: self.shell.run_python(a["code"], a.get("timeout")),
                destructive=True,
            ))

        if not read_only:
            self._register(Tool(
                name="write_file",
                description="Write a UTF-8 text file into the Jarvis workspace. "
                            "Overwrites if it exists.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string",
                                  "description": "Path relative to the workspace."},
                        "content": {"type": "string"},
                    },
                    "required": ["path", "content"],
                },
                handler=lambda a: self.fs.write_file(a["path"], a["content"]),
                destructive=True,
            ))

            # --- Self-editing: rewrite/improve Jarvis's OWN source. Destructive
            # (gated by the 🛡 permission system); always backs up the original
            # first. Supervised self-improvement, not autonomous rewriting.
            self._register(Tool(
                name="write_source",
                description="Edit one of Jarvis's own source files (project-relative "
                            "path). Overwrites the whole file; the original is backed "
                            "up automatically. Make focused changes and keep code valid.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                    },
                    "required": ["path", "content"],
                },
                handler=lambda a: self.selfcode.write_source(a["path"], a["content"]),
                destructive=True,
            ))

            xlsx = XlsxTool(self.fs.workspace)
            self._register(Tool(
                name="xlsx_create",
                description="Create a real Excel .xlsx workbook in the workspace "
                            "from a sheets spec. Cell values may be numbers, "
                            "text, or '=FORMULA' strings.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string",
                                 "description": "Workspace-relative .xlsx path."},
                        "sheets": {
                            "type": "array",
                            "description": "List of {name, rows:[[...],...]}.",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "name": {"type": "string"},
                                    "rows": {"type": "array",
                                             "items": {"type": "array"}},
                                },
                            },
                        },
                    },
                    "required": ["path", "sheets"],
                },
                handler=lambda a: xlsx.create(a["path"], a["sheets"]),
                destructive=True,
            ))

            pptx = PptxTool(self.fs.workspace)
            self._register(Tool(
                name="pptx_create",
                description="Create a real PowerPoint .pptx deck in the workspace "
                            "from a title and a list of slides.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string",
                                 "description": "Workspace-relative .pptx path."},
                        "title": {"type": "string"},
                        "subtitle": {"type": "string"},
                        "slides": {
                            "type": "array",
                            "description": "List of {title, bullets:[...]} slides.",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "title": {"type": "string"},
                                    "bullets": {"type": "array",
                                                "items": {"type": "string"}},
                                },
                            },
                        },
                    },
                    "required": ["path", "title", "slides"],
                },
                handler=lambda a: pptx.create(a["path"], a["title"], a["slides"],
                                              a.get("subtitle", "")),
                destructive=True,
            ))

    def _register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    # --- API consumed by the brain ---
    def anthropic_schemas(self) -> list[dict]:
        return [
            {"name": t.name, "description": t.description, "input_schema": t.input_schema}
            for t in self._tools.values()
        ]

    def dispatch(self, name: str, args: dict) -> str:
        tool = self._tools.get(name)
        if tool is None:
            return f"ERROR: unknown tool '{name}'"

        if tool.destructive and not self.confirm_fn(name, args):
            self.audit.record(name, args, "DENIED by user", False, 0)
            return f"Action '{name}' was not confirmed by the user; skipped."

        start = time.time()
        try:
            result = tool.handler(args)
            success = not str(result).startswith("ERROR")
        except PathNotAllowed as e:
            result, success = f"ERROR: {e}", False
        except Exception as e:  # surface tool failures to the model, don't crash
            result, success = f"ERROR: {type(e).__name__}: {e}", False
        duration_ms = int((time.time() - start) * 1000)
        self.audit.record(name, args, str(result), success, duration_ms)
        return str(result)
