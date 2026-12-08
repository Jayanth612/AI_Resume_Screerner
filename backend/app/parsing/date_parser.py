"""Date parsing, range extraction, and overlapping-interval merging for experience math."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import List, Optional, Tuple

from app.parsing.schemas import EmploymentGap

MONTH_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

PRESENT_TOKENS = {"present", "current", "currently", "now", "ongoing", "till date", "to date", "today"}

# Patterns for individual date tokens
_MONTH_NAMES = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
_SINGLE_DATE = (
    rf"(?:{_MONTH_NAMES}\.?\s*,?\s*(?:19|20)\d{{2}}"
    rf"|{_MONTH_NAMES}\.?\s*['’]\d{{2}}"
    rf"|(?:0?[1-9]|1[0-2])[/\-](?:19|20)\d{{2}}"
    rf"|(?:19|20)\d{{2}}[-/](?:0?[1-9]|1[0-2])"
    rf"|(?:19|20)\d{{2}})"
)
_PRESENT_RE = r"(?:Present|Current(?:ly)?|Now|Ongoing|Till\s+Date|To\s+Date|Today)"

DATE_RANGE_RE = re.compile(
    rf"(?P<start>{_SINGLE_DATE})\s*(?:-|–|—|to|until|through)\s*(?P<end>{_SINGLE_DATE}|{_PRESENT_RE})",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class YearMonth:
    year: int
    month: int

    def to_months(self) -> int:
        return self.year * 12 + (self.month - 1)

    def format(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"


def parse_single_date(token: str, default_month: int = 1, ref_date: Optional[date] = None) -> Tuple[Optional[YearMonth], bool]:
    """
    Parse a date string or 'Present' token into (YearMonth, is_present).
    """
    if not token:
        return None, False
    cleaned = token.strip().rstrip(".,").lower()
    if cleaned in PRESENT_TOKENS:
        today = ref_date or date.today()
        return YearMonth(today.year, today.month), True

    # Month + Year (e.g., Jan 2021, January, 2021, May '21)
    m = re.match(r"^([a-z]+)\.?\s*,?\s*['’]?(\d{2,4})$", cleaned)
    if m:
        mon_str, yr_str = m.group(1), m.group(2)
        mon = MONTH_MAP.get(mon_str)
        if mon:
            yr = int(yr_str)
            if yr < 100:
                yr += 2000 if yr <= 50 else 1900
            if 1950 <= yr <= 2100:
                return YearMonth(yr, mon), False

    # MM/YYYY or MM-YYYY
    m = re.match(r"^(0?[1-9]|1[0-2])[/\-]((?:19|20)\d{2})$", cleaned)
    if m:
        return YearMonth(int(m.group(2)), int(m.group(1))), False

    # YYYY-MM or YYYY/MM
    m = re.match(r"^((?:19|20)\d{2})[/\-](0?[1-9]|1[0-2])$", cleaned)
    if m:
        return YearMonth(int(m.group(1)), int(m.group(2))), False

    # Standalone 4-digit year
    m = re.match(r"^((?:19|20)\d{2})$", cleaned)
    if m:
        return YearMonth(int(m.group(1)), default_month), False

    return None, False


def extract_date_range(text: str, ref_date: Optional[date] = None) -> Optional[Tuple[YearMonth, YearMonth, bool, str]]:
    """
    Find the first date range in text.
    Returns (start_ym, end_ym, is_current, raw_match) or None.
    """
    match = DATE_RANGE_RE.search(text)
    if not match:
        return None

    start_raw = match.group("start")
    end_raw = match.group("end")
    start_ym, _ = parse_single_date(start_raw, default_month=1, ref_date=ref_date)
    end_ym, is_curr = parse_single_date(end_raw, default_month=12, ref_date=ref_date)

    if not start_ym or not end_ym:
        return None
    if end_ym.to_months() < start_ym.to_months():
        return None

    return start_ym, end_ym, is_curr, match.group(0).strip()


def inclusive_months(start_ym: YearMonth, end_ym: YearMonth) -> int:
    """Inclusive month span between two YearMonth values (at least 1)."""
    diff = end_ym.to_months() - start_ym.to_months() + 1
    return max(1, diff)


def merge_intervals_and_compute_tenure(
    intervals: List[Tuple[YearMonth, YearMonth]],
    gap_threshold_months: int = 4,
) -> Tuple[int, float, List[EmploymentGap]]:
    """
    Merge overlapping or adjacent YearMonth intervals and compute:
      - total merged months
      - total merged years (rounded to 2 decimals)
      - detected employment gaps >= gap_threshold_months
    """
    if not intervals:
        return 0, 0.0, []

    sorted_iv = sorted(intervals, key=lambda pair: (pair[0].to_months(), pair[1].to_months()))
    merged: List[Tuple[int, int, YearMonth, YearMonth]] = []

    for start_ym, end_ym in sorted_iv:
        s_idx = start_ym.to_months()
        e_idx = end_ym.to_months()
        if not merged:
            merged.append((s_idx, e_idx, start_ym, end_ym))
            continue

        prev_s, prev_e, prev_s_ym, prev_e_ym = merged[-1]
        if s_idx <= prev_e + 1:
            if e_idx > prev_e:
                merged[-1] = (prev_s, e_idx, prev_s_ym, end_ym)
        else:
            merged.append((s_idx, e_idx, start_ym, end_ym))

    total_months = sum((e - s + 1) for s, e, _, _ in merged)
    gaps: List[EmploymentGap] = []
    for idx in range(len(merged) - 1):
        _, prev_e, _, prev_e_ym = merged[idx]
        next_s, _, next_s_ym, _ = merged[idx + 1]
        gap_m = next_s - prev_e - 1
        if gap_m >= gap_threshold_months:
            gaps.append(
                EmploymentGap(
                    start_date=prev_e_ym.format(),
                    end_date=next_s_ym.format(),
                    gap_months=gap_m,
                )
            )

    return total_months, round(total_months / 12.0, 2), gaps
