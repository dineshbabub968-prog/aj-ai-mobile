"""
core/attachments.py

Cross-platform parser for attached images, PDFs, and text/code files.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
TEXT_EXTENSIONS = {
    ".txt", ".md", ".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".csv",
    ".html", ".css", ".log", ".xml", ".yaml", ".yml", ".ini", ".cfg",
    ".bat", ".ps1", ".sh", ".c", ".cpp", ".h", ".java", ".sql", ".toml",
}
MAX_TEXT_CHARS = 12000


@dataclass
class PreparedAttachments:
    images: list[str] = field(default_factory=list)
    context_text: str = ""
    labels: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _read_pdf_text(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        return "[PDF attached, but 'pypdf' is not installed.]"
    try:
        reader = PdfReader(str(path))
        pages: list[str] = []
        total = 0
        for idx, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if not text:
                continue
            chunk = f"[Page {idx}]\n{text}"
            pages.append(chunk)
            total += len(chunk)
            if total >= MAX_TEXT_CHARS:
                break
        combined = "\n\n".join(pages)
        if len(combined) > MAX_TEXT_CHARS:
            combined = combined[:MAX_TEXT_CHARS] + "\n... [truncated]"
        return combined or "[PDF contained no extractable text.]"
    except Exception as exc:
        return f"[Could not read PDF: {exc}]"


def _read_text_file(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"[Could not read file: {exc}]"
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS] + "\n... [truncated]"
    return text


def prepare_attachments(paths: list[str] | None) -> PreparedAttachments:
    result = PreparedAttachments()
    if not paths:
        return result

    text_blocks: list[str] = []
    for raw in paths:
        p = Path(raw)
        if not p.is_file():
            result.warnings.append(f"Attachment not found: {p.name}")
            continue
        ext = p.suffix.lower()
        result.labels.append(p.name)
        if ext in IMAGE_EXTENSIONS:
            result.images.append(str(p))
        elif ext == ".pdf":
            text_blocks.append(f"--- Attached PDF: {p.name} ---\n{_read_pdf_text(p)}")
        elif ext in TEXT_EXTENSIONS:
            text_blocks.append(f"--- Attached File: {p.name} ---\n{_read_text_file(p)}")
        else:
            result.warnings.append(f"Unsupported attachment type: {p.name}")

    result.context_text = "\n\n".join(text_blocks)
    return result
