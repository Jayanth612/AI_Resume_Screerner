"""Deterministic Phase 3 scoring engine with caching and weighted fusion."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Optional
import numpy as np
from pydantic import BaseModel, Field

from app.config import ScoringWeights, settings
from app.features.feature_extractor import extract_feature_vector
from app.features.jd_analyzer import JobRequirements
from app.parsing.schemas import ParsedResume
from app.scoring.filters import FilterEvaluation, evaluate_hard_filters


class ScoreBreakdownItem(BaseModel):
    feature: str
    label: str
    raw_value: float        # [0, 1]
    weight: float           # normalized weight summing to 1.0
    contribution_pct: float # raw_value * weight * 100


class ScoringResult(BaseModel):
    cache_key: str
    config_version: str
    final_score: float                  # 0.00 - 100.00 percentage
    decision: str                       # SHORTLISTED | REVIEW | REJECTED | FILTERED_OUT
    passed_hard_filters: bool
    filter_evaluation: FilterEvaluation
    sub_features: Dict[str, float]
    weights_used: Dict[str, float]
    breakdown: List[ScoreBreakdownItem] = Field(default_factory=list)
    feature_details: Dict[str, Any] = Field(default_factory=dict)
    recent_relevant_years: float = 0.0


FEATURE_LABELS = {
    "required_skill_coverage": "Must-Have Skill Coverage",
    "preferred_skill_coverage": "Preferred Skill Coverage",
    "evidence_skill_score": "Evidence-Weighted Skill Depth",
    "relevant_experience": "Relevant Experience & Seniority",
    "semantic_similarity": "Section Semantic Alignment",
    "education_match": "Education Match",
    "achievements_impact": "Quantified Achievements & Impact",
    "writing_quality": "Writing Quality & Clarity",
    "ats_completeness": "ATS Readability & Completeness",
}

# Deterministic in-memory cache keyed by (resume_content_hash, jd_hash, config_version, weights_hash)
_SCORE_CACHE: Dict[str, ScoringResult] = {}


def resolve_weights(overrides: Optional[Dict[str, float]] = None) -> Dict[str, float]:
    base = settings.scoring_weights
    w = ScoringWeights(
        required_skill_coverage=(overrides or {}).get("required_skill_coverage", base.required_skill_coverage),
        preferred_skill_coverage=(overrides or {}).get("preferred_skill_coverage", base.preferred_skill_coverage),
        evidence_skill_score=(overrides or {}).get("evidence_skill_score", base.evidence_skill_score),
        relevant_experience=(overrides or {}).get("relevant_experience", base.relevant_experience),
        semantic_similarity=(overrides or {}).get("semantic_similarity", base.semantic_similarity),
        education_match=(overrides or {}).get("education_match", base.education_match),
        achievements_impact=(overrides or {}).get("achievements_impact", base.achievements_impact),
        writing_quality=(overrides or {}).get("writing_quality", base.writing_quality),
        ats_completeness=(overrides or {}).get("ats_completeness", base.ats_completeness),
    )
    return w.normalized()


def make_score_cache_key(
    content_hash: str,
    jd_hash: str,
    config_version: str,
    weights: Dict[str, float],
    allow_missing_must_have: int = 0,
) -> str:
    payload = json.dumps(
        {
            "c": content_hash,
            "j": jd_hash,
            "v": config_version,
            "w": {k: round(v, 6) for k, v in sorted(weights.items())},
            "m": allow_missing_must_have,
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def score_resume(
    parsed: ParsedResume,
    jd: JobRequirements,
    jd_embedding: Optional[np.ndarray] = None,
    use_transformer: bool = True,
    use_cache: bool = True,
    precomputed_section_embeddings: Optional[Dict[str, np.ndarray]] = None,
) -> ScoringResult:
    """
    Deterministic scoring engine over ParsedResume + JobRequirements.
    Produces percentage score [0.00, 100.00] and separate knockout evaluation.
    """
    weights = resolve_weights(jd.weight_overrides)
    content_hash = parsed.extraction.content_hash or hashlib.sha256(
        parsed.cleaned_text.encode("utf-8")
    ).hexdigest()
    cache_key = make_score_cache_key(
        content_hash,
        jd.jd_hash,
        settings.config_version,
        weights,
        jd.allow_missing_must_have,
    )

    if use_cache and cache_key in _SCORE_CACHE:
        return _SCORE_CACHE[cache_key]

    feature_bundle = extract_feature_vector(
        parsed,
        jd,
        jd_embedding=jd_embedding,
        use_transformer=use_transformer,
        precomputed_section_embeddings=precomputed_section_embeddings,
    )
    sub_features = feature_bundle["sub_features"]

    breakdown: List[ScoreBreakdownItem] = []
    weighted_sum = 0.0
    for key, weight in weights.items():
        raw_val = max(0.0, min(1.0, float(sub_features.get(key, 0.0))))
        contrib = raw_val * weight * 100.0
        weighted_sum += contrib
        breakdown.append(
            ScoreBreakdownItem(
                feature=key,
                label=FEATURE_LABELS.get(key, key),
                raw_value=round(raw_val, 4),
                weight=round(weight, 4),
                contribution_pct=round(contrib, 2),
            )
        )

    final_score = round(max(0.0, min(100.0, weighted_sum)), 2)
    filter_eval = evaluate_hard_filters(parsed, jd, feature_bundle)

    if not filter_eval.passed_all:
        decision = "FILTERED_OUT"
    elif final_score >= settings.shortlist_threshold:
        decision = "SHORTLISTED"
    elif final_score >= settings.review_threshold:
        decision = "REVIEW"
    else:
        decision = "REJECTED"

    res = ScoringResult(
        cache_key=cache_key,
        config_version=settings.config_version,
        final_score=final_score,
        decision=decision,
        passed_hard_filters=filter_eval.passed_all,
        filter_evaluation=filter_eval,
        sub_features=sub_features,
        weights_used={k: round(v, 4) for k, v in weights.items()},
        breakdown=breakdown,
        feature_details={
            "skills": feature_bundle["skills"],
            "experience": feature_bundle["experience"],
            "education": feature_bundle["education"],
            "semantic": feature_bundle["semantic"],
            "achievements": feature_bundle["achievements"],
            "writing": feature_bundle["writing"],
            "ats": feature_bundle["ats"],
            "relations": feature_bundle["relations"],
        },
        recent_relevant_years=float(feature_bundle["experience"].get("recent_relevant_years", 0.0)),
    )

    if use_cache:
        if len(_SCORE_CACHE) > 2000:
            _SCORE_CACHE.clear()
        _SCORE_CACHE[cache_key] = res

    return res
