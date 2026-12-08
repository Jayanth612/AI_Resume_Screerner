"""
NER stage — extracts entities from resume text using regex patterns.

Deliberately avoids running spaCy NER, which:
  (a) takes ~0.3s per resume (slow at scale)
  (b) produces noisy results on resume formatting

For the purpose of resume screening, the entities we care about are:
  - Emails and phones  → clean regex
  - Experience years   → regex
  - Candidate name     → first capitalised multi-word line in the header
  - Organisations      → lines containing org keywords
  - Dates              → year patterns and month-year patterns

All of these can be extracted in < 1ms per resume.
"""

import re

class NERError(Exception):
    pass


# ── Regex patterns ────────────────────────────────────────────────────────────

EMAIL_PATTERN      = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
PHONE_PATTERN      = re.compile(r"(\+?\d{1,3}[\s-]?)?\d{10}")
EXPERIENCE_PATTERN = re.compile(r"(\d+(?:\.\d+)?)\s*\+?\s*years?", re.IGNORECASE)
YEAR_4_PATTERN     = re.compile(r"\b(20\d{2})\b")
DATE_MY_PATTERN    = re.compile(
    r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{4}\b",
    re.IGNORECASE,
)
NAME_PATTERN       = re.compile(r"^[A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,3}$")

ORG_INDICATORS     = {
    "technologies", "solutions", "systems", "inc", "ltd", "llc", "corp",
    "university", "college", "institute", "labs", "consulting", "services",
    "engineering", "group", "enterprises", "industries", "international",
    "foundation", "academy", "school", "research",
}

HEADER_NOISE = {
    "resume", "curriculum", "vitae", "contact", "email", "phone", "address",
    "objective", "summary", "profile", "linkedin", "github",
}


def _extract_name(text: str) -> str:
    """Find the candidate name from the first few lines of the resume."""
    lines = text.split("\n")
    for line in lines[:10]:
        line = line.strip()
        # Skip empty or lines containing noise keywords
        if not line:
            continue
        line_lower = line.lower()
        if any(n in line_lower for n in HEADER_NOISE):
            continue
        # Skip lines with numbers or common symbols
        if any(c.isdigit() for c in line):
            continue
        if "@" in line or "http" in line:
            continue
        # Clean bullets / separators
        clean = re.sub(r"[|•\-_/()\[\]]", " ", line).strip()
        if NAME_PATTERN.match(clean):
            return clean
    return "Unknown"


def _extract_orgs(text: str) -> list:
    """Find organisations from lines containing typical org keywords."""
    orgs = []
    seen = set()
    for line in text.split("\n"):
        words_lower = set(line.lower().split())
        if words_lower & ORG_INDICATORS:
            org = line.strip()[:80]
            if org and org not in seen:
                orgs.append(org)
                seen.add(org)
        if len(orgs) >= 10:
            break
    return orgs


def _extract_experience_years(texts: list) -> float:
    years = []
    for text in texts:
        for m in EXPERIENCE_PATTERN.finditer(text):
            years.append(float(m.group(1)))
    if years:
        return max(years)

    # Fallback: year-span heuristic
    full = " ".join(texts)
    year_matches = [int(y) for y in YEAR_4_PATTERN.findall(full)]
    if year_matches:
        return float(max(0, max(year_matches) - min(year_matches)))
    return 0.0


def ner_stage(data: dict) -> dict:
    units = data.get("units")
    if not units:
        raise NERError("No units available for NER")

    full_text = " ".join(u["text"] for u in units)
    raw_text  = data.get("raw_text", full_text)

    emails = list(set(EMAIL_PATTERN.findall(full_text)))
    phones = list(set(PHONE_PATTERN.findall(full_text)))
    dates  = list(set(
        DATE_MY_PATTERN.findall(raw_text)
        + YEAR_4_PATTERN.findall(raw_text)
    ))
    orgs   = _extract_orgs(raw_text)
    name   = _extract_name(raw_text)
    names  = [name] if name != "Unknown" else []

    experience_years = _extract_experience_years([u["text"] for u in units])

    data.update({
        "entities": {
            "names":         names,
            "emails":        emails,
            "phones":        phones,
            "organizations": orgs,
            "dates":         dates,
        },
        "experience_years": experience_years,
    })
    return data
