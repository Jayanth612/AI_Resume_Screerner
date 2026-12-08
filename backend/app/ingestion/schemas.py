"""Typed schemas for Phase 1 ingestion and OCR output."""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Literal, Optional


FileType = Literal["pdf", "docx", "image"]
ExtractionMethod = Literal["text", "ocr", "hybrid"]


class IngestionError(Exception):
    """Raised when ingestion fails fatally with actionable context."""


@dataclass
class PageExtraction:
    page_number: int
    method: Literal["text", "ocr"]
    text: str
    char_count: int
    ocr_confidence: Optional[float] = None
    layout_columns: int = 1
    extractor_used: str = ""
    warnings: List[str] = field(default_factory=list)


@dataclass
class IngestedDocument:
    file_path: str
    filename: str
    file_type: FileType
    content_hash: str
    extraction_method: ExtractionMethod
    page_count: int
    raw_text: str
    cleaned_text: str
    mean_ocr_confidence: Optional[float] = None
    warnings: List[str] = field(default_factory=list)
    pages: List[PageExtraction] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
