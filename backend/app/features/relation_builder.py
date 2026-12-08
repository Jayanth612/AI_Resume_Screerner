"""Entity relation modeling (skill<->experience, skill<->project, progression, consistency)."""

from __future__ import annotations

from typing import Any, Dict, List

from app.parsing.schemas import ParsedResume
from app.parsing.skill_taxonomy import infer_skill_cooccurrence_profiles

SENIORITY_ORDER = {
    "intern": 1,
    "junior": 2,
    "mid": 3,
    "senior": 4,
    "lead": 5,
}


def infer_title_seniority(title: str) -> str:
    low = (title or "").lower()
    if any(k in low for k in ("intern", "trainee", "apprentice")):
        return "intern"
    if any(k in low for k in ("principal", "staff", "lead", "architect", "director", "head", "manager", "vp")):
        return "lead"
    if any(k in low for k in ("senior", "sr.", "sr ", "iii")):
        return "senior"
    if any(k in low for k in ("junior", "jr.", "jr ", "associate", "entry")):
        return "junior"
    return "mid"


def build_resume_relations(parsed: ParsedResume) -> Dict[str, Any]:
    """
    Model relationships between parsed entities rather than isolated keywords:
      - skill -> experience entries (where used + duration)
      - skill -> projects
      - role seniority progression over chronological entries
      - skill co-occurrence profiles
      - employment gaps
      - consistency between Skills-section claims and Work/Project evidence
    """
    skill_to_experience: Dict[str, List[Dict[str, Any]]] = {}
    skill_to_projects: Dict[str, List[str]] = {}

    for occ in parsed.skill_occurrences:
        if occ.section == "experience":
            lst = skill_to_experience.setdefault(occ.canonical_name, [])
            label = occ.entry_label or "Experience"
            if not any(item["entry"] == label for item in lst):
                lst.append(
                    {
                        "entry": label,
                        "years": occ.years_associated,
                        "is_recent": occ.is_recent,
                        "in_action_bullet": occ.in_action_bullet,
                    }
                )
        elif occ.section == "projects":
            lst = skill_to_projects.setdefault(occ.canonical_name, [])
            label = occ.entry_label or "Project"
            if label not in lst:
                lst.append(label)

    # Role progression: sort chronologically by start_date if present
    dated_exp = [e for e in parsed.experience if e.start_date]
    dated_exp.sort(key=lambda e: e.start_date or "")
    levels = [
        {
            "title": e.title or "Role",
            "company": e.company,
            "start_date": e.start_date,
            "end_date": e.end_date or ("Present" if e.is_current else ""),
            "seniority": infer_title_seniority(e.title),
            "rank": SENIORITY_ORDER[infer_title_seniority(e.title)],
        }
        for e in dated_exp
    ]
    progression_trend = "unknown"
    if len(levels) >= 2:
        delta = levels[-1]["rank"] - levels[0]["rank"]
        if delta > 0:
            progression_trend = "upward"
        elif delta == 0:
            progression_trend = "lateral"
        else:
            progression_trend = "varied"
    elif len(levels) == 1:
        progression_trend = "single_role"

    # Consistency: skills claimed in Skills section vs demonstrated in Experience/Projects
    claimed_in_skills = {
        o.canonical_name for o in parsed.skill_occurrences if o.section == "skills"
    }
    demonstrated = set(skill_to_experience.keys()) | set(skill_to_projects.keys())
    verified_claimed = sorted(claimed_in_skills & demonstrated)
    unverified_claimed = sorted(claimed_in_skills - demonstrated)
    consistency_ratio = (
        round(len(verified_claimed) / len(claimed_in_skills), 3)
        if claimed_in_skills
        else (1.0 if demonstrated else 0.5)
    )

    cooccurrence_profiles = infer_skill_cooccurrence_profiles(set(parsed.skills_normalized))

    return {
        "skill_to_experience": skill_to_experience,
        "skill_to_projects": skill_to_projects,
        "role_progression": {
            "trend": progression_trend,
            "steps": levels,
        },
        "cooccurrence_profiles": cooccurrence_profiles,
        "employment_gaps": [g.model_dump() for g in parsed.employment_gaps],
        "skill_history_consistency": {
            "ratio": consistency_ratio,
            "verified_claimed_skills": verified_claimed,
            "unverified_claimed_skills": unverified_claimed,
        },
    }
