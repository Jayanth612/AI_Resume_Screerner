"""Unified Phase 1 ingestion pipeline: detect -> extract -> clean -> IngestedDocument."""

from __future__ import annotations

import os
from typing import List

from PIL import Image

from app.core.logging_config import get_logger
from app.ingestion.cleaner import clean_extracted_text
from app.ingestion.detector import compute_file_hash, detect_file_type
from app.ingestion.docx_extractor import extract_docx_pages
from app.ingestion.ocr_engine import ocr_image_with_confidence
from app.ingestion.pdf_extractor import extract_pdf_pages
from app.ingestion.schemas import ExtractionMethod, IngestedDocument, IngestionError, PageExtraction

logger = get_logger(__name__)


def ingest_file(file_path: str) -> IngestedDocument:
    """
    Run Phase 1 pipeline on a single file (PDF, DOCX, or image).
    Records extraction_method, page_count, mean_ocr_confidence, and warnings.
    """
    file_type, ext = detect_file_type(file_path)
    content_hash = compute_file_hash(file_path)
    filename = os.path.basename(file_path)

    pages: List[PageExtraction] = []
    if file_type == "pdf":
        pages = extract_pdf_pages(file_path)
    elif file_type == "docx":
        pages = extract_docx_pages(file_path)
    elif file_type == "image":
        try:
            with Image.open(file_path) as img:
                img_copy = img.copy()
        except Exception as exc:
            raise IngestionError(f"Cannot open image '{filename}': {exc}") from exc
        ocr_text, conf, warns = ocr_image_with_confidence(img_copy)
        pages = [
            PageExtraction(
                page_number=1,
                method="ocr",
                text=ocr_text,
                char_count=len(ocr_text),
                ocr_confidence=conf,
                layout_columns=1,
                extractor_used="tesseract",
                warnings=warns,
            )
        ]

    methods = {p.method for p in pages}
    if methods == {"text"}:
        extraction_method: ExtractionMethod = "text"
    elif methods == {"ocr"}:
        extraction_method = "ocr"
    else:
        extraction_method = "hybrid"

    ocr_confs = [p.ocr_confidence for p in pages if p.ocr_confidence is not None]
    mean_ocr_conf = round(sum(ocr_confs) / len(ocr_confs), 2) if ocr_confs else None

    warnings: List[str] = []
    for p in pages:
        warnings.extend(p.warnings)

    raw_text = "\n\n".join(p.text for p in pages if p.text).strip()
    cleaned_text = clean_extracted_text(
        [p.text for p in pages],
        is_ocr=(extraction_method in ("ocr", "hybrid")),
    )

    if not cleaned_text or len(cleaned_text) < 30:
        warnings.append("Extracted text is empty or very short (< 30 chars).")

    # Deduplicate warnings while preserving order
    unique_warnings = list(dict.fromkeys(warnings))

    logger.info(
        "Ingested %s | type=%s method=%s pages=%d chars=%d ocr_conf=%s",
        filename,
        file_type,
        extraction_method,
        len(pages),
        len(cleaned_text),
        mean_ocr_conf,
    )

    return IngestedDocument(
        file_path=file_path,
        filename=filename,
        file_type=file_type,
        content_hash=content_hash,
        extraction_method=extraction_method,
        page_count=len(pages),
        raw_text=raw_text,
        cleaned_text=cleaned_text,
        mean_ocr_confidence=mean_ocr_conf,
        warnings=unique_warnings,
        pages=pages,
        metadata={
            "extension": ext,
            "extractors": sorted({p.extractor_used for p in pages if p.extractor_used}),
            "two_column_pages": [p.page_number for p in pages if p.layout_columns > 1],
        },
    )
