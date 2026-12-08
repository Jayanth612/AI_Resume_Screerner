"""Phase 2 section-aware parsing and feature extraction package."""

from app.parsing.entity_extractor import parse_resume_document
from app.parsing.schemas import ParsedResume
from app.parsing.section_segmenter import segment_into_sections
from app.parsing.skill_taxonomy import find_skills_in_text, normalize_skill_name

__all__ = [
    "parse_resume_document",
    "ParsedResume",
    "segment_into_sections",
    "find_skills_in_text",
    "normalize_skill_name",
]
