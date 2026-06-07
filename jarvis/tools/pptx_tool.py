"""PowerPoint tool (Layer 8) — build real .pptx decks with python-pptx.

Workspace-allowlisted. The LLM/playbook calls:
  create(path, title, slides)   build a deck from a slide spec

Each slide is {"title": str, "bullets": [str, ...]} or {"title", "body": str}.
python-pptx is imported lazily.
"""
from __future__ import annotations

from pathlib import Path

from .filesystem import resolve_within_workspace


def _pptx():
    try:
        import pptx
        return pptx
    except Exception as e:  # pragma: no cover
        raise RuntimeError("python-pptx is not installed (pip install python-pptx)") from e


class PptxTool:
    def __init__(self, workspace_dir: Path):
        self.workspace = workspace_dir.resolve()

    def _path(self, path: str) -> Path:
        p = resolve_within_workspace(self.workspace, path)
        if p.suffix.lower() != ".pptx":
            p = p.with_suffix(".pptx")
        return p

    def create(self, path: str, title: str, slides: list[dict],
               subtitle: str = "") -> str:
        pptx = _pptx()
        prs = pptx.Presentation()

        # Title slide
        title_layout = prs.slide_layouts[0]
        s = prs.slides.add_slide(title_layout)
        s.shapes.title.text = title
        if subtitle and len(s.placeholders) > 1:
            s.placeholders[1].text = subtitle

        content_layout = prs.slide_layouts[1]  # title + content
        for spec in slides or []:
            slide = prs.slides.add_slide(content_layout)
            slide.shapes.title.text = str(spec.get("title", ""))
            body = slide.placeholders[1].text_frame
            bullets = spec.get("bullets")
            if bullets:
                body.text = str(bullets[0])
                for b in bullets[1:]:
                    p = body.add_paragraph()
                    p.text = str(b)
            else:
                body.text = str(spec.get("body", ""))

        p = self._path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        prs.save(p)
        rel = p.relative_to(self.workspace)
        return f"Wrote deck {rel} ({len(slides or []) + 1} slides)"
