"""Layout-aware PDF extraction (PyMuPDF + pdfplumber + poppler pdftotext fallback + per-page OCR)."""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import List, Optional, Tuple

from app.config import settings
from app.core.logging_config import get_logger
from app.ingestion.ocr_engine import ocr_image_with_confidence, rasterize_pdf_page
from app.ingestion.schemas import IngestionError, PageExtraction

logger = get_logger(__name__)


def _order_blocks_column_aware(blocks: list, page_width: float) -> Tuple[str, int]:
    """
    Order PyMuPDF text blocks respecting 1-column vs 2-column reading order.

    blocks items: (x0, y0, x1, y1, text, block_no, block_type)
    """
    text_blocks = [
        (float(b[0]), float(b[1]), float(b[2]), float(b[3]), str(b[4]).strip())
        for b in blocks
        if len(b) >= 5 and (len(b) < 7 or b[6] == 0) and str(b[4]).strip()
    ]
    if not text_blocks:
        return "", 1

    mid = page_width * 0.50
    left_cols = []
    right_cols = []
    full_width = []

    for blk in text_blocks:
        x0, y0, x1, y1, txt = blk
        width = x1 - x0
        if x1 <= mid + page_width * 0.04 and width < page_width * 0.56:
            left_cols.append(blk)
        elif x0 >= mid - page_width * 0.04 and width < page_width * 0.56:
            right_cols.append(blk)
        else:
            full_width.append(blk)

    is_two_col = len(left_cols) >= 2 and len(right_cols) >= 2
    if not is_two_col:
        ordered = sorted(text_blocks, key=lambda b: (round(b[1], 1), round(b[0], 1)))
        return "\n".join(b[4] for b in ordered), 1

    col_top_y = min(min(b[1] for b in left_cols), min(b[1] for b in right_cols))
    col_bot_y = max(max(b[3] for b in left_cols), max(b[3] for b in right_cols))

    header_blocks = sorted([b for b in full_width if b[1] < col_top_y], key=lambda b: (b[1], b[0]))
    middle_full = sorted(
        [b for b in full_width if col_top_y <= b[1] <= col_bot_y], key=lambda b: (b[1], b[0])
    )
    footer_blocks = sorted([b for b in full_width if b[1] > col_bot_y], key=lambda b: (b[1], b[0]))

    left_sorted = sorted(left_cols, key=lambda b: (b[1], b[0]))
    right_sorted = sorted(right_cols, key=lambda b: (b[1], b[0]))

    ordered = header_blocks + left_sorted + middle_full + right_sorted + footer_blocks
    return "\n".join(b[4] for b in ordered), 2


def _extract_page_pdfplumber(page) -> Tuple[str, int]:
    """Layout-aware pdfplumber fallback for a single page."""
    width = float(page.width or 600)
    words = page.extract_words() or []
    if words:
        mid = width * 0.5
        gutter_hits = sum(1 for w in words if w["x0"] < mid < w["x1"])
        left_count = sum(1 for w in words if w["x1"] <= mid - 6)
        right_count = sum(1 for w in words if w["x0"] >= mid + 6)
        if left_count >= 15 and right_count >= 15 and gutter_hits <= max(3, int(len(words) * 0.04)):
            left_text = page.crop((0, 0, mid, page.height)).extract_text(layout=False) or ""
            right_text = page.crop((mid, 0, width, page.height)).extract_text(layout=False) or ""
            combined = "\n".join(part.strip() for part in (left_text, right_text) if part.strip())
            if combined:
                return combined, 2
    txt = page.extract_text(layout=False) or ""
    return txt.strip(), 1


def _pdftotext_layout_fallback(file_path: str) -> Optional[List[str]]:
    """Use Poppler `pdftotext -layout` as fallback and split by form-feed per page."""
    exe = None
    if settings.poppler_path:
        for name in ("pdftotext.exe", "pdftotext"):
            cand = os.path.join(settings.poppler_path, name)
            if os.path.exists(cand):
                exe = cand
                break
    if not exe:
        exe = shutil.which("pdftotext")
    if not exe:
        return None

    try:
        proc = subprocess.run(
            [exe, "-layout", "-enc", "UTF-8", file_path, "-"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return [p.strip() for p in proc.stdout.split("\f") if p is not None]
    except Exception as exc:
        logger.warning("pdftotext fallback failed for %s: %s", file_path, exc)
    return None


def extract_pdf_pages(file_path: str) -> List[PageExtraction]:
    """
    Extract PDF pages with layout awareness and per-page OCR fallback.
    """
    pages: List[PageExtraction] = []
    fitz_mod = None
    try:
        import pymupdf as fitz_mod  # type: ignore
    except ImportError:
        try:
            import fitz as fitz_mod  # type: ignore
        except ImportError:
            fitz_mod = None

    # Primary: PyMuPDF block extraction
    if fitz_mod is not None:
        try:
            doc = fitz_mod.open(file_path)
            try:
                if doc.page_count == 0:
                    raise IngestionError("PDF contains 0 pages.")
                for idx in range(doc.page_count):
                    page = doc[idx]
                    blocks = page.get_text("blocks")
                    txt, cols = _order_blocks_column_aware(blocks, float(page.rect.width or 600))
                    pages.append(
                        PageExtraction(
                            page_number=idx + 1,
                            method="text",
                            text=txt,
                            char_count=len(txt.strip()),
                            layout_columns=cols,
                            extractor_used="pymupdf",
                        )
                    )
            finally:
                doc.close()
        except IngestionError:
            raise
        except Exception as exc:
            logger.warning("PyMuPDF failed on %s (%s); trying pdfplumber.", file_path, exc)
            pages = []

    # Secondary: pdfplumber for missing pages or if PyMuPDF failed
    if not pages or any(p.char_count < settings.ocr_min_chars_per_page for p in pages):
        try:
            import pdfplumber

            with pdfplumber.open(file_path) as pdf:
                if not pdf.pages:
                    raise IngestionError("PDF contains 0 pages.")
                if not pages:
                    for idx, page in enumerate(pdf.pages):
                        txt, cols = _extract_page_pdfplumber(page)
                        pages.append(
                            PageExtraction(
                                page_number=idx + 1,
                                method="text",
                                text=txt,
                                char_count=len(txt.strip()),
                                layout_columns=cols,
                                extractor_used="pdfplumber",
                            )
                        )
                else:
                    for idx, p in enumerate(pages):
                        if p.char_count < settings.ocr_min_chars_per_page and idx < len(pdf.pages):
                            txt, cols = _extract_page_pdfplumber(pdf.pages[idx])
                            if len(txt.strip()) > p.char_count:
                                p.text = txt
                                p.char_count = len(txt.strip())
                                p.layout_columns = cols
                                p.extractor_used = "pdfplumber"
        except IngestionError:
            raise
        except Exception as exc:
            msg = str(exc)
            if "No /Root object" in msg or "trailer dictionary" in msg:
                raise IngestionError("PDF file is corrupted or malformed.") from exc
            logger.warning("pdfplumber failed on %s: %s", file_path, exc)

    # Tertiary: poppler pdftotext -layout if pages are still sparse
    if not pages or any(p.char_count < settings.ocr_min_chars_per_page for p in pages):
        poppler_pages = _pdftotext_layout_fallback(file_path)
        if poppler_pages:
            if not pages:
                for idx, txt in enumerate(poppler_pages):
                    if txt or idx == 0:
                        pages.append(
                            PageExtraction(
                                page_number=idx + 1,
                                method="text",
                                text=txt,
                                char_count=len(txt.strip()),
                                layout_columns=1,
                                extractor_used="pdftotext",
                            )
                        )
            else:
                for idx, p in enumerate(pages):
                    if p.char_count < settings.ocr_min_chars_per_page and idx < len(poppler_pages):
                        alt = poppler_pages[idx].strip()
                        if len(alt) > p.char_count:
                            p.text = alt
                            p.char_count = len(alt)
                            p.extractor_used = "pdftotext"

    if not pages:
        raise IngestionError("Unable to open PDF pages with PyMuPDF, pdfplumber, or pdftotext.")

    # Per-page OCR fallback for scanned/image-only pages
    low_pages = [p for p in pages if p.char_count < settings.ocr_min_chars_per_page]

    def _ocr_one(p):
        logger.info("Page %d of %s has low text (%d chars); running OCR.", p.page_number, os.path.basename(file_path), p.char_count)
        img = rasterize_pdf_page(file_path, p.page_number)
        return ocr_image_with_confidence(img)

    n_ocr = min(len(low_pages), max(1, settings.ocr_page_workers))
    if n_ocr > 1:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=n_ocr) as pool:
            ocr_results = list(pool.map(_ocr_one, low_pages))  # preserves page order; raises first error in order
    else:
        ocr_results = [_ocr_one(p) for p in low_pages]

    for p, (ocr_txt, conf, warns) in zip(low_pages, ocr_results):
        if len(ocr_txt) >= p.char_count:
            p.method = "ocr"
            p.text = ocr_txt
            p.char_count = len(ocr_txt)
            p.ocr_confidence = conf
            p.extractor_used = "tesseract"
            p.warnings.extend(warns)
        else:
            p.warnings.append("OCR yielded less text than digital layer.")

    return pages
