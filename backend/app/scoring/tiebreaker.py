"""Deterministic tie-breaking cascade and top-N selection."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
from pydantic import BaseModel, Field

from app.config import settings


class TieBreakInfo(BaseModel):
    rank: int
    tie_broken: bool = False
    tie_break_criterion: Optional[str] = None
    tie_break_reason: str = ""
    near_tie: bool = False
    near_tie_with: List[str] = Field(default_factory=list)


class TopNSelection(BaseModel):
    n: int
    selected: List[Dict[str, Any]] = Field(default_factory=list)
    winning_margin: float = 0.0
    winning_reason: str = ""


CASCADE_CRITERIA = (
    ("required_skill_coverage", "must-have skill coverage"),
    ("evidence_skill_score", "evidence-weighted skill depth"),
    ("recent_relevant_experience", "recent relevant experience"),
    ("semantic_similarity", "semantic alignment with JD"),
    ("achievements_impact", "quantified achievements impact"),
)


def _cascade_key(item: Dict[str, Any]) -> Tuple:
    """
    Sort key giving strict deterministic total order:
      1. passed_hard_filters (True before False)
      2. final_score (rounded 2 decimals, descending)
      3. (a) required_skill_coverage (desc)
      4. (b) evidence_skill_score (desc)
      5. (c) recent_relevant_experience (desc)
      6. (d) semantic_similarity (desc)
      7. (e) achievements_impact (desc)
      8. (f) stable resume_id (ascending -> use inverse or secondary sort)
    """
    sf = item.get("sub_features", {})
    exp_recent = float(item.get("recent_relevant_years", sf.get("relevant_experience", 0.0)))
    return (
        1 if item.get("passed_hard_filters", True) else 0,
        round(float(item.get("final_score", 0.0)), 2),
        round(float(sf.get("required_skill_coverage", 0.0)), 6),
        round(float(sf.get("evidence_skill_score", 0.0)), 6),
        round(exp_recent, 6),
        round(float(sf.get("semantic_similarity", 0.0)), 6),
        round(float(sf.get("achievements_impact", 0.0)), 6),
    )


def _explain_pair_resolution(winner: Dict[str, Any], other: Dict[str, Any]) -> Tuple[str, str]:
    """Identify the exact cascade step that separated `winner` from `other`."""
    w_score = round(float(winner.get("final_score", 0.0)), 2)
    o_score = round(float(other.get("final_score", 0.0)), 2)
    if w_score != o_score:
        return "final_score", f"Higher overall score ({w_score:.2f}% vs {o_score:.2f}%)"

    w_sf = winner.get("sub_features", {})
    o_sf = other.get("sub_features", {})

    checks = [
        ("required_skill_coverage", "must-have skill coverage",
         float(w_sf.get("required_skill_coverage", 0.0)), float(o_sf.get("required_skill_coverage", 0.0))),
        ("evidence_skill_score", "evidence-weighted skill score",
         float(w_sf.get("evidence_skill_score", 0.0)), float(o_sf.get("evidence_skill_score", 0.0))),
        ("recent_relevant_experience", "recent relevant experience",
         float(winner.get("recent_relevant_years", w_sf.get("relevant_experience", 0.0))),
         float(other.get("recent_relevant_years", o_sf.get("relevant_experience", 0.0)))),
        ("semantic_similarity", "semantic similarity",
         float(w_sf.get("semantic_similarity", 0.0)), float(o_sf.get("semantic_similarity", 0.0))),
        ("achievements_impact", "achievements impact",
         float(w_sf.get("achievements_impact", 0.0)), float(o_sf.get("achievements_impact", 0.0))),
    ]

    for key, label, w_val, o_val in checks:
        if round(w_val, 6) != round(o_val, 6):
            return key, f"Tie broken on {label} ({w_val:.3f} vs {o_val:.3f})"

    return "resume_id", f"Exact tie broken deterministically by resume_id ({winner.get('resume_id')} < {other.get('resume_id')})"


def rank_candidates(
    candidates: List[Dict[str, Any]],
    near_tie_delta: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """
    Strictly rank candidates using score + deterministic cascade.
    Annotates each item with `rank` and `tie_break` metadata.
    """
    if not candidates:
        return []

    delta = near_tie_delta if near_tie_delta is not None else settings.near_tie_delta

    # Sort descending by cascade metrics, ascending by resume_id as final stable tiebreaker
    ordered = sorted(
        candidates,
        key=lambda x: str(x.get("resume_id", "")),
    )
    ordered = sorted(
        ordered,
        key=_cascade_key,
        reverse=True,
    )

    annotated: List[Dict[str, Any]] = []
    for idx, item in enumerate(ordered):
        rank = idx + 1
        score_here = round(float(item.get("final_score", 0.0)), 2)
        passed_here = bool(item.get("passed_hard_filters", True))

        tie_broken = False
        criterion: Optional[str] = None
        reason = ""
        near_tie_ids: List[str] = []

        # Compare with adjacent neighbors (previous and next)
        for neighbor_idx in (idx - 1, idx + 1):
            if 0 <= neighbor_idx < len(ordered):
                nb = ordered[neighbor_idx]
                if bool(nb.get("passed_hard_filters", True)) != passed_here:
                    continue
                nb_score = round(float(nb.get("final_score", 0.0)), 2)
                if abs(score_here - nb_score) <= delta:
                    near_tie_ids.append(str(nb.get("resume_id", "")))
                if score_here == nb_score and not tie_broken:
                    tie_broken = True
                    if neighbor_idx > idx:
                        criterion, reason = _explain_pair_resolution(item, nb)
                    else:
                        criterion, reason = _explain_pair_resolution(nb, item)
                        reason = f"Ranked behind {nb.get('resume_id')} ({reason})"

        if not reason and near_tie_ids:
            # Close call but distinct 2-decimal score
            other = next(
                (ordered[j] for j in (idx - 1, idx + 1)
                 if 0 <= j < len(ordered) and str(ordered[j].get("resume_id", "")) in near_tie_ids),
                None,
            )
            if other:
                reason = (
                    f"Near tie (within {delta:.2f} pts of {other.get('resume_id')}); "
                    f"lead by {abs(score_here - float(other.get('final_score', 0.0))):.2f}%"
                )

        tb = TieBreakInfo(
            rank=rank,
            tie_broken=tie_broken,
            tie_break_criterion=criterion,
            tie_break_reason=reason,
            near_tie=len(near_tie_ids) > 0,
            near_tie_with=near_tie_ids,
        )
        copy_item = dict(item)
        copy_item["rank"] = rank
        copy_item["tie_break"] = tb.model_dump()
        annotated.append(copy_item)

    return annotated


def select_top_n(
    candidates: List[Dict[str, Any]],
    n: int = 1,
    eligible_only: bool = True,
) -> TopNSelection:
    """
    Pick top N candidates (including N=1) with winning margin and winning reason.
    """
    ranked = rank_candidates(candidates)
    pool = [c for c in ranked if c.get("passed_hard_filters", True)] if eligible_only else ranked
    if not pool and eligible_only:
        pool = ranked

    selected = pool[: max(1, n)]
    if not selected:
        return TopNSelection(n=n, selected=[], winning_margin=0.0, winning_reason="No candidates available.")

    if len(pool) == 1:
        top = selected[0]
        return TopNSelection(
            n=n,
            selected=selected,
            winning_margin=round(float(top.get("final_score", 0.0)), 2),
            winning_reason="Only eligible candidate evaluated.",
        )

    cutoff_winner = selected[-1]
    runner_up = pool[len(selected)] if len(pool) > len(selected) else pool[-1]
    if cutoff_winner["resume_id"] == runner_up["resume_id"] and len(pool) >= 2:
        cutoff_winner = pool[0]
        runner_up = pool[1]

    margin = round(
        float(cutoff_winner.get("final_score", 0.0)) - float(runner_up.get("final_score", 0.0)),
        2,
    )
    crit, reason = _explain_pair_resolution(cutoff_winner, runner_up)
    if margin > 0:
        # Highlight top contributing feature advantage too
        w_sf = cutoff_winner.get("sub_features", {})
        r_sf = runner_up.get("sub_features", {})
        best_diff_key = max(
            w_sf.keys(),
            key=lambda k: float(w_sf.get(k, 0.0)) - float(r_sf.get(k, 0.0)),
            default="score",
        )
        reason = (
            f"Leads next candidate ({runner_up.get('candidate_name') or runner_up.get('resume_id')}) "
            f"by +{margin:.2f}% (strongest advantage in {best_diff_key.replace('_', ' ')})."
        )

    return TopNSelection(
        n=n,
        selected=selected,
        winning_margin=margin,
        winning_reason=reason,
    )
