"""Hard knockout filters kept strictly separate from the soft percentage score."""

from __future__ import annotations

from typing import Any, Dict, List
from pydantic import BaseModel, Field

from app.config import settings
from app.features.jd_analyzer import JobRequirements
from app.parsing.entity_extractor import DEGREE_RANK
from app.parsing.schemas import ParsedResume


class FilterRuleResult(BaseModel):
    rule: str
    passed: bool
    expected: str
    actual: str
    reason: str


class FilterEvaluation(BaseModel):
    passed_all: bool
    knockout_reasons: List[str] = Field(default_factory=list)
    rules: List[FilterRuleResult] = Field(default_factory=list)


def evaluate_hard_filters(
    parsed: ParsedResume,
    jd: JobRequirements,
    feature_bundle: Dict[str, Any],
) -> FilterEvaluation:
    """
    Evaluate deterministic knockout rules separately from the soft score.
    Even when a candidate fails a hard filter, soft scoring still runs so the UI
    can show why they were filtered vs how they scored.
    """
    rules: List[FilterRuleResult] = []
    knockouts: List[str] = []

    # 1. Minimum parseable text / OCR quality
    min_words = 25
    text_ok = parsed.word_count >= min_words
    rules.append(
        FilterRuleResult(
            rule="parseable_content",
            passed=text_ok,
            expected=f">= {min_words} words",
            actual=f"{parsed.word_count} words",
            reason="" if text_ok else f"Insufficient extracted resume text ({parsed.word_count} words).",
        )
    )
    if not text_ok:
        knockouts.append(f"Unreadable/empty resume ({parsed.word_count} words)")

    # 2. Must-have skills knockout
    if jd.must_have_skills:
        missing = feature_bundle["skills"]["missing_must_have"]
        allowed = max(0, jd.allow_missing_must_have)
        passed_skills = len(missing) <= allowed
        rules.append(
            FilterRuleResult(
                rule="must_have_skills",
                passed=passed_skills,
                expected=f"Missing <= {allowed} of {len(jd.must_have_skills)} must-have skills",
                actual=f"Missing {len(missing)}: {', '.join(missing[:5])}" if missing else "All matched",
                reason=(
                    ""
                    if passed_skills
                    else f"Missing required must-have skill(s): {', '.join(missing)}"
                ),
            )
        )
        if not passed_skills:
            knockouts.append(f"Missing must-have skill(s): {', '.join(missing[:5])}")

    # 3. Minimum experience years
    if jd.min_years_experience is not None and jd.min_years_experience > 0:
        actual_yrs = parsed.total_experience_years
        # Allow a tiny 0.25yr tolerance for partial month rounding
        passed_exp = actual_yrs >= max(0.0, jd.min_years_experience - 0.25)
        rules.append(
            FilterRuleResult(
                rule="minimum_experience",
                passed=passed_exp,
                expected=f">= {jd.min_years_experience:.1f} years",
                actual=f"{actual_yrs:.2f} years",
                reason=(
                    ""
                    if passed_exp
                    else f"Total merged experience ({actual_yrs:.2f} yrs) below required {jd.min_years_experience:.1f} yrs."
                ),
            )
        )
        if not passed_exp:
            knockouts.append(
                f"Experience {actual_yrs:.2f} yrs < minimum {jd.min_years_experience:.1f} yrs"
            )

    # 4. Required degree level
    if jd.required_degree_level:
        req_rank = DEGREE_RANK.get(jd.required_degree_level, 0)
        actual_rank = DEGREE_RANK.get(parsed.highest_degree_level, 0)
        passed_deg = actual_rank >= req_rank
        rules.append(
            FilterRuleResult(
                rule="required_degree",
                passed=passed_deg,
                expected=jd.required_degree_level,
                actual=parsed.highest_degree_level,
                reason=(
                    ""
                    if passed_deg
                    else f"Highest degree '{parsed.highest_degree_level}' does not meet required '{jd.required_degree_level}'."
                ),
            )
        )
        if not passed_deg:
            knockouts.append(
                f"Degree '{parsed.highest_degree_level}' below required '{jd.required_degree_level}'"
            )

    # 5. Severe OCR quality warning
    if parsed.extraction.mean_ocr_confidence is not None:
        min_conf = settings.ocr_low_confidence_threshold * 0.5
        passed_ocr = parsed.extraction.mean_ocr_confidence >= min_conf
        rules.append(
            FilterRuleResult(
                rule="ocr_readability",
                passed=passed_ocr,
                expected=f">= {min_conf:.0f}% OCR confidence",
                actual=f"{parsed.extraction.mean_ocr_confidence:.1f}%",
                reason="" if passed_ocr else f"Severely degraded OCR ({parsed.extraction.mean_ocr_confidence:.1f}%).",
            )
        )
        if not passed_ocr:
            knockouts.append(f"OCR confidence too low ({parsed.extraction.mean_ocr_confidence:.1f}%)")

    return FilterEvaluation(
        passed_all=len(knockouts) == 0,
        knockout_reasons=knockouts,
        rules=rules,
    )
