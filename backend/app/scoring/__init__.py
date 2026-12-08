"""Phase 3 deterministic scoring, filters, distribution, and tie-breaking package."""

from app.scoring.distribution import ScoreDistribution
from app.scoring.engine import ScoringResult, resolve_weights, score_resume
from app.scoring.filters import FilterEvaluation, evaluate_hard_filters
from app.scoring.tiebreaker import TieBreakInfo, TopNSelection, rank_candidates, select_top_n

__all__ = [
    "ScoreDistribution",
    "ScoringResult",
    "resolve_weights",
    "score_resume",
    "FilterEvaluation",
    "evaluate_hard_filters",
    "TieBreakInfo",
    "TopNSelection",
    "rank_candidates",
    "select_top_n",
]
