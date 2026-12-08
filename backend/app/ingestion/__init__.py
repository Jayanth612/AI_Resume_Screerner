"""Phase 1 ingestion and OCR package."""

from app.ingestion.pipeline import ingest_file
from app.ingestion.schemas import ExtractionMethod, FileType, IngestedDocument, IngestionError, PageExtraction

__all__ = [
    "ingest_file",
    "ExtractionMethod",
    "FileType",
    "IngestedDocument",
    "IngestionError",
    "PageExtraction",
]
