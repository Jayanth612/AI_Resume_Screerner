"""Layout-aware DOCX extraction (paragraphs + tables in document order)."""

from __future__ import annotations

from typing import List

from app.ingestion.schemas import IngestionError, PageExtraction


def extract_docx_pages(file_path: str) -> List[PageExtraction]:
    """Extract paragraphs and tables from a DOCX file in reading order."""
    try:
        from docx import Document
        from docx.document import Document as _Document
        from docx.oxml.table import CT_Tbl
        from docx.oxml.text.paragraph import CT_P
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except ImportError as exc:
        raise IngestionError("python-docx is not installed. Run: pip install python-docx") from exc

    try:
        doc = Document(file_path)
    except Exception as exc:
        raise IngestionError(f"Failed to read DOCX file: {exc}") from exc

    lines: List[str] = []

    def _iter_block_items(parent: _Document):
        parent_elm = parent.element.body
        for child in parent_elm.iterchildren():
            if isinstance(child, CT_P):
                yield Paragraph(child, parent)
            elif isinstance(child, CT_Tbl):
                yield Table(child, parent)

    for block in _iter_block_items(doc):
        if isinstance(block, Paragraph):
            txt = block.text.strip()
            if txt:
                lines.append(txt)
        elif isinstance(block, Table):
            for row in block.rows:
                cells = [c.text.strip().replace("\n", " | ") for c in row.cells if c.text.strip()]
                if cells:
                    lines.append(" | ".join(dict.fromkeys(cells)))

    # Also capture headers/footers if any text exists there (e.g. contact info)
    for section in doc.sections:
        for para in section.header.paragraphs:
            t = para.text.strip()
            if t and t not in lines:
                lines.insert(0, t)

    full_text = "\n".join(lines).strip()
    return [
        PageExtraction(
            page_number=1,
            method="text",
            text=full_text,
            char_count=len(full_text),
            layout_columns=1,
            extractor_used="python-docx",
        )
    ]
