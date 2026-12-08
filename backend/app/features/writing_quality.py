"""Offline writing quality & ATS readability analyzer (with optional LanguageTool)."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Dict, List

from app.config import settings
from app.parsing.entity_extractor import ACTION_VERBS
from app.parsing.schemas import ParsedResume

WEAK_OPENERS = (
    "responsible for", "worked on", "helped with", "assisted in",
    "duties included", "tasked with", "involved in", "participated in",
)

_LT_TOOL = None


def _get_language_tool():
    global _LT_TOOL
    if not settings.enable_language_tool:
        return None
    if _LT_TOOL is None:
        try:
            import language_tool_python  # type: ignore
            _LT_TOOL = language_tool_python.LanguageTool("en-US")
        except Exception:
            _LT_TOOL = False
    return _LT_TOOL if _LT_TOOL else None


def evaluate_writing_quality(parsed: ParsedResume) -> Dict[str, Any]:
    """
    Evaluate grammar/spelling, bullet clarity, action-verb usage, length, and consistency.
    Returns normalized score in [0, 1] and concrete findings for Resume Prep & traces.
    """
    bullets = parsed.all_bullets
    issues: List[str] = []

    lt = _get_language_tool()
    grammar_score = 0.85
    lt_issue_count = 0
    if lt is not None and parsed.cleaned_text:
        matches = lt.check(parsed.cleaned_text[:6000])
        # Ignore minor whitespace/typographical rules on PDF line breaks
        significant = [m for m in matches if m.ruleIssueType in ("grammar", "misspelling")]
        lt_issue_count = len(significant)
        grammar_score = max(0.2, 1.0 - min(0.8, lt_issue_count * 0.06))
        for m in significant[:5]:
            issues.append(f"Grammar/spelling: {m.message}")
    else:
        # Documented deterministic offline fallback heuristic
        text = parsed.cleaned_text
        double_spaces = len(re.findall(r"[^\n] {3,}", text))
        repeated_words = len(re.findall(r"\b([a-zA-Z]{2,})\s+\1\b", text, re.IGNORECASE))
        lowercase_bullet_starts = sum(1 for b in bullets if b and b[0].islower())
        penalty = (
            min(0.20, repeated_words * 0.07)
            + min(0.15, double_spaces * 0.03)
            + min(0.20, (lowercase_bullet_starts / max(len(bullets), 1)) * 0.25)
        )
        grammar_score = max(0.35, 0.95 - penalty)
        if repeated_words:
            issues.append(f"Detected {repeated_words} repeated consecutive word(s).")
        if lowercase_bullet_starts > 0:
            issues.append(f"{lowercase_bullet_starts} bullet(s) start with a lowercase letter.")

    # Action verb ratio & weak openers
    if bullets:
        action_hits = 0
        weak_hits = 0
        ideal_len_hits = 0
        for b in bullets:
            low = b.lower().strip()
            first = low.split()[0].rstrip(".,:") if low.split() else ""
            if first in ACTION_VERBS:
                action_hits += 1
            if any(low.startswith(w) for w in WEAK_OPENERS):
                weak_hits += 1
            wc = len(b.split())
            if 8 <= wc <= 32:
                ideal_len_hits += 1

        action_ratio = action_hits / len(bullets)
        clarity_ratio = ideal_len_hits / len(bullets)
        weak_penalty = min(0.25, (weak_hits / len(bullets)) * 0.4)
        if action_ratio < 0.45:
            issues.append(f"Only {action_hits}/{len(bullets)} bullets open with strong action verbs.")
        if weak_hits > 0:
            issues.append(f"{weak_hits} bullet(s) use passive/weak openers (e.g. 'responsible for').")
    else:
        action_ratio = 0.25
        clarity_ratio = 0.40
        weak_penalty = 0.15
        issues.append("No structured bullet points detected in Experience/Projects.")

    # Length suitability (ideal 220-1100 words for 1-2 page resume)
    wc = parsed.word_count
    if 200 <= wc <= 1200:
        length_score = 1.0
    elif wc < 200:
        length_score = max(0.2, wc / 200.0)
        issues.append(f"Resume text is quite short ({wc} words).")
    else:
        length_score = max(0.55, 1.0 - (wc - 1200) / 2500.0)
        issues.append(f"Resume is lengthy ({wc} words); consider tightening bullets.")

    # Bullet repetition check
    if bullets:
        first_words = [b.lower().split()[0] for b in bullets if b.split()]
        most_common_cnt = Counter(first_words).most_common(1)[0][1] if first_words else 0
        repetition_penalty = 0.10 if len(bullets) >= 4 and most_common_cnt > len(bullets) * 0.5 else 0.0
    else:
        repetition_penalty = 0.0

    score = (
        0.35 * grammar_score
        + 0.30 * action_ratio
        + 0.20 * clarity_ratio
        + 0.15 * length_score
        - weak_penalty
        - repetition_penalty
    )
    score = round(max(0.0, min(1.0, score)), 4)

    return {
        "score": score,
        "grammar_score": round(grammar_score, 4),
        "action_verb_ratio": round(action_ratio, 4),
        "bullet_clarity_ratio": round(clarity_ratio, 4),
        "length_score": round(length_score, 4),
        "language_tool_used": lt is not None,
        "lt_issue_count": lt_issue_count,
        "issues": issues,
    }


def evaluate_ats_completeness(parsed: ParsedResume) -> Dict[str, Any]:
    """Evaluate section coverage, contact completeness, parseability, and OCR confidence."""
    present_core = [s for s in ("experience", "education", "skills") if parsed.sections.get(s)]
    bonus_sections = [s for s in ("summary", "projects", "certifications") if parsed.sections.get(s)]

    section_score = (len(present_core) / 3.0) * 0.75 + (min(len(bonus_sections), 2) / 2.0) * 0.25

    contact_checks = [
        parsed.contact.name != "Unknown",
        bool(parsed.contact.emails),
        bool(parsed.contact.phones),
        bool(parsed.contact.links),
    ]
    contact_score = sum(1 for c in contact_checks if c) / 4.0

    ocr_factor = 1.0
    if parsed.extraction.mean_ocr_confidence is not None:
        ocr_factor = max(0.35, min(1.0, parsed.extraction.mean_ocr_confidence / 85.0))

    warning_penalty = min(0.2, len(parsed.extraction.warnings) * 0.06)
    score = max(0.0, min(1.0, 0.50 * section_score + 0.30 * contact_score + 0.20 * ocr_factor - warning_penalty))

    missing_items: List[str] = []
    for s in ("experience", "education", "skills"):
        if not parsed.sections.get(s):
            missing_items.append(f"Missing '{s}' section")
    if parsed.contact.name == "Unknown":
        missing_items.append("Candidate name not clearly detected at top")
    if not parsed.contact.emails:
        missing_items.append("Missing email address")
    if not parsed.contact.phones:
        missing_items.append("Missing phone number")

    return {
        "score": round(score, 4),
        "section_score": round(section_score, 4),
        "contact_score": round(contact_score, 4),
        "ocr_factor": round(ocr_factor, 4),
        "missing_items": missing_items,
    }
