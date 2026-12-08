"""Streaming-safe score histogram / quantile summary for O(1) percentile rank at 100k+ scale."""

from __future__ import annotations

from typing import Dict, List


class ScoreDistribution:
    """
    Fixed-resolution histogram over percentage scores [0.00, 100.00]
    with 0.1% bin width (1001 bins: index = int(round(score * 10))).
    Supports incremental updates and O(1001) percentile computation without
    loading resumes into memory.
    """

    NUM_BINS = 1001

    def __init__(self, bins: List[int] | None = None):
        if bins and len(bins) == self.NUM_BINS:
            self.bins = list(bins)
        else:
            self.bins = [0] * self.NUM_BINS

    def add(self, score_pct: float) -> None:
        idx = max(0, min(self.NUM_BINS - 1, int(round(score_pct * 10))))
        self.bins[idx] += 1

    @property
    def total(self) -> int:
        return sum(self.bins)

    def percentile(self, score_pct: float) -> float:
        """
        Percentage of stored scores strictly below `score_pct` + half of equal bin.
        Returns 0.0-100.00.
        """
        total = self.total
        if total == 0:
            return 100.0
        idx = max(0, min(self.NUM_BINS - 1, int(round(score_pct * 10))))
        below = sum(self.bins[:idx])
        equal = self.bins[idx]
        pct = ((below + 0.5 * max(0, equal - 1)) / total) * 100.0
        return round(min(100.0, max(0.0, pct)), 2)

    def summary_buckets(self) -> List[Dict[str, int | str]]:
        """Return coarse decile/band counts for dashboard charts."""
        bands = [
            ("90-100", 900, 1000),
            ("80-89.9", 800, 899),
            ("70-79.9", 700, 799),
            ("60-69.9", 600, 699),
            ("50-59.9", 500, 599),
            ("40-49.9", 400, 499),
            ("0-39.9", 0, 399),
        ]
        return [
            {"range": label, "count": sum(self.bins[lo : hi + 1])}
            for label, lo, hi in bands
        ]
