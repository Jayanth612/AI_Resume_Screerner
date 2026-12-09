"""Phase 2 structured entity & feature extraction from segmented resume sections."""

from __future__ import annotations

import re
from datetime import date
from typing import Dict, List, Optional, Tuple

from app.ingestion.schemas import IngestedDocument
from app.parsing.date_parser import (
    extract_date_range,
    inclusive_months,
    merge_intervals_and_compute_tenure,
)
from app.parsing.schemas import (
    CanonicalSection,
    CertificationEntry,
    ContactInfo,
    EducationEntry,
    ExperienceEntry,
    ExtractionMetadata,
    ParsedResume,
    ProjectEntry,
    QuantifiedAchievement,
    SkillOccurrence,
)
from app.parsing.section_segmenter import segment_into_sections
from app.parsing.skill_taxonomy import find_skills_in_text

EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
PHONE_RE = re.compile(r"(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3,4}\)?[\s.-]?)?\d{3,4}[\s.-]?\d{4}")
URL_RE = re.compile(r"(?:https?://)?(?:www\.)?(?:linkedin\.com/in/[\w-]+|github\.com/[\w.-]+|[a-zA-Z0-9-]+\.[a-zA-Z]{2,}(?:/[^\s,)]*)?)", re.IGNORECASE)
EDU_FIELD_IN_RE = re.compile(r" in ", re.IGNORECASE)  # "degree in field" separator (any case)
YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
GPA_RE = re.compile(r"(?:GPA|CGPA|Grade)\s*[:\-]?\s*(\d+(?:\.\d+)?(?:\s*/\s*\d+(?:\.\d+)?)?)", re.IGNORECASE)

ACTION_VERBS = {
    "accelerated", "achieved", "architected", "automated", "built", "created",
    "decreased", "delivered", "deployed", "designed", "developed", "engineered",
    "enhanced", "established", "executed", "generated", "implemented", "improved",
    "increased", "launched", "led", "managed", "migrated", "optimized", "reduced",
    "refactored", "scaled", "spearheaded", "streamlined", "trained",
}

DEGREE_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("phd", re.compile(r"\b(?:ph\.?d\.?|doctorate|doctor of philosophy)\b", re.IGNORECASE)),
    ("masters", re.compile(r"\b(?:m\.?tech|m\.?s\.?|m\.?sc|mba|master(?:'s)?|m\.?e\.?|mca)\b", re.IGNORECASE)),
    ("bachelors", re.compile(r"\b(?:b\.?tech|b\.?e\.?|b\.?s\.?|b\.?sc|bachelor(?:'s)?|bca|undergraduate)\b", re.IGNORECASE)),
    ("associate", re.compile(r"\b(?:associate(?:'s)?\s+degree|a\.?s\.?|a\.?a\.?)\b", re.IGNORECASE)),
    ("diploma", re.compile(r"\b(?:diploma|pg\s+diploma|post\s+graduate\s+diploma)\b", re.IGNORECASE)),
]

DEGREE_RANK = {
    "phd": 5,
    "masters": 4,
    "bachelors": 3,
    "associate": 2,
    "diploma": 1,
    "high_school": 0,
    "other": 0,
}

ROLE_HINT_WORDS = {
    "engineer", "developer", "scientist", "analyst", "manager", "lead", "architect",
    "consultant", "intern", "specialist", "administrator", "director", "associate",
    "researcher", "programmer", "coordinator", "designer", "officer", "sde",
}

HEADER_NOISE = {
    "resume", "curriculum vitae", "cv", "profile", "contact", "email", "phone",
    "address", "objective", "summary", "linkedin", "github", "portfolio",
}

METRIC_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("percentage", re.compile(r"\b\d+(?:\.\d+)?\s*%")),
    ("currency", re.compile(r"(?:\$|USD|INR|EUR|£|₹)\s*\d+(?:[.,]\d+)?\s*(?:[KMBkmb]|million|billion|thousand)?")),
    ("scale", re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:\+|k|K|M|B|million|billion|users|requests|rps|qps|records|rows|resumes)\b")),
    ("duration", re.compile(r"\b\d+(?:\.\d+)?\s*(?:x|times|ms|seconds|minutes|hours)\s*(?:faster|reduction|latency|speedup)?", re.IGNORECASE)),
]


def _extract_contact(header_text: str, full_text: str) -> ContactInfo:
    emails = sorted(set(EMAIL_RE.findall(full_text)))

    phones: List[str] = []
    for m in PHONE_RE.finditer(full_text[:1500]):
        digits = re.sub(r"\D", "", m.group(0))
        if 10 <= len(digits) <= 13:
            cleaned = m.group(0).strip()
            if cleaned not in phones:
                phones.append(cleaned)

    links: Dict[str, List[str]] = {"linkedin": [], "github": [], "other": []}
    for m in URL_RE.finditer(full_text[:2500]):
        url = m.group(0).strip().rstrip(".,;")
        low = url.lower()
        if any(low.endswith(ext) for ext in (".png", ".jpg", ".py", ".js", ".ts")):
            continue
        if "@" in url:
            continue
        if "linkedin.com" in low:
            if url not in links["linkedin"]:
                links["linkedin"].append(url)
        elif "github.com" in low:
            if url not in links["github"]:
                links["github"].append(url)
        elif low.startswith("http") or "portfolio" in low or "." in low:
            if url not in links["other"] and len(links["other"]) < 5:
                links["other"].append(url)

    # Candidate name heuristic from top lines of header
    name = "Unknown"
    for line in header_text.splitlines()[:10]:
        s = line.strip()
        if not s or s.startswith("- "):
            continue
        low = s.lower()
        if any(n in low for n in HEADER_NOISE):
            continue
        if "@" in s or "http" in low or any(ch.isdigit() for ch in s):
            continue
        clean = re.sub(r"[|•\-_/()\[\],]", " ", s).strip()
        words = [w for w in clean.split() if w.isalpha()]
        if 2 <= len(words) <= 4 and all(w[0].isupper() for w in words):
            name = " ".join(words)
            break

    return ContactInfo(
        name=name,
        emails=emails,
        phones=phones[:3],
        links={k: v for k, v in links.items() if v},
    )


def _split_title_company(header_line: str) -> Tuple[str, str]:
    clean = re.sub(r"\s+", " ", header_line).strip(" |-–—,")
    for sep in (" @ ", " at ", " | ", " — ", " – ", " - ", ", "):
        if sep in clean:
            left, right = clean.split(sep, 1)
            left_l, right_l = left.lower(), right.lower()
            if any(h in right_l for h in ROLE_HINT_WORDS) and not any(h in left_l for h in ROLE_HINT_WORDS):
                return right.strip(), left.strip()
            return left.strip(), right.strip()
    return clean, ""


def _parse_experience_entries(
    exp_text: str,
    ref_date: Optional[date] = None,
    extra_skills: Optional[List[str]] = None,
) -> Tuple[List[ExperienceEntry], int, float, list]:
    if not exp_text.strip():
        return [], 0, 0.0, []

    lines = [ln.strip() for ln in exp_text.splitlines() if ln.strip()]
    entries: List[ExperienceEntry] = []
    intervals = []

    current: Optional[ExperienceEntry] = None
    pending_header_lines: List[str] = []

    def _finalize(entry: Optional[ExperienceEntry]):
        if entry is None:
            return
        body = " ".join([entry.title, entry.company] + entry.bullets)
        skills = [canon for canon, _ in find_skills_in_text(body, extra_skills)]
        entry.skills_used = skills
        entries.append(entry)

    for ln in lines:
        is_bullet = ln.startswith("- ") or bool(re.match(r"^\d+\.\s+", ln))
        dr = None if is_bullet else extract_date_range(ln, ref_date=ref_date)

        if dr is not None:
            start_ym, end_ym, is_curr, raw_range = dr
            months = inclusive_months(start_ym, end_ym)
            intervals.append((start_ym, end_ym))

            # Text on the same line excluding the date range
            remainder = ln.replace(raw_range, "").strip(" |()[]-–—,")
            if pending_header_lines and not remainder:
                title, company = _split_title_company(" | ".join(pending_header_lines[-2:]))
            elif pending_header_lines and remainder:
                combined = f"{pending_header_lines[-1]} | {remainder}"
                title, company = _split_title_company(combined)
            else:
                title, company = _split_title_company(remainder)
            pending_header_lines = []

            _finalize(current)
            current = ExperienceEntry(
                title=title,
                company=company,
                start_date=start_ym.format(),
                end_date=None if is_curr else end_ym.format(),
                is_current=is_curr,
                duration_months=months,
                date_raw=raw_range,
                bullets=[],
                raw_block=ln,
            )
            continue

        if is_bullet:
            bullet_txt = re.sub(r"^(?:-\s*|\d+\.\s*)", "", ln).strip()
            if current is not None:
                current.bullets.append(bullet_txt)
                current.raw_block += "\n" + ln
            else:
                pending_header_lines.append(bullet_txt)
        else:
            # Non-bullet line without a date range: could be company/title header for next entry
            # or a continuation description of the current entry.
            if current is not None and len(current.bullets) == 0 and not current.company and len(ln.split()) <= 8:
                if any(h in ln.lower() for h in ROLE_HINT_WORDS) and not any(h in current.title.lower() for h in ROLE_HINT_WORDS):
                    current.company = current.title
                    current.title = ln
                else:
                    current.company = ln
                current.raw_block += "\n" + ln
            elif current is not None and len(ln.split()) > 8:
                current.bullets.append(ln)
                current.raw_block += "\n" + ln
            else:
                pending_header_lines.append(ln)
                if len(pending_header_lines) > 3:
                    pending_header_lines = pending_header_lines[-2:]

    _finalize(current)

    # Fallback if experience section had bullets/text but no date ranges
    if not entries and lines:
        bullets = [re.sub(r"^(?:-\s*|\d+\.\s*)", "", ln).strip() for ln in lines]
        skills = [canon for canon, _ in find_skills_in_text(" ".join(bullets), extra_skills)]
        entries.append(
            ExperienceEntry(
                title="Experience Summary",
                company="",
                bullets=bullets,
                skills_used=skills,
                raw_block=exp_text,
            )
        )

    total_months, total_years, gaps = merge_intervals_and_compute_tenure(intervals)
    return entries, total_months, total_years, gaps


def _parse_education_entries(edu_text: str) -> Tuple[List[EducationEntry], str]:
    if not edu_text.strip():
        return [], "other"

    blocks = [b.strip() for b in re.split(r"\n\s*\n", edu_text) if b.strip()]
    if len(blocks) == 1 and len(blocks[0].splitlines()) > 3:
        # Group lines when entries weren't blank-line separated
        blocks = [ln.strip() for ln in edu_text.splitlines() if ln.strip()]

    entries: List[EducationEntry] = []
    highest_level = "other"

    for blk in blocks:
        level = "other"
        degree_str = ""
        for lvl, pat in DEGREE_PATTERNS:
            m = pat.search(blk)
            if m:
                level = lvl
                degree_str = m.group(0)
                break

        if DEGREE_RANK.get(level, 0) > DEGREE_RANK.get(highest_level, 0):
            highest_level = level

        years = [int(y) for y in YEAR_RE.findall(blk)]
        grad_year = max(years) if years else None
        gpa_m = GPA_RE.search(blk)
        gpa = gpa_m.group(1) if gpa_m else None

        # Heuristic for institution & field
        inst = ""
        field = ""
        for ln in blk.splitlines():
            low = ln.lower()
            if any(k in low for k in ("university", "college", "institute", "school", "academy")):
                inst = ln.strip()[:100]
            # Case-insensitive split: OCR text often has "In"/"IN" (e.g. "Master's In Homeland Security").
            # The old code checked the lowercased line but split the original on lowercase " in ",
            # so split() returned a single part and [1] raised IndexError.
            in_match = EDU_FIELD_IN_RE.search(ln)
            if in_match and not field:
                field = re.split(r"[,|]", ln[in_match.end():], maxsplit=1)[0].strip()[:80]

        entries.append(
            EducationEntry(
                degree=degree_str or next((x.strip()[:80] for x in blk.splitlines() if x.strip()), ""),
                degree_level=level,  # type: ignore[arg-type]
                field=field,
                institution=inst,
                year=grad_year,
                gpa=gpa,
                raw_block=blk,
            )
        )

    return entries, highest_level


def _parse_projects(proj_text: str, extra_skills: Optional[List[str]] = None) -> List[ProjectEntry]:
    if not proj_text.strip():
        return []

    entries: List[ProjectEntry] = []
    current: Optional[ProjectEntry] = None

    for raw_ln in proj_text.splitlines():
        ln = raw_ln.strip()
        if not ln:
            continue
        is_bullet = ln.startswith("- ") or bool(re.match(r"^\d+\.\s+", ln))
        if not is_bullet and (len(ln.split()) <= 10 or ":" in ln or "|" in ln):
            if current is not None:
                body = " ".join([current.name, current.description] + current.bullets)
                current.skills_used = [c for c, _ in find_skills_in_text(body, extra_skills)]
                entries.append(current)
            name_part = ln.split(":", 1)[0].split("|", 1)[0].strip()
            desc_part = ln.split(":", 1)[1].strip() if ":" in ln else ""
            urls = URL_RE.findall(ln)
            current = ProjectEntry(
                name=name_part[:100],
                description=desc_part,
                links=urls,
                raw_block=ln,
            )
        else:
            bullet_txt = re.sub(r"^(?:-\s*|\d+\.\s*)", "", ln).strip()
            if current is None:
                current = ProjectEntry(name="Project", bullets=[bullet_txt], raw_block=ln)
            else:
                current.bullets.append(bullet_txt)
                current.raw_block += "\n" + ln

    if current is not None:
        body = " ".join([current.name, current.description] + current.bullets)
        current.skills_used = [c for c, _ in find_skills_in_text(body, extra_skills)]
        entries.append(current)

    return entries


def _parse_certifications(cert_text: str) -> List[CertificationEntry]:
    if not cert_text.strip():
        return []
    items: List[CertificationEntry] = []
    for ln in cert_text.splitlines():
        s = re.sub(r"^(?:-\s*|\d+\.\s*)", "", ln.strip()).strip()
        if not s:
            continue
        years = [int(y) for y in YEAR_RE.findall(s)]
        yr = max(years) if years else None
        issuer = ""
        name = s
        for sep in (" - ", " | ", " by ", ", "):
            if sep in s:
                left, right = s.split(sep, 1)
                name, issuer = left.strip(), right.strip()
                break
        items.append(CertificationEntry(name=name[:120], issuer=issuer[:80], year=yr, raw_text=s))
    return items


def _extract_quantified_achievements(sections: Dict[CanonicalSection, str]) -> List[QuantifiedAchievement]:
    results: List[QuantifiedAchievement] = []
    seen = set()
    for sec in ("experience", "projects", "achievements", "summary"):
        txt = sections.get(sec, "")
        if not txt:
            continue
        for ln in txt.splitlines():
            clean = re.sub(r"^(?:-\s*|\d+\.\s*)", "", ln.strip()).strip()
            if len(clean) < 12:
                continue
            for mtype, pat in METRIC_PATTERNS:
                m = pat.search(clean)
                if m:
                    key = (clean[:80], mtype)
                    if key not in seen:
                        seen.add(key)
                        results.append(
                            QuantifiedAchievement(
                                text=clean[:240],
                                section=sec,  # type: ignore[arg-type]
                                metric_type=mtype,  # type: ignore[arg-type]
                                value_str=m.group(0).strip(),
                            )
                        )
                    break
    return results


def _collect_skill_occurrences(
    sections: Dict[CanonicalSection, str],
    experience: List[ExperienceEntry],
    projects: List[ProjectEntry],
    extra_skills: Optional[List[str]] = None,
    ref_date: Optional[date] = None,
) -> Tuple[List[str], List[SkillOccurrence]]:
    today = ref_date or date.today()
    occurrences: List[SkillOccurrence] = []
    canonical_set = set()

    # Experience entries with recency + duration
    for idx, exp in enumerate(experience):
        recency_years = 99.0
        if exp.is_current:
            recency_years = 0.0
        elif exp.end_date:
            try:
                ey, em = map(int, exp.end_date.split("-"))
                recency_years = max(0.0, ((today.year - ey) * 12 + (today.month - em)) / 12.0)
            except ValueError:
                pass
        is_recent = recency_years <= 2.5
        years_assoc = round(exp.duration_months / 12.0, 2)
        label = f"{exp.title} @ {exp.company}".strip(" @") or f"Experience #{idx + 1}"

        lines = [f"{exp.title} {exp.company}".strip()] + exp.bullets
        for line in lines:
            if not line.strip():
                continue
            first_word = line.strip().split()[0].lower().rstrip(".,:")
            has_action = first_word in ACTION_VERBS
            for canon, alias in find_skills_in_text(line, extra_skills):
                canonical_set.add(canon)
                occurrences.append(
                    SkillOccurrence(
                        canonical_name=canon,
                        matched_alias=alias,
                        section="experience",
                        context_snippet=line[:160],
                        entry_index=idx,
                        entry_label=label,
                        in_action_bullet=has_action,
                        is_recent=is_recent,
                        years_associated=years_assoc,
                    )
                )

    # Projects
    for idx, proj in enumerate(projects):
        lines = [f"{proj.name} {proj.description}".strip()] + proj.bullets
        for line in lines:
            if not line.strip():
                continue
            first_word = line.strip().split()[0].lower().rstrip(".,:")
            has_action = first_word in ACTION_VERBS
            for canon, alias in find_skills_in_text(line, extra_skills):
                canonical_set.add(canon)
                occurrences.append(
                    SkillOccurrence(
                        canonical_name=canon,
                        matched_alias=alias,
                        section="projects",
                        context_snippet=line[:160],
                        entry_index=idx,
                        entry_label=proj.name,
                        in_action_bullet=has_action,
                        is_recent=True,
                        years_associated=0.5,
                    )
                )

    # Remaining sections (skills, summary, certifications, education, achievements, other)
    for sec in ("skills", "certifications", "summary", "education", "achievements", "other"):
        txt = sections.get(sec, "")
        if not txt:
            continue
        for line in txt.splitlines():
            clean = line.strip()
            if not clean:
                continue
            for canon, alias in find_skills_in_text(clean, extra_skills):
                canonical_set.add(canon)
                occurrences.append(
                    SkillOccurrence(
                        canonical_name=canon,
                        matched_alias=alias,
                        section=sec,  # type: ignore[arg-type]
                        context_snippet=clean[:160],
                    )
                )

    return sorted(canonical_set), occurrences


def parse_resume_document(
    ingested: IngestedDocument,
    resume_id: str = "",
    extra_skills: Optional[List[str]] = None,
    ref_date: Optional[date] = None,
) -> ParsedResume:
    """
    Phase 2 entry point: turn an IngestedDocument into a typed ParsedResume schema.
    """
    text = ingested.cleaned_text or ingested.raw_text
    sections, order, _ = segment_into_sections(text)

    header_text = sections.get("other", "\n".join(text.splitlines()[:12]))
    contact = _extract_contact(header_text, text)

    exp_entries, total_months, total_years, gaps = _parse_experience_entries(
        sections.get("experience", ""),
        ref_date=ref_date,
        extra_skills=extra_skills,
    )
    edu_entries, highest_degree = _parse_education_entries(sections.get("education", ""))
    proj_entries = _parse_projects(sections.get("projects", ""), extra_skills=extra_skills)
    cert_entries = _parse_certifications(sections.get("certifications", ""))
    achievements = _extract_quantified_achievements(sections)

    skills_norm, skill_occ = _collect_skill_occurrences(
        sections,
        exp_entries,
        proj_entries,
        extra_skills=extra_skills,
        ref_date=ref_date,
    )

    all_bullets: List[str] = []
    for e in exp_entries:
        all_bullets.extend(e.bullets)
    for p in proj_entries:
        all_bullets.extend(p.bullets)

    return ParsedResume(
        resume_id=resume_id,
        filename=ingested.filename,
        extraction=ExtractionMetadata(
            extraction_method=ingested.extraction_method,
            page_count=ingested.page_count,
            mean_ocr_confidence=ingested.mean_ocr_confidence,
            warnings=ingested.warnings,
            content_hash=ingested.content_hash,
            file_type=ingested.file_type,
        ),
        contact=contact,
        sections=sections,
        section_order=order,
        skills_normalized=skills_norm,
        skill_occurrences=skill_occ,
        experience=exp_entries,
        total_experience_months=total_months,
        total_experience_years=total_years,
        employment_gaps=gaps,
        education=edu_entries,
        highest_degree_level=highest_degree,
        projects=proj_entries,
        certifications=cert_entries,
        quantified_achievements=achievements,
        all_bullets=all_bullets,
        word_count=len(text.split()),
        cleaned_text=text,
    )
