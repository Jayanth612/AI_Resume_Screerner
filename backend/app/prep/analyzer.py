"""Phase 7 Resume Preparation & Counterfactual Score-Gain Simulator."""

from __future__ import annotations

import copy
import re
from typing import Any, Dict, List

from app.features.jd_analyzer import JobRequirements, analyze_job_description
from app.features.writing_quality import WEAK_OPENERS
from app.ingestion.schemas import IngestedDocument
from app.parsing.entity_extractor import ACTION_VERBS, parse_resume_document
from app.parsing.schemas import ExperienceEntry, ParsedResume, QuantifiedAchievement, SkillOccurrence
from app.scoring.engine import ScoringResult, score_resume

STRONG_REWRITE_VERBS = ["Engineered", "Architected", "Implemented", "Optimized", "Automated", "Delivered"]


def _detect_weak_bullets_and_rewrites(
    parsed: ParsedResume,
    missing_skills: List[str],
) -> List[Dict[str, str]]:
    """Find weak or unquantified bullets and generate concrete action+task+metric rewrites."""
    rewrites: List[Dict[str, str]] = []
    bullets_with_context: List[tuple[str, str]] = []
    for exp in parsed.experience:
        label = f"{exp.title} @ {exp.company}".strip(" @") or "Experience"
        for b in exp.bullets:
            bullets_with_context.append((b, label))
    for proj in parsed.projects:
        label = proj.name or "Project"
        for b in proj.bullets:
            bullets_with_context.append((b, label))

    for idx, (bullet, ctx) in enumerate(bullets_with_context):
        low = bullet.lower().strip()
        words = low.split()
        first = words[0].rstrip(".,:") if words else ""
        has_weak_opener = any(low.startswith(w) for w in WEAK_OPENERS)
        has_action = first in ACTION_VERBS
        has_number = bool(re.search(r"\d", bullet))
        is_too_short = len(words) < 7

        if not (has_weak_opener or not has_action or not has_number or is_too_short):
            continue

        reasons = []
        if has_weak_opener:
            reasons.append("uses passive opener")
        elif not has_action:
            reasons.append("does not start with a strong action verb")
        if not has_number:
            reasons.append("lacks measurable metric/scale")
        if is_too_short:
            reasons.append("too brief to show technical scope")

        # Clean core task
        core = bullet.strip().rstrip(".")
        for opener in WEAK_OPENERS:
            if core.lower().startswith(opener):
                core = core[len(opener):].strip(" :-")
                break
        if core and not has_action:
            verb = STRONG_REWRITE_VERBS[idx % len(STRONG_REWRITE_VERBS)]
            core_phrase = core[0].lower() + core[1:] if len(core) > 1 else core
            rewritten = f"{verb} {core_phrase}"
        else:
            rewritten = core

        if not has_number:
            rewritten += ", reducing processing latency by [X%] / serving [N+ users/requests]"
        if missing_skills and idx == 0:
            rewritten += f" using {missing_skills[0]}"
        rewritten += "."

        rewrites.append(
            {
                "context": ctx,
                "original": bullet,
                "why_weak": ", ".join(reasons),
                "suggested_rewrite": rewritten,
            }
        )
        if len(rewrites) >= 6:
            break

    return rewrites


def _section_suggestions(
    parsed: ParsedResume,
    jd: JobRequirements,
    scoring: ScoringResult,
) -> Dict[str, List[str]]:
    """Generate feature-derived suggestions for each canonical resume section."""
    skills_fd = scoring.feature_details.get("skills", {})
    missing_must = skills_fd.get("missing_must_have", [])
    missing_pref = skills_fd.get("missing_preferred", [])
    relations = scoring.feature_details.get("relations", {})
    unverified = relations.get("skill_history_consistency", {}).get("unverified_claimed_skills", [])

    suggestions: Dict[str, List[str]] = {
        "summary": [],
        "experience": [],
        "skills": [],
        "projects": [],
        "education": [],
    }

    # Summary
    if not parsed.sections.get("summary"):
        suggestions["summary"].append(
            f"Add a 2-3 line Summary tailored to '{jd.title or 'the target role'}' highlighting "
            f"{parsed.total_experience_years:.1f} years of experience and top matched skills."
        )
    elif scoring.sub_features.get("semantic_similarity", 0) < 0.45:
        suggestions["summary"].append(
            "Align your Summary phrasing with key JD responsibilities: "
            + ("; ".join(jd.key_responsibilities[:2]) if jd.key_responsibilities else jd.title)
        )

    # Skills
    if missing_must:
        suggestions["skills"].append(
            f"Must-have JD skills not found: {', '.join(missing_must)}. Add them if you have hands-on experience."
        )
    if missing_pref:
        suggestions["skills"].append(
            f"Preferred JD skills missing: {', '.join(missing_pref[:5])}."
        )
    if unverified:
        suggestions["skills"].append(
            f"Skills listed only in Skills ({', '.join(unverified[:5])}) without Experience/Project bullets receive lower weight (0.45x vs 1.0x)."
        )

    # Experience
    if not parsed.experience:
        suggestions["experience"].append("No structured Experience section with date ranges detected. Add roles with 'Month Year - Month Year' dates.")
    else:
        if len(parsed.quantified_achievements) < 3:
            suggestions["experience"].append(
                f"Only {len(parsed.quantified_achievements)} quantified achievement(s) detected; add %, $, latency, or scale metrics to your top role bullets."
            )
        if unverified:
            suggestions["experience"].append(
                f"Demonstrate {', '.join(unverified[:3])} inside Experience bullets rather than only listing them in Skills."
            )

    # Projects
    if not parsed.projects:
        suggestions["projects"].append(
            "Add 1-2 technical projects with architecture bullets and measurable outcomes to boost evidence-weighted skill depth."
        )
    elif missing_must:
        suggestions["projects"].append(
            f"If you have built side projects using {', '.join(missing_must[:2])}, document them under Projects."
        )

    # Education
    if not parsed.education:
        suggestions["education"].append("Add an Education section with degree, field of study, institution, and graduation year.")
    elif jd.required_degree_level and scoring.sub_features.get("education_match", 1.0) < 0.8:
        suggestions["education"].append(
            f"Clearly state your full degree title and field (JD references {jd.required_degree_level})."
        )

    return {k: v for k, v in suggestions.items() if v}


def _simulate_score_gains(
    parsed: ParsedResume,
    jd: JobRequirements,
    baseline: ScoringResult,
) -> List[Dict[str, Any]]:
    """
    Use the REAL scoring engine (no guesses) on counterfactual ParsedResume edits
    to report exact estimated percentage gain for each improvement action.
    """
    base_score = baseline.final_score
    skills_fd = baseline.feature_details.get("skills", {})
    missing_must = skills_fd.get("missing_must_have", [])
    missing_pref = skills_fd.get("missing_preferred", [])
    unverified = baseline.feature_details.get("relations", {}).get("skill_history_consistency", {}).get("unverified_claimed_skills", [])

    simulations: List[Dict[str, Any]] = []

    def _run_sim(label: str, action: str, mutator) -> None:
        sim_parsed: ParsedResume = copy.deepcopy(parsed)
        mutator(sim_parsed)
        # Recompute content hash marker so cache never collides with baseline
        sim_parsed.extraction.content_hash = f"sim_{len(simulations)}_{parsed.extraction.content_hash}"
        sim_res = score_resume(sim_parsed, jd, use_transformer=False, use_cache=False)
        # Compare against baseline scored under same semantic mode so delta is strictly apples-to-apples
        base_cmp = score_resume(parsed, jd, use_transformer=False, use_cache=False)
        delta = round(sim_res.final_score - base_cmp.final_score, 2)
        if delta > 0.01:
            simulations.append(
                {
                    "action": action,
                    "category": label,
                    "estimated_gain_pct": delta,
                    "projected_score_pct": round(min(100.0, base_score + delta), 2),
                }
            )

    # 1. Adding missing must-have skills with experience evidence
    if missing_must:
        top_missing = missing_must[:3]
        def _add_must(p: ParsedResume):
            for sk in top_missing:
                if sk not in p.skills_normalized:
                    p.skills_normalized.append(sk)
                p.skill_occurrences.append(
                    SkillOccurrence(
                        canonical_name=sk,
                        matched_alias=sk,
                        section="experience",
                        context_snippet=f"Built production services with {sk}",
                        in_action_bullet=True,
                        is_recent=True,
                        years_associated=1.5,
                    )
                )
            p.sections["skills"] = (p.sections.get("skills", "") + ", " + ", ".join(top_missing)).strip(", ")
            p.sections["experience"] = (p.sections.get("experience", "") + "\n- Built production systems with " + ", ".join(top_missing)).strip()

        _run_sim(
            "Must-Have Skills",
            f"Evidence hands-on work with missing must-have skill(s): {', '.join(top_missing)} (also clears hard filter)",
            _add_must,
        )

    # 2. Moving skills-only claims into Experience bullets
    if unverified:
        promoted = unverified[:4]
        def _promote_skills(p: ParsedResume):
            for sk in promoted:
                p.skill_occurrences.append(
                    SkillOccurrence(
                        canonical_name=sk,
                        matched_alias=sk,
                        section="experience",
                        context_snippet=f"Delivered production features using {sk}",
                        in_action_bullet=True,
                        is_recent=True,
                        years_associated=1.0,
                    )
                )
            p.sections["experience"] = (p.sections.get("experience", "") + "\n- Delivered production features using " + ", ".join(promoted)).strip()

        _run_sim(
            "Skill Evidence Depth",
            f"Back up Skills-only items ({', '.join(promoted)}) with concrete Experience/Project bullets",
            _promote_skills,
        )

    # 3. Adding quantified achievements
    if len(parsed.quantified_achievements) < 4:
        def _add_metrics(p: ParsedResume):
            samples = [
                QuantifiedAchievement(text="Reduced API p95 latency by 35%", section="experience", metric_type="percentage", value_str="35%"),
                QuantifiedAchievement(text="Scaled service to 100k+ daily requests", section="experience", metric_type="scale", value_str="100k+"),
                QuantifiedAchievement(text="Saved $40k/year in cloud compute costs", section="experience", metric_type="currency", value_str="$40k"),
            ]
            p.quantified_achievements.extend(samples[: max(1, 4 - len(p.quantified_achievements))])

        _run_sim(
            "Quantified Impact",
            "Add 3+ quantified metrics (%, $, scale, latency) to Experience bullets",
            _add_metrics,
        )

    # 4. Improving writing quality & action verbs
    if baseline.sub_features.get("writing_quality", 1.0) < 0.85:
        def _improve_writing(p: ParsedResume):
            improved = [f"Engineered {b.lstrip('- ')}" for b in (p.all_bullets or ["core backend services"])]
            p.all_bullets = improved
            if p.experience:
                p.experience[0].bullets = improved[:5]
            if p.word_count < 250:
                p.word_count = 350

        _run_sim(
            "Bullet Clarity & Action Verbs",
            "Rewrite passive/short bullets to start with strong action verbs and 10-25 word clarity",
            _improve_writing,
        )

    # 5. Adding missing preferred skills
    if missing_pref:
        pref_top = missing_pref[:3]
        def _add_pref(p: ParsedResume):
            for sk in pref_top:
                if sk not in p.skills_normalized:
                    p.skills_normalized.append(sk)
                p.skill_occurrences.append(
                    SkillOccurrence(
                        canonical_name=sk,
                        matched_alias=sk,
                        section="projects",
                        context_snippet=f"Implemented project module with {sk}",
                        in_action_bullet=True,
                        is_recent=True,
                    )
                )

        _run_sim(
            "Preferred Skills",
            f"Add project or role evidence for preferred skill(s): {', '.join(pref_top)}",
            _add_pref,
        )

    simulations.sort(key=lambda s: -s["estimated_gain_pct"])
    return simulations


def analyze_resume_for_prep(
    ingested: IngestedDocument,
    jd_text: str,
    target_role: str = "",
) -> Dict[str, Any]:
    """
    Phase 7 entry point: run full parsing + scoring + targeted improvement plan
    with real counterfactual score-gain simulations.
    """
    jd = analyze_job_description(jd_text, title=target_role)
    extra = jd.must_have_skills + jd.preferred_skills
    parsed = parse_resume_document(ingested, resume_id="PREP_PREVIEW", extra_skills=extra)
    scoring = score_resume(parsed, jd, use_cache=False)

    skills_fd = scoring.feature_details.get("skills", {})
    writing_fd = scoring.feature_details.get("writing", {})
    ats_fd = scoring.feature_details.get("ats", {})

    missing_must = skills_fd.get("missing_must_have", [])
    missing_pref = skills_fd.get("missing_preferred", [])

    weak_bullets = _detect_weak_bullets_and_rewrites(parsed, missing_must)
    sec_suggestions = _section_suggestions(parsed, jd, scoring)
    score_gains = _simulate_score_gains(parsed, jd, scoring)

    return {
        "final_score": scoring.final_score,
        "decision": scoring.decision,
        "passed_hard_filters": scoring.passed_hard_filters,
        "knockout_reasons": scoring.filter_evaluation.knockout_reasons,
        "breakdown": [b.model_dump() for b in scoring.breakdown],
        "sub_features": scoring.sub_features,
        "missing_keywords": {
            "must_have": missing_must,
            "preferred": missing_pref,
            "matched_must_have": skills_fd.get("matched_must_have", []),
            "matched_preferred": skills_fd.get("matched_preferred", []),
        },
        "section_suggestions": sec_suggestions,
        "weak_bullet_rewrites": weak_bullets,
        "grammar_and_ats_issues": {
            "writing_issues": writing_fd.get("issues", []),
            "ats_missing": ats_fd.get("missing_items", []),
            "extraction_warnings": parsed.extraction.warnings,
            "language_tool_used": writing_fd.get("language_tool_used", False),
        },
        "what_raises_your_score": score_gains,
        "parsed_summary": {
            "candidate_name": parsed.contact.name,
            "sections_found": parsed.section_order,
            "skills_count": len(parsed.skills_normalized),
            "experience_years": parsed.total_experience_years,
            "achievements_count": len(parsed.quantified_achievements),
        },
    }
