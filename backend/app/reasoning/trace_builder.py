"""Stage-by-stage pipeline trace builder (7 canonical stages)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

from app.features.jd_analyzer import JobRequirements
from app.parsing.schemas import ParsedResume
from app.scoring.engine import ScoringResult


class TraceStage(BaseModel):
    stage: str
    status: str  # ok | warning | failed
    summary: str
    details: Dict[str, Any] = Field(default_factory=dict)


class PipelineTrace(BaseModel):
    resume_id: str
    jd_hash: str
    stages: List[TraceStage] = Field(default_factory=list)


def build_pipeline_trace(
    parsed: ParsedResume,
    jd: JobRequirements,
    scoring: ScoringResult,
    percentile: Optional[float] = None,
    tie_break: Optional[Dict[str, Any]] = None,
) -> PipelineTrace:
    """Build the 7-stage trace explaining what the system understood at every step."""
    stages: List[TraceStage] = []

    # 1. Extraction
    ext = parsed.extraction
    ext_status = "warning" if ext.warnings else "ok"
    ocr_txt = f", OCR conf {ext.mean_ocr_confidence:.1f}%" if ext.mean_ocr_confidence is not None else ""
    stages.append(
        TraceStage(
            stage="Extraction",
            status=ext_status,
            summary=(
                f"Extracted {parsed.word_count} words across {ext.page_count} page(s) via "
                f"{ext.extraction_method.upper()}{ocr_txt}."
            ),
            details={
                "file_type": ext.file_type,
                "extraction_method": ext.extraction_method,
                "page_count": ext.page_count,
                "mean_ocr_confidence": ext.mean_ocr_confidence,
                "warnings": ext.warnings,
                "content_hash": ext.content_hash,
            },
        )
    )

    # 2. Sections Found
    sec_counts = {sec: len(txt.splitlines()) for sec, txt in parsed.sections.items()}
    stages.append(
        TraceStage(
            stage="Sections Found",
            status="ok" if len(parsed.sections) >= 3 else "warning",
            summary=f"Detected {len(parsed.sections)} section(s): {', '.join(parsed.section_order) or 'none'}.",
            details={
                "section_order": parsed.section_order,
                "line_counts": sec_counts,
            },
        )
    )

    # 3. Entities Extracted
    relations = scoring.feature_details.get("relations", {})
    stages.append(
        TraceStage(
            stage="Entities Extracted",
            status="ok",
            summary=(
                f"Candidate '{parsed.contact.name}': {len(parsed.skills_normalized)} normalized skills, "
                f"{len(parsed.experience)} experience role(s) ({parsed.total_experience_years:.2f} merged yrs), "
                f"{len(parsed.education)} education, {len(parsed.projects)} project(s), "
                f"{len(parsed.quantified_achievements)} quantified achievement(s)."
            ),
            details={
                "contact": parsed.contact.model_dump(),
                "skills_normalized": parsed.skills_normalized,
                "experience_years_merged": parsed.total_experience_years,
                "highest_degree": parsed.highest_degree_level,
                "projects_count": len(parsed.projects),
                "certifications_count": len(parsed.certifications),
                "achievements_count": len(parsed.quantified_achievements),
                "cooccurrence_profiles": relations.get("cooccurrence_profiles", []),
                "employment_gaps": relations.get("employment_gaps", []),
                "role_progression": relations.get("role_progression", {}),
            },
        )
    )

    # 4. Feature Values
    sf = scoring.sub_features
    stages.append(
        TraceStage(
            stage="Feature Values",
            status="ok",
            summary=(
                f"Must-have coverage {sf.get('required_skill_coverage', 0)*100:.0f}%, "
                f"evidence skill {sf.get('evidence_skill_score', 0)*100:.0f}%, "
                f"experience {sf.get('relevant_experience', 0)*100:.0f}%, "
                f"semantic {sf.get('semantic_similarity', 0)*100:.0f}%."
            ),
            details={
                "sub_features": sf,
                "semantic_method": scoring.feature_details.get("semantic", {}).get("method"),
                "skill_history_consistency": relations.get("skill_history_consistency", {}),
            },
        )
    )

    # 5. Weighted Score Breakdown
    stages.append(
        TraceStage(
            stage="Weighted Score Breakdown",
            status="ok",
            summary=f"Weighted fusion total: {scoring.final_score:.2f}% (config v{scoring.config_version}).",
            details={
                "final_score": scoring.final_score,
                "breakdown": [b.model_dump() for b in scoring.breakdown],
            },
        )
    )

    # 6. Filter Decisions
    fe = scoring.filter_evaluation
    stages.append(
        TraceStage(
            stage="Filter Decisions",
            status="ok" if fe.passed_all else "failed",
            summary=(
                "Passed all hard knockout rules."
                if fe.passed_all
                else f"Filtered out: {'; '.join(fe.knockout_reasons)}"
            ),
            details=fe.model_dump(),
        )
    )

    # 7. Final Rank & Decision
    tb = tie_break or {}
    rank_str = f"Rank #{tb['rank']}" if tb.get("rank") else "Unranked"
    pct_str = f", {percentile:.1f}th percentile" if percentile is not None else ""
    tie_str = f" | {tb['tie_break_reason']}" if tb.get("tie_break_reason") else ""
    stages.append(
        TraceStage(
            stage="Final Rank & Decision",
            status="ok" if scoring.passed_hard_filters else "failed",
            summary=f"{scoring.decision} at {scoring.final_score:.2f}% ({rank_str}{pct_str}){tie_str}.",
            details={
                "decision": scoring.decision,
                "final_score": scoring.final_score,
                "percentile": percentile,
                "tie_break": tb,
            },
        )
    )

    return PipelineTrace(resume_id=parsed.resume_id, jd_hash=jd.jd_hash, stages=stages)
