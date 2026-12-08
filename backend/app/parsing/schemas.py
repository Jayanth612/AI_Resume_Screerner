"""Typed Pydantic schemas for Phase 2 structured resume representation."""

from __future__ import annotations

from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field

CanonicalSection = Literal[
    "summary",
    "experience",
    "education",
    "skills",
    "projects",
    "certifications",
    "achievements",
    "other",
]


class ContactInfo(BaseModel):
    name: str = "Unknown"
    emails: List[str] = Field(default_factory=list)
    phones: List[str] = Field(default_factory=list)
    links: Dict[str, List[str]] = Field(default_factory=dict)  # linkedin, github, other
    location: Optional[str] = None


class SkillOccurrence(BaseModel):
    canonical_name: str
    matched_alias: str
    section: CanonicalSection
    context_snippet: str = ""
    entry_index: Optional[int] = None
    entry_label: Optional[str] = None
    in_action_bullet: bool = False
    is_recent: bool = False
    years_associated: float = 0.0


class ExperienceEntry(BaseModel):
    title: str = ""
    company: str = ""
    start_date: Optional[str] = None  # YYYY-MM
    end_date: Optional[str] = None    # YYYY-MM or None if current
    is_current: bool = False
    duration_months: int = 0
    date_raw: str = ""
    bullets: List[str] = Field(default_factory=list)
    skills_used: List[str] = Field(default_factory=list)
    raw_block: str = ""


class EducationEntry(BaseModel):
    degree: str = ""
    degree_level: Literal["phd", "masters", "bachelors", "associate", "diploma", "high_school", "other"] = "other"
    field: str = ""
    institution: str = ""
    year: Optional[int] = None
    gpa: Optional[str] = None
    raw_block: str = ""


class ProjectEntry(BaseModel):
    name: str = ""
    description: str = ""
    bullets: List[str] = Field(default_factory=list)
    skills_used: List[str] = Field(default_factory=list)
    links: List[str] = Field(default_factory=list)
    raw_block: str = ""


class CertificationEntry(BaseModel):
    name: str
    issuer: str = ""
    year: Optional[int] = None
    raw_text: str = ""


class QuantifiedAchievement(BaseModel):
    text: str
    section: CanonicalSection
    metric_type: Literal["percentage", "currency", "scale", "duration", "count"]
    value_str: str


class EmploymentGap(BaseModel):
    start_date: str
    end_date: str
    gap_months: int


class ParsedSection(BaseModel):
    name: CanonicalSection
    raw_heading: str
    lines: List[str] = Field(default_factory=list)
    text: str = ""


class ExtractionMetadata(BaseModel):
    extraction_method: Literal["text", "ocr", "hybrid"] = "text"
    page_count: int = 1
    mean_ocr_confidence: Optional[float] = None
    warnings: List[str] = Field(default_factory=list)
    content_hash: str = ""
    file_type: str = "pdf"


class ParsedResume(BaseModel):
    """Single canonical input to scoring. Scoring never reads raw text blobs."""

    resume_id: str = ""
    filename: str = ""
    extraction: ExtractionMetadata = Field(default_factory=ExtractionMetadata)
    contact: ContactInfo = Field(default_factory=ContactInfo)
    sections: Dict[CanonicalSection, str] = Field(default_factory=dict)
    section_order: List[CanonicalSection] = Field(default_factory=list)
    skills_normalized: List[str] = Field(default_factory=list)
    skill_occurrences: List[SkillOccurrence] = Field(default_factory=list)
    experience: List[ExperienceEntry] = Field(default_factory=list)
    total_experience_months: int = 0
    total_experience_years: float = 0.0
    employment_gaps: List[EmploymentGap] = Field(default_factory=list)
    education: List[EducationEntry] = Field(default_factory=list)
    highest_degree_level: str = "other"
    projects: List[ProjectEntry] = Field(default_factory=list)
    certifications: List[CertificationEntry] = Field(default_factory=list)
    quantified_achievements: List[QuantifiedAchievement] = Field(default_factory=list)
    all_bullets: List[str] = Field(default_factory=list)
    word_count: int = 0
    cleaned_text: str = ""
