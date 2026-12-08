"""Section-aware resume segmentation using heading synonyms + layout/formatting cues."""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from app.parsing.schemas import CanonicalSection, ParsedSection

SECTION_SYNONYMS: Dict[CanonicalSection, Tuple[str, ...]] = {
    "summary": (
        "summary", "professional summary", "executive summary", "career summary",
        "objective", "career objective", "profile", "professional profile",
        "about me", "about", "overview",
    ),
    "experience": (
        "experience", "work experience", "professional experience", "employment history",
        "work history", "career history", "relevant experience", "internships",
        "internship experience", "industry experience", "positions held",
    ),
    "education": (
        "education", "educational background", "academic background", "academics",
        "academic qualifications", "qualifications", "education & training",
        "academic history", "degrees",
    ),
    "skills": (
        "skills", "technical skills", "core competencies", "competencies",
        "key skills", "technologies", "tech stack", "tools & technologies",
        "programming languages", "areas of expertise", "expertise",
    ),
    "projects": (
        "projects", "key projects", "personal projects", "academic projects",
        "selected projects", "notable projects", "open source", "research projects",
    ),
    "certifications": (
        "certifications", "licenses & certifications", "licenses and certifications",
        "certificates", "professional certifications", "courses & certifications",
        "training & certifications", "credentials",
    ),
    "achievements": (
        "achievements", "key achievements", "awards", "honors", "honors & awards",
        "awards & achievements", "accomplishments", "publications", "patents",
        "recognition",
    ),
    "other": (
        "languages", "interests", "hobbies", "extracurricular", "volunteering",
        "volunteer experience", "activities", "references", "declaration",
    ),
}

# Precompute normalized heading -> CanonicalSection
_HEADING_LOOKUP: Dict[str, CanonicalSection] = {}
for sec, aliases in SECTION_SYNONYMS.items():
    for alias in aliases:
        _HEADING_LOOKUP[alias.lower()] = sec

_LEADING_DECORATION_RE = re.compile(r"^(?:[\d]+[\.\)]\s*|[-•●▪◦\*#]+\s*)")
_UNDERLINE_ONLY_RE = re.compile(r"^[\-_=~•·\*]{3,}$")


def _clean_heading_candidate(line: str) -> str:
    cleaned = _LEADING_DECORATION_RE.sub("", line.strip())
    cleaned = cleaned.rstrip(":").strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned


def detect_heading(
    line: str,
    prev_blank: bool = True,
    next_is_underline: bool = False,
) -> Optional[Tuple[CanonicalSection, str, str]]:
    """
    Detect whether `line` is a section heading using synonym matching + formatting cues.

    Returns (canonical_section, raw_heading, inline_remainder) or None.
    Handles inline headings such as "SKILLS: Python, SQL, FastAPI".
    """
    raw = line.strip()
    if not raw or len(raw) > 85:
        return None
    if raw.startswith("- "):
        return None
    if "@" in raw or "http://" in raw.lower() or "https://" in raw.lower():
        return None

    # Inline colon split: e.g. "Skills: Python, Java"
    inline_remainder = ""
    heading_part = raw
    if ":" in raw:
        left, right = raw.split(":", 1)
        left_clean = _clean_heading_candidate(left)
        if left_clean.lower() in _HEADING_LOOKUP and len(left_clean.split()) <= 4:
            return _HEADING_LOOKUP[left_clean.lower()], left_clean, right.strip()

    cleaned = _clean_heading_candidate(heading_part)
    lower = cleaned.lower()
    words = cleaned.split()
    if not words or len(words) > 5:
        return None

    # Exact synonym match
    if lower in _HEADING_LOOKUP:
        # Avoid false positives when a normal sentence happens to contain a word,
        # require formatting/layout cues unless it is a 1-3 word standalone line.
        is_formatted = (
            raw.isupper()
            or raw.istitle()
            or raw.endswith(":")
            or prev_blank
            or next_is_underline
            or len(words) <= 3
        )
        if is_formatted and not raw.endswith("."):
            return _HEADING_LOOKUP[lower], cleaned, inline_remainder

    # Compound heading match: e.g., "Technical Skills & Tools" or "Work Experience & Projects"
    if (raw.isupper() or raw.istitle() or raw.endswith(":") or next_is_underline) and not raw.endswith("."):
        for sec, aliases in SECTION_SYNONYMS.items():
            for alias in aliases:
                if lower == alias or lower.startswith(alias + " &") or lower.startswith(alias + " and"):
                    return sec, cleaned, inline_remainder

    return None


def segment_into_sections(text: str) -> Tuple[Dict[CanonicalSection, str], List[CanonicalSection], List[ParsedSection]]:
    """
    Segment cleaned resume text into canonical sections.

    Returns:
      - dict mapping canonical section -> joined text (merges repeated sections cleanly)
      - list of section order encountered
      - list of ParsedSection objects
    """
    lines = text.splitlines()
    parsed_sections: List[ParsedSection] = []
    current_sec: CanonicalSection = "other"
    current_heading = "Header / Contact"
    current_lines: List[str] = []

    def _flush():
        nonlocal current_lines
        joined = "\n".join(current_lines).strip()
        if joined or current_sec != "other":
            parsed_sections.append(
                ParsedSection(
                    name=current_sec,
                    raw_heading=current_heading,
                    lines=[ln for ln in current_lines if ln.strip()],
                    text=joined,
                )
            )
        current_lines = []

    for idx, raw_line in enumerate(lines):
        stripped = raw_line.strip()
        if _UNDERLINE_ONLY_RE.match(stripped):
            continue

        prev_blank = idx == 0 or not lines[idx - 1].strip()
        next_is_underline = (
            idx + 1 < len(lines) and bool(_UNDERLINE_ONLY_RE.match(lines[idx + 1].strip()))
        )

        hit = detect_heading(raw_line, prev_blank=prev_blank, next_is_underline=next_is_underline)
        if hit:
            sec, heading_txt, remainder = hit
            _flush()
            current_sec = sec
            current_heading = heading_txt
            if remainder:
                current_lines.append(remainder)
            continue

        current_lines.append(raw_line)

    _flush()

    merged_map: Dict[CanonicalSection, str] = {}
    order: List[CanonicalSection] = []
    for ps in parsed_sections:
        if not ps.text:
            continue
        if ps.name not in merged_map:
            merged_map[ps.name] = ps.text
            order.append(ps.name)
        else:
            merged_map[ps.name] = f"{merged_map[ps.name]}\n\n{ps.text}"

    return merged_map, order, parsed_sections
