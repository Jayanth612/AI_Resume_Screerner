"""Structured Job Description analyzer (no import-time model loading)."""

from __future__ import annotations

import hashlib
import re
from typing import Dict, List, Optional
from pydantic import BaseModel, Field

from app.parsing.skill_taxonomy import find_skills_in_text, normalize_skill_name

MUST_HAVE_HEADERS = (
    "required", "must have", "minimum qualifications", "basic qualifications",
    "requirements", "essential", "mandatory",
)
PREFERRED_HEADERS = (
    "preferred", "nice to have", "bonus", "plus", "desired", "good to have",
)

EXP_RANGE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:-|to|–)\s*(\d+(?:\.\d+)?)\s*\+?\s*years?", re.IGNORECASE)
EXP_MIN_RE = re.compile(r"(\d+(?:\.\d+)?)\s*\+?\s*years?(?:\s+of)?\s+(?:experience|exp)", re.IGNORECASE)

DEGREE_REQ_PATTERNS = [
    ("phd", re.compile(r"\b(?:ph\.?d\.?|doctorate)\b", re.IGNORECASE)),
    ("masters", re.compile(r"\b(?:master(?:'s)?|m\.?tech|m\.?s\.?|mba)\b", re.IGNORECASE)),
    ("bachelors", re.compile(r"\b(?:bachelor(?:'s)?|b\.?tech|b\.?e\.?|b\.?s\.?|undergraduate degree)\b", re.IGNORECASE)),
]


class JobRequirements(BaseModel):
    jd_hash: str
    title: str = ""
    jd_text: str
    must_have_skills: List[str] = Field(default_factory=list)
    preferred_skills: List[str] = Field(default_factory=list)
    min_years_experience: Optional[float] = None
    max_years_experience: Optional[float] = None
    required_degree_level: Optional[str] = None
    required_fields_of_study: List[str] = Field(default_factory=list)
    target_seniority: Optional[str] = None
    key_responsibilities: List[str] = Field(default_factory=list)
    weight_overrides: Dict[str, float] = Field(default_factory=dict)
    allow_missing_must_have: int = 0


def compute_jd_hash(jd_text: str) -> str:
    return hashlib.sha256(jd_text.strip().encode("utf-8")).hexdigest()[:16]


def _detect_seniority(text_lower: str) -> Optional[str]:
    for level, kws in (
        ("lead", ("principal", "staff", "lead", "architect", "manager", "head of")),
        ("senior", ("senior", "sr.", "sr ")),
        ("mid", ("mid-level", "mid level", "software engineer ii", "sde 2", "sde ii")),
        ("junior", ("junior", "jr.", "entry level", "entry-level", "associate", "intern", "graduate")),
    ):
        if any(k in text_lower for k in kws):
            return level
    return None


def analyze_job_description(
    jd_text: str,
    title: str = "",
    weight_overrides: Optional[Dict[str, float]] = None,
    allow_missing_must_have: int = 0,
    explicit_must_have: Optional[List[str]] = None,
    explicit_preferred: Optional[List[str]] = None,
) -> JobRequirements:
    """Parse raw JD text into structured requirements without touching raw resume blobs."""
    clean_jd = (jd_text or "").strip()
    jd_hash = compute_jd_hash(clean_jd)
    lines = [ln.strip() for ln in clean_jd.splitlines() if ln.strip()]

    # Infer title from first short line if omitted
    inferred_title = title.strip()
    if not inferred_title and lines:
        first = lines[0]
        if len(first.split()) <= 8 and ":" not in first:
            inferred_title = first

    must_have: List[str] = []
    preferred: List[str] = []
    responsibilities: List[str] = []
    section_mode = "unknown"

    for ln in lines:
        low = ln.lower()
        if any(h in low for h in MUST_HAVE_HEADERS) and len(ln.split()) <= 6:
            section_mode = "must"
            continue
        if any(h in low for h in PREFERRED_HEADERS) and len(ln.split()) <= 6:
            section_mode = "pref"
            continue
        if any(h in low for h in ("responsibilities", "what you will do", "role overview")) and len(ln.split()) <= 6:
            section_mode = "resp"
            continue

        skills_here = [canon for canon, _ in find_skills_in_text(ln)]
        if section_mode == "pref" or any(w in low for w in ("preferred", "nice to have", "bonus", "a plus")):
            for s in skills_here:
                if s not in must_have and s not in preferred:
                    preferred.append(s)
        elif section_mode == "must" or any(w in low for w in ("must", "required", "mandatory", "essential")):
            for s in skills_here:
                if s not in must_have:
                    must_have.append(s)
                if s in preferred:
                    preferred.remove(s)
        else:
            for s in skills_here:
                if s not in must_have and s not in preferred:
                    preferred.append(s)

        if section_mode == "resp" or ln.startswith(("-", "•", "*")):
            responsibilities.append(ln.lstrip("-•* ").strip())

    # If JD has no explicit section split, treat top skills as must-have
    if not must_have and preferred:
        split_idx = max(1, (len(preferred) + 1) // 2)
        must_have = preferred[:split_idx]
        preferred = preferred[split_idx:]

    if explicit_must_have:
        must_have = list(dict.fromkeys(normalize_skill_name(s) for s in explicit_must_have if s.strip()))
    if explicit_preferred:
        preferred = [
            s for s in dict.fromkeys(normalize_skill_name(x) for x in explicit_preferred if x.strip())
            if s not in must_have
        ]

    # Experience bounds
    min_exp: Optional[float] = None
    max_exp: Optional[float] = None
    m_range = EXP_RANGE_RE.search(clean_jd)
    if m_range:
        min_exp = float(m_range.group(1))
        max_exp = float(m_range.group(2))
    else:
        m_min = EXP_MIN_RE.search(clean_jd)
        if m_min:
            min_exp = float(m_min.group(1))
            max_exp = min_exp + 4.0

    # Degree requirement
    req_degree: Optional[str] = None
    for lvl, pat in DEGREE_REQ_PATTERNS:
        if pat.search(clean_jd):
            req_degree = lvl
            break

    fields_of_study = []
    for field_kw in (
        "computer science", "software engineering", "data science", "information technology",
        "electrical engineering", "mechanical engineering", "mathematics", "statistics",
        "artificial intelligence", "machine learning",
    ):
        if field_kw in clean_jd.lower():
            fields_of_study.append(field_kw)

    return JobRequirements(
        jd_hash=jd_hash,
        title=inferred_title,
        jd_text=clean_jd,
        must_have_skills=must_have,
        preferred_skills=preferred,
        min_years_experience=min_exp,
        max_years_experience=max_exp,
        required_degree_level=req_degree,
        required_fields_of_study=fields_of_study,
        target_seniority=_detect_seniority(clean_jd.lower()),
        key_responsibilities=responsibilities[:12],
        weight_overrides=weight_overrides or {},
        allow_missing_must_have=allow_missing_must_have,
    )
