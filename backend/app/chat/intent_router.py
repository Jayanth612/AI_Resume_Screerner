"""Intent classification and parameter extraction for SQL vs RAG chatbot routing."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional

from app.parsing.skill_taxonomy import find_skills_in_text

TOP_N_RE = re.compile(r"\b(?:top|best|pick|highest|winner)\s*(\d+)?\b", re.IGNORECASE)
YEARS_RE = re.compile(r"(?:more\s+than|at\s+least|over|>=|>|\+)\s*(\d+(?:\.\d+)?)\s*years?|(\d+(?:\.\d+)?)\+\s*years?", re.IGNORECASE)
RESUME_ID_RE = re.compile(r"\bRES_[A-Z0-9]+\b", re.IGNORECASE)


@dataclass
class ChatIntent:
    kind: str  # "top_n" | "compare" | "why_rejected" | "filter_query" | "semantic_rag"
    top_n: int = 5
    skills: List[str] = field(default_factory=list)
    min_years: Optional[float] = None
    resume_ids: List[str] = field(default_factory=list)
    candidate_names_hint: List[str] = field(default_factory=list)
    decision_filter: Optional[str] = None


def classify_chat_intent(question: str) -> ChatIntent:
    q = (question or "").strip()
    low = q.lower()
    skills = [c for c, _ in find_skills_in_text(q)]
    resume_ids = [m.upper() for m in RESUME_ID_RE.findall(q)]

    min_years: Optional[float] = None
    ym = YEARS_RE.search(q)
    if ym:
        val = ym.group(1) or ym.group(2)
        if val:
            min_years = float(val)

    # 1. Why rejected / filtered out
    if any(kw in low for kw in ("why was", "why is", "rejected", "filtered out", "knocked out", "knockout", "low score")):
        return ChatIntent(
            kind="why_rejected",
            skills=skills,
            resume_ids=resume_ids,
        )

    # 2. Compare two candidates
    if "compare" in low or " vs " in low or " versus " in low:
        return ChatIntent(
            kind="compare",
            skills=skills,
            resume_ids=resume_ids,
        )

    # 3. Top N / winner
    if any(kw in low for kw in ("top ", "best candidate", "pick 1", "pick one", "highest score", "winner", "shortlisted")):
        m = TOP_N_RE.search(q)
        n = int(m.group(1)) if (m and m.group(1)) else (1 if ("pick 1" in low or "pick one" in low or "winner" in low or "best candidate" in low) else 5)
        dec = "SHORTLISTED" if "shortlisted" in low else None
        return ChatIntent(
            kind="top_n",
            top_n=max(1, min(25, n)),
            skills=skills,
            min_years=min_years,
            decision_filter=dec,
        )

    # 4. Structured filter query (skills and/or experience years)
    if (skills or min_years is not None) and any(
        kw in low for kw in ("who has", "which candidate", "candidates with", "filter", "more than", "at least", "years")
    ):
        return ChatIntent(
            kind="filter_query",
            skills=skills,
            min_years=min_years,
        )

    # 5. Default: semantic retrieval over stored chunks (FTS5 + embeddings)
    return ChatIntent(
        kind="semantic_rag",
        skills=skills,
        min_years=min_years,
        resume_ids=resume_ids,
    )
