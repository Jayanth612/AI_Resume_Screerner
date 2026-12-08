"""
Centralized configuration for AI Resume Screener.

All tunable weights, thresholds, model names, and binary/database paths live here
and can be overridden via environment variables or a `.env` file.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Set
from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_DIR / ".env")


def _env_float(key: str, default: float) -> float:
    val = os.getenv(key)
    if val is None or val == "":
        return default
    try:
        return float(val)
    except ValueError:
        return default


def _env_int(key: str, default: int) -> int:
    val = os.getenv(key)
    if val is None or val == "":
        return default
    try:
        return int(val)
    except ValueError:
        return default


def _env_bool(key: str, default: bool) -> bool:
    val = os.getenv(key)
    if val is None or val == "":
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def _detect_system_specs() -> Dict[str, int | float | bool]:
    logical_cpus = os.cpu_count() or 4
    physical_cpus = logical_cpus
    ram_gb = 8.0
    try:
        import psutil  # type: ignore
        physical_cpus = psutil.cpu_count(logical=False) or logical_cpus
        ram_gb = round(psutil.virtual_memory().total / (1024 ** 3), 2)
    except Exception:
        pass
    # On Windows or low-RAM (<10GB) systems, ThreadPool outperforms ProcessPool spawn overhead
    prefer_multiprocess = (os.name != "nt") and (ram_gb >= 10.0) and (physical_cpus >= 4)
    return {
        "logical_cpus": logical_cpus,
        "physical_cpus": physical_cpus,
        "ram_gb": ram_gb,
        "prefer_multiprocess": prefer_multiprocess,
    }


SYSTEM_SPECS = _detect_system_specs()


def _detect_tesseract_cmd() -> str:
    env_path = os.getenv("TESSERACT_CMD", "").strip()
    if env_path:
        return env_path
    found = shutil.which("tesseract")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        "/usr/bin/tesseract",
        "/usr/local/bin/tesseract",
    ):
        if os.path.exists(candidate):
            return candidate
    return "tesseract"


def _detect_poppler_path() -> str | None:
    env_path = os.getenv("POPPLER_PATH", "").strip()
    if env_path:
        return env_path
    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        return str(Path(pdftotext).parent)
    for candidate in (
        r"C:\Program Files\poppler\Library\bin",
        r"C:\Program Files\poppler-24.08.0\Library\bin",
        r"C:\poppler\Library\bin",
        "/usr/bin",
        "/usr/local/bin",
    ):
        if os.path.isdir(candidate):
            return candidate
    return None


@dataclass(frozen=True)
class ScoringWeights:
    required_skill_coverage: float = 0.26
    preferred_skill_coverage: float = 0.06
    evidence_skill_score: float = 0.16
    relevant_experience: float = 0.20
    semantic_similarity: float = 0.14
    education_match: float = 0.07
    achievements_impact: float = 0.05
    writing_quality: float = 0.03
    ats_completeness: float = 0.03

    def normalized(self) -> Dict[str, float]:
        raw = {
            "required_skill_coverage": max(0.0, self.required_skill_coverage),
            "preferred_skill_coverage": max(0.0, self.preferred_skill_coverage),
            "evidence_skill_score": max(0.0, self.evidence_skill_score),
            "relevant_experience": max(0.0, self.relevant_experience),
            "semantic_similarity": max(0.0, self.semantic_similarity),
            "education_match": max(0.0, self.education_match),
            "achievements_impact": max(0.0, self.achievements_impact),
            "writing_quality": max(0.0, self.writing_quality),
            "ats_completeness": max(0.0, self.ats_completeness),
        }
        total = sum(raw.values()) or 1.0
        return {k: v / total for k, v in raw.items()}


@dataclass
class AppConfig:
    # Version bumped when scoring/parsing semantics change (used in score cache key)
    config_version: str = os.getenv("APP_CONFIG_VERSION", "2.0.0")

    # Paths & Storage
    backend_dir: Path = BACKEND_DIR
    upload_dir: Path = Path(os.getenv("UPLOAD_DIR", str(BACKEND_DIR / "uploads")))
    data_dir: Path = Path(os.getenv("DATA_DIR", str(BACKEND_DIR / "data")))
    sqlite_db_path: Path = Path(
        os.getenv("SQLITE_DB_PATH", str(BACKEND_DIR / "data" / "resume_screener.db"))
    )
    database_url: str = os.getenv("DATABASE_URL", "")
    sqlite_busy_timeout_ms: int = _env_int("SQLITE_BUSY_TIMEOUT_MS", 15000)

    # External OCR / PDF Binaries
    tesseract_cmd: str = field(default_factory=_detect_tesseract_cmd)
    poppler_path: str | None = field(default_factory=_detect_poppler_path)

    # Ingestion & OCR
    allowed_extensions: Set[str] = field(
        default_factory=lambda: {".pdf", ".docx", ".jpg", ".jpeg", ".png", ".webp", ".tiff", ".tif"}
    )
    max_file_bytes: int = _env_int("MAX_FILE_BYTES", 15 * 1024 * 1024)
    ocr_dpi: int = _env_int("OCR_DPI", 300)
    ocr_min_chars_per_page: int = _env_int("OCR_MIN_CHARS_PER_PAGE", 60)
    ocr_min_image_width: int = _env_int("OCR_MIN_IMAGE_WIDTH", 1200)
    ocr_upscale_factor: float = _env_float("OCR_UPSCALE_FACTOR", 2.0)
    ocr_lang: str = os.getenv("OCR_LANG", "eng")
    ocr_psm_default: int = _env_int("OCR_PSM_DEFAULT", 3)
    ocr_psm_sparse: int = _env_int("OCR_PSM_SPARSE", 6)
    ocr_low_confidence_threshold: float = _env_float("OCR_LOW_CONFIDENCE_THRESHOLD", 60.0)

    # NLP & Local Models
    spacy_model: str = os.getenv("SPACY_MODEL", "en_core_web_sm")
    embedding_model: str = os.getenv("EMBEDDING_MODEL", "all-MiniLM-L6-v2")
    embedding_batch_size: int = _env_int("EMBEDDING_BATCH_SIZE", 64)
    semantic_max_chars: int = _env_int("SEMANTIC_MAX_CHARS", 900)
    embed_chunks_mode: str = os.getenv("EMBED_CHUNKS_MODE", "background")  # sync | background | off
    enable_language_tool: bool = os.getenv("ENABLE_LANGUAGE_TOOL", "false").lower() == "true"

    # Local LLM (Ollama) — 127.0.0.1 avoids Windows localhost IPv6 delay
    ollama_base_url: str = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    ollama_model: str = os.getenv("OLLAMA_MODEL", "llama3.2:3b")
    ollama_timeout_seconds: int = _env_int("OLLAMA_TIMEOUT_SECONDS", 15)
    ollama_probe_timeout_seconds: float = _env_float("OLLAMA_PROBE_TIMEOUT_SECONDS", 0.35)
    ollama_temperature: float = _env_float("OLLAMA_TEMPERATURE", 0.0)

    # Scoring & Decision Thresholds
    scoring_weights: ScoringWeights = field(default_factory=ScoringWeights)
    shortlist_threshold: float = _env_float("SHORTLIST_THRESHOLD", 65.0)
    review_threshold: float = _env_float("REVIEW_THRESHOLD", 45.0)
    near_tie_delta: float = _env_float("NEAR_TIE_DELTA", 0.50)
    recency_decay_halflife_years: float = _env_float("RECENCY_DECAY_HALFLIFE_YEARS", 4.0)
    skill_section_weights: Dict[str, float] = field(
        default_factory=lambda: {
            "experience": 1.00,
            "projects": 0.85,
            "certifications": 0.65,
            "summary": 0.60,
            "skills": 0.45,
            "education": 0.40,
            "other": 0.35,
        }
    )

    # Bulk Processing & Worker Threads (auto-tuned from SYSTEM_SPECS)
    batch_chunk_size: int = _env_int("BATCH_CHUNK_SIZE", 50)
    ingestion_workers: int = _env_int(
        "INGESTION_WORKERS", max(2, min(int(SYSTEM_SPECS["logical_cpus"]), 8))
    )
    scoring_workers: int = _env_int(
        "SCORING_WORKERS", max(2, min(int(SYSTEM_SPECS["logical_cpus"]), 8))
    )
    use_multiprocess_ingestion: bool = _env_bool(
        "USE_MULTIPROCESS_INGESTION", bool(SYSTEM_SPECS["prefer_multiprocess"])
    )
    chunk_word_size: int = _env_int("CHUNK_WORD_SIZE", 120)
    chunk_word_overlap: int = _env_int("CHUNK_WORD_OVERLAP", 25)
    log_level: str = os.getenv("LOG_LEVEL", "INFO")

    def ensure_dirs(self) -> None:
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.sqlite_db_path.parent.mkdir(parents=True, exist_ok=True)


settings = AppConfig()
settings.ensure_dirs()
