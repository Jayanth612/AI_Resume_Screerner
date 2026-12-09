"""Deterministic evidence-grounded explanation generator (used directly or as Ollama fallback)."""

from __future__ import annotations

from typing import Any, Dict, List
from pydantic import BaseModel, Field

from app.features.jd_analyzer import JobRequirements
from app.parsing.schemas import ParsedResume
from app.scoring.engine import ScoringResult


class EvidenceClaim(BaseModel):
    claim: str
    evidence: str


class GapItem(BaseModel):
    gap: str
    impact: str


class StructuredExplanation(BaseModel):
    source: str  # "ollama" | "deterministic_fallback" | "local_evidence" | "hybrid_ollama"
    summary: str
    strengths: List[EvidenceClaim] = Field(default_factory=list)
    gaps: List[GapItem] = Field(default_factory=list)
    differentiating_note: str = ""
    bullet_reasons: List[str] = Field(default_factory=list)
    # --- Added by the local evidence explainer (all optional; older rows simply lack them) ---
    explanation_source: str = ""          # "local" | "hybrid" | "ollama" (legacy) | "" (old rows)
    local_summary: str = ""               # the local summary (kept when Ollama polishes `summary`)
    requirements_match: List[Dict[str, Any]] = Field(default_factory=list)
    match_summary: Dict[str, Any] = Field(default_factory=dict)
    facts: Dict[str, Any] = Field(default_factory=dict)
    risk_flags: List[Dict[str, Any]] = Field(default_factory=list)


def build_evidence_payload(
    parsed: ParsedResume,
    jd: JobRequirements,
    scoring: ScoringResult,
    percentile: float | None = None,
    tie_break: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Build compact structured evidence dict (never raw full resume text) for LLM or fallback."""
    skills_detail = scoring.feature_details.get("skills", {})
    exp_detail = scoring.feature_details.get("experience", {})
    relations = scoring.feature_details.get("relations", {})
    writing = scoring.feature_details.get("writing", {})

    evidenced_skills = []
    skills_only_listed = []
    for skill, info in skills_detail.get("skill_evidence_detail", {}).items():
        if info.get("demonstrated_in_work_or_project"):
            evidenced_skills.append(
                {
                    "skill": skill,
                    "entry": info.get("entry_label") or ", ".join(info.get("sections", [])),
                    "snippet": info.get("best_snippet", ""),
                    "is_recent": info.get("is_recent", False),
                }
            )
        else:
            skills_only_listed.append(skill)

    return {
        "candidate_name": parsed.contact.name,
        "resume_id": parsed.resume_id,
        "target_role": jd.title or "Target Role",
        "final_score_pct": scoring.final_score,
        "decision": scoring.decision,
        "percentile": percentile,
        "passed_hard_filters": scoring.passed_hard_filters,
        "knockout_reasons": scoring.filter_evaluation.knockout_reasons,
        "sub_features": scoring.sub_features,
        "evidenced_skills": evidenced_skills[:8],
        "skills_only_listed": skills_only_listed[:8],
        "missing_must_have": skills_detail.get("missing_must_have", []),
        "missing_preferred": skills_detail.get("missing_preferred", [])[:6],
        "total_experience_years": parsed.total_experience_years,
        "relevant_experience_years": exp_detail.get("relevant_years", 0.0),
        "recent_roles": [
            {
                "title": e.title,
                "company": e.company,
                "date_raw": e.date_raw,
                "duration_months": e.duration_months,
            }
            for e in parsed.experience[:3]
        ],
        "education": [
            {
                "degree": e.degree,
                "level": e.degree_level,
                "institution": e.institution,
                "year": e.year,
            }
            for e in parsed.education[:2]
        ],
        "top_achievements": [a.text for a in parsed.quantified_achievements[:3]],
        "cooccurrence_profiles": relations.get("cooccurrence_profiles", []),
        "employment_gaps": relations.get("employment_gaps", []),
        "writing_issues": writing.get("issues", [])[:3],
        "tie_break": tie_break or {},
    }


def generate_deterministic_explanation(evidence: Dict[str, Any]) -> StructuredExplanation:
    """
    Generate unique, evidence-citing strengths, gaps, and summary without generic templates.
    """
    name = evidence.get("candidate_name") or evidence.get("resume_id")
    score = float(evidence.get("final_score_pct", 0.0))
    decision = evidence.get("decision", "REVIEW")
    role = evidence.get("target_role", "the role")

    strengths: List[EvidenceClaim] = []
    gaps: List[GapItem] = []

    # Strengths grounded in work/project snippets
    for item in evidence.get("evidenced_skills", [])[:4]:
        skill = item["skill"]
        entry = item["entry"]
        snippet = item.get("snippet", "")
        recency_tag = "recently " if item.get("is_recent") else ""
        strengths.append(
            EvidenceClaim(
                claim=f"Applied {skill} {recency_tag}in '{entry}'",
                evidence=f"\"{snippet}\"" if snippet else f"Demonstrated in {entry}",
            )
        )

    # Experience evidence
    recent_roles = evidence.get("recent_roles", [])
    total_yrs = evidence.get("total_experience_years", 0.0)
    rel_yrs = evidence.get("relevant_experience_years", 0.0)
    if recent_roles:
        top_role = recent_roles[0]
        strengths.append(
            EvidenceClaim(
                claim=f"{total_yrs:.1f} yrs merged experience ({rel_yrs:.1f} yrs JD-relevant)",
                evidence=f"Most recent: '{top_role.get('title') or 'Role'} @ {top_role.get('company') or 'Employer'} ({top_role.get('date_raw') or 'dates N/A'})'",
            )
        )

    # Quantified achievements evidence
    for ach in evidence.get("top_achievements", [])[:2]:
        strengths.append(
            EvidenceClaim(
                claim="Quantified delivery impact",
                evidence=f"\"{ach}\"",
            )
        )

    # Gaps grounded in missing items or unverified claims
    missing_must = evidence.get("missing_must_have", [])
    if missing_must:
        gaps.append(
            GapItem(
                gap=f"Missing {len(missing_must)} must-have skill(s): {', '.join(missing_must[:5])}",
                impact="Triggers hard filter knockout and lowers required-skill coverage.",
            )
        )

    skills_only = evidence.get("skills_only_listed", [])
    if skills_only:
        gaps.append(
            GapItem(
                gap=f"Skills listed without Experience/Project proof: {', '.join(skills_only[:4])}",
                impact="Counts at lower confidence (0.45x) compared to work/project-evidenced skills.",
            )
        )

    missing_pref = evidence.get("missing_preferred", [])
    if missing_pref:
        gaps.append(
            GapItem(
                gap=f"Missing preferred skill(s): {', '.join(missing_pref[:4])}",
                impact="Reduces preferred-skill coverage sub-score.",
            )
        )

    for g in evidence.get("employment_gaps", [])[:2]:
        gaps.append(
            GapItem(
                gap=f"{g.get('gap_months')}-month employment gap ({g.get('start_date')} to {g.get('end_date')})",
                impact="Flagged in timeline relation check.",
            )
        )

    for w_issue in evidence.get("writing_issues", [])[:2]:
        gaps.append(GapItem(gap=w_issue, impact="Lowers writing quality sub-score."))

    if not strengths:
        strengths.append(
            EvidenceClaim(
                claim="Baseline profile parsed",
                evidence=f"Extracted {len(evidence.get('education', []))} education entry(ies) and {len(recent_roles)} role(s).",
            )
        )

    if not gaps:
        gaps.append(
            GapItem(
                gap="No critical must-have skill gaps detected",
                impact="All core requirements satisfied; ranking depends on depth and semantic fit.",
            )
        )

    # Differentiating note
    profiles = evidence.get("cooccurrence_profiles", [])
    tb = evidence.get("tie_break", {})
    diff_parts: List[str] = []
    if profiles:
        diff_parts.append(f"Profile signals: {', '.join(profiles[:2])}")
    if tb.get("tie_break_reason"):
        diff_parts.append(tb["tie_break_reason"])
    elif evidence.get("percentile") is not None:
        diff_parts.append(f"Ranks at {evidence['percentile']:.1f}th percentile of evaluated resumes")
    differentiating_note = ". ".join(diff_parts) if diff_parts else f"Score driven by {', '.join(s.claim for s in strengths[:2])}."

    if evidence.get("knockout_reasons"):
        summary = (
            f"{name} scored {score:.2f}% for {role} but was FILTERED_OUT due to: "
            + "; ".join(evidence["knockout_reasons"])
            + "."
        )
    else:
        summary = (
            f"{name} scored {score:.2f}% ({decision}) for {role} with {total_yrs:.1f} merged years "
            f"of experience and {len(evidence.get('evidenced_skills', []))} work/project-evidenced JD skills."
        )

    bullet_reasons = [f"Strength: {s.claim} — {s.evidence}" for s in strengths[:4]] + [
        f"Gap: {g.gap} ({g.impact})" for g in gaps[:3]
    ]

    return StructuredExplanation(
        source="deterministic_fallback",
        summary=summary,
        strengths=strengths,
        gaps=gaps,
        differentiating_note=differentiating_note,
        bullet_reasons=bullet_reasons,
    )
