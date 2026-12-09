"""OpenCV preprocessing + Tesseract OCR engine with per-word confidence."""

from __future__ import annotations

import os
import shutil
from typing import List, Optional, Tuple

import numpy as np
from PIL import Image

from app.config import settings
from app.core.logging_config import get_logger
from app.ingestion.schemas import IngestionError

logger = get_logger(__name__)

try:
    import cv2  # type: ignore
    HAS_CV2 = True
except ImportError:
    cv2 = None  # type: ignore
    HAS_CV2 = False


def verify_tesseract_available() -> str:
    """Return resolved Tesseract command or raise an actionable IngestionError."""
    cmd = settings.tesseract_cmd
    if os.path.isabs(cmd):
        if os.path.exists(cmd):
            return cmd
    else:
        found = shutil.which(cmd)
        if found:
            return found
    raise IngestionError(
        f"Tesseract OCR binary not found (configured: '{cmd}'). "
        "Install Tesseract OCR and set TESSERACT_CMD in backend/.env or PATH."
    )


def verify_poppler_available() -> Optional[str]:
    """Verify poppler binaries (pdftoppm / pdftotext) are reachable."""
    poppler_dir = settings.poppler_path
    if poppler_dir:
        for exe in ("pdftoppm.exe", "pdftoppm", "pdftotext.exe", "pdftotext"):
            if os.path.exists(os.path.join(poppler_dir, exe)):
                return poppler_dir
    if shutil.which("pdftoppm") or shutil.which("pdftotext"):
        return poppler_dir
    raise IngestionError(
        f"Poppler utilities not found (configured POPPLER_PATH='{poppler_dir}'). "
        "Install Poppler and set POPPLER_PATH in backend/.env or add Library/bin to PATH."
    )


def _remove_borders(gray: np.ndarray) -> np.ndarray:
    """Trim dark outer scan margins if present."""
    h, w = gray.shape[:2]
    if h < 40 or w < 40:
        return gray
    # Binary mask of foreground (non-white) pixels
    _, mask = cv2.threshold(gray, 240, 255, cv2.THRESH_BINARY_INV)
    coords = cv2.findNonZero(mask)
    if coords is None:
        return gray
    x, y, bw, bh = cv2.boundingRect(coords)
    pad = 8
    x0 = max(0, x - pad)
    y0 = max(0, y - pad)
    x1 = min(w, x + bw + pad)
    y1 = min(h, y + bh + pad)
    if (x1 - x0) > w * 0.35 and (y1 - y0) > h * 0.35:
        return gray[y0:y1, x0:x1]
    return gray


def _deskew(binary: np.ndarray) -> np.ndarray:
    """Estimate skew angle from foreground pixels and rotate back if modest skew."""
    inv = cv2.bitwise_not(binary)
    coords = np.column_stack(np.where(inv > 0))
    if len(coords) < 200:
        return binary
    rect = cv2.minAreaRect(coords)
    angle = rect[-1]
    if angle < -45:
        angle = -(90 + angle)
    else:
        angle = -angle
    # Only correct realistic scan skew (0.5 to 12 degrees)
    if abs(angle) < 0.5 or abs(angle) > 12.0:
        return binary
    h, w = binary.shape[:2]
    center = (w // 2, h // 2)
    mat = cv2.getRotationMatrix2D(center, angle, 1.0)
    return cv2.warpAffine(
        binary,
        mat,
        (w, h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )


def preprocess_image_for_ocr(pil_image: Image.Image) -> Image.Image:
    """
    OpenCV preprocessing pipeline:
      1. Grayscale conversion
      2. Upscale small images
      3. Border removal
      4. Bilateral / Gaussian denoising
      5. Adaptive or Otsu thresholding
      6. Deskew
    """
    if not HAS_CV2:
        logger.warning("OpenCV (cv2) not installed; falling back to Pillow grayscale OCR preprocessing.")
        gray_pil = pil_image.convert("L")
        if gray_pil.width < settings.ocr_min_image_width:
            scale = settings.ocr_min_image_width / max(gray_pil.width, 1)
            gray_pil = gray_pil.resize(
                (int(gray_pil.width * scale), int(gray_pil.height * scale)),
                Image.Resampling.BICUBIC,
            )
        return gray_pil

    rgb = np.array(pil_image.convert("RGB"))
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)

    # Upscale small/low-res images
    h, w = gray.shape[:2]
    if w < settings.ocr_min_image_width:
        scale = min(settings.ocr_upscale_factor, settings.ocr_min_image_width / max(w, 1))
        scale = max(scale, 1.5)
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)

    # Remove dark scanner borders
    gray = _remove_borders(gray)

    # Denoise while preserving edges
    denoised = cv2.bilateralFilter(gray, d=5, sigmaColor=50, sigmaSpace=50)

    # Use adaptive thresholding when illumination varies widely; Otsu otherwise
    std_dev = float(np.std(denoised))
    if std_dev < 38.0:
        thresh = cv2.adaptiveThreshold(
            denoised, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 11
        )
    else:
        _, thresh = cv2.threshold(denoised, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

    deskewed = _deskew(thresh)
    return Image.fromarray(deskewed)


def _reconstruct_text_and_confidence(data: dict) -> Tuple[str, float]:
    """Reconstruct line-ordered text and mean word confidence from a single Tesseract image_to_data call."""
    n = len(data.get("text", []))
    lines: dict[tuple[int, int, int], List[str]] = {}
    valid_confs: List[float] = []

    blocks = data.get("block_num", [0] * n)
    pars = data.get("par_num", [0] * n)
    lines_num = data.get("line_num", [0] * n)
    words = data.get("text", [])
    confs = data.get("conf", [])

    for i in range(n):
        word = str(words[i]).strip()
        if not word:
            continue
        key = (int(blocks[i]), int(pars[i]), int(lines_num[i]))
        lines.setdefault(key, []).append(word)
        try:
            c = float(confs[i])
            if c >= 0:
                valid_confs.append(c)
        except (TypeError, ValueError):
            continue

    ordered_lines: List[str] = []
    prev_bp = None
    for (blk, par, ln) in sorted(lines.keys()):
        if prev_bp is not None and (blk, par) != prev_bp:
            ordered_lines.append("")
        prev_bp = (blk, par)
        ordered_lines.append(" ".join(lines[(blk, par, ln)]))

    text = "\n".join(ordered_lines).strip()
    mean_conf = round(sum(valid_confs) / len(valid_confs), 2) if valid_confs else 0.0
    return text, mean_conf


_TESS_ENV = None


def _tesseract_env() -> dict:
    global _TESS_ENV
    if _TESS_ENV is None:
        env = dict(os.environ)
        env["OMP_THREAD_LIMIT"] = str(settings.ocr_omp_threads)
        _TESS_ENV = env
    return _TESS_ENV


def ocr_image_with_confidence(
    pil_image: Image.Image,
    psm: Optional[int] = None,
) -> Tuple[str, float, List[str]]:
    """
    Run Tesseract OCR on a PIL image in a single image_to_data pass and return
    (text, mean_confidence, warnings).
    """
    try:
        import pytesseract
    except ImportError as exc:
        raise IngestionError(
            "pytesseract is not installed. Run: pip install pytesseract"
        ) from exc

    pytesseract.pytesseract.tesseract_cmd = verify_tesseract_available()
    if settings.ocr_omp_threads > 0 and "OMP_THREAD_LIMIT" not in os.environ:
        # Parallel resume workers already saturate the CPU; Tesseract's own OpenMP threads only oversubscribe it.
        # Applied ONLY to the env of the tesseract child process (pytesseract reads its module-level
        # `environ`), so torch / numpy in this process are not throttled.
        pytesseract.pytesseract.environ = _tesseract_env()
    psm_val = psm if psm is not None else settings.ocr_psm_default
    config_str = f"--oem 3 --psm {psm_val}"
    warnings: List[str] = []

    processed = preprocess_image_for_ocr(pil_image)

    data = pytesseract.image_to_data(
        processed,
        lang=settings.ocr_lang,
        config=config_str,
        output_type=pytesseract.Output.DICT,
    )
    text, mean_conf = _reconstruct_text_and_confidence(data)

    # Retry once with sparse PSM 6 only if PSM 3 yielded almost nothing
    if len(text) < 40 and psm_val != settings.ocr_psm_sparse:
        sparse_cfg = f"--oem 3 --psm {settings.ocr_psm_sparse}"
        alt_data = pytesseract.image_to_data(
            processed,
            lang=settings.ocr_lang,
            config=sparse_cfg,
            output_type=pytesseract.Output.DICT,
        )
        alt_text, alt_conf = _reconstruct_text_and_confidence(alt_data)
        if len(alt_text) > len(text):
            text, mean_conf = alt_text, alt_conf

    if mean_conf > 0 and mean_conf < settings.ocr_low_confidence_threshold:
        warnings.append(f"Low OCR confidence ({mean_conf:.1f}% < {settings.ocr_low_confidence_threshold:.0f}%).")
    if not text:
        warnings.append("OCR produced empty text.")

    return text, mean_conf, warnings


def rasterize_pdf_page(file_path: str, page_number: int) -> Image.Image:
    """Rasterize a single 1-indexed PDF page at configured DPI using pdf2image + poppler."""
    try:
        from pdf2image import convert_from_path
    except ImportError as exc:
        raise IngestionError("pdf2image is not installed. Run: pip install pdf2image") from exc

    poppler_dir = verify_poppler_available()
    kwargs = {
        "dpi": settings.ocr_dpi,
        "first_page": page_number,
        "last_page": page_number,
        # PPM instead of PNG: same lossless pixels (verified identical), ~2.7x faster (no PNG compress/decompress)
        "fmt": "ppm",
    }
    if poppler_dir:
        kwargs["poppler_path"] = poppler_dir

    images = convert_from_path(file_path, **kwargs)
    if not images:
        raise IngestionError(f"Poppler failed to rasterize page {page_number} of {os.path.basename(file_path)}")
    return images[0]
