"""Excel tool (Layer 8) — build/edit real .xlsx files with openpyxl.

Workspace-allowlisted. Two entry points the LLM/playbook uses:
  create(path, sheets)         build a workbook from a structured spec
  set_cell(path, sheet, cell, value)  edit one cell in an existing workbook
  read_cell(path, sheet, cell)        read one cell back

openpyxl is imported lazily so the package still works if it isn't installed.
"""
from __future__ import annotations

from pathlib import Path

from .filesystem import resolve_within_workspace


def _openpyxl():
    try:
        import openpyxl
        return openpyxl
    except Exception as e:  # pragma: no cover
        raise RuntimeError("openpyxl is not installed (pip install openpyxl)") from e


class XlsxTool:
    def __init__(self, workspace_dir: Path):
        self.workspace = workspace_dir.resolve()

    def _path(self, path: str) -> Path:
        p = resolve_within_workspace(self.workspace, path)
        if p.suffix.lower() != ".xlsx":
            p = p.with_suffix(".xlsx")
        return p

    def create(self, path: str, sheets: list[dict] | dict) -> str:
        """Create a workbook.

        ``sheets`` is a list of {"name": str, "rows": [[...], ...]} (or a single
        such dict). Cell values may be numbers, strings, or "=FORMULA" strings.
        """
        openpyxl = _openpyxl()
        if isinstance(sheets, dict):
            sheets = [sheets]
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        for spec in sheets:
            ws = wb.create_sheet(title=str(spec.get("name", "Sheet"))[:31])
            for r, row in enumerate(spec.get("rows", []), start=1):
                row = row if isinstance(row, list) else [row]
                for c, value in enumerate(row, start=1):
                    ws.cell(row=r, column=c, value=value)
        if not wb.sheetnames:
            wb.create_sheet("Sheet1")
        p = self._path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        wb.save(p)
        rel = p.relative_to(self.workspace)
        return f"Wrote workbook {rel} ({len(wb.sheetnames)} sheet(s))"

    def set_cell(self, path: str, sheet: str, cell: str, value) -> str:
        openpyxl = _openpyxl()
        p = self._path(path)
        if not p.exists():
            return f"ERROR: workbook not found: {path}"
        wb = openpyxl.load_workbook(p)
        if sheet not in wb.sheetnames:
            return f"ERROR: no sheet {sheet!r} in {path}"
        wb[sheet][cell] = value
        wb.save(p)
        return f"Set {sheet}!{cell} = {value}"

    def read_cell(self, path: str, sheet: str, cell: str) -> str:
        openpyxl = _openpyxl()
        p = self._path(path)
        if not p.exists():
            return f"ERROR: workbook not found: {path}"
        wb = openpyxl.load_workbook(p, data_only=True)
        if sheet not in wb.sheetnames:
            return f"ERROR: no sheet {sheet!r} in {path}"
        return str(wb[sheet][cell].value)
