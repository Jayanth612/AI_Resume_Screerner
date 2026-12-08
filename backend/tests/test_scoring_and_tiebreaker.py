"""Focused unit tests for Phase 3 scoring engine, filters, distribution, and tie-breaking."""

from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.features.jd_analyzer import analyze_job_description
from app.ingestion.schemas import IngestedDocument
from app.parsing.entity_extractor import parse_resume_document
from app.scoring.distribution import ScoreDistribution
from app.scoring.engine import score_resume
from app.scoring.tiebreaker import rank_candidates, select_top_n


def _make_parsed(text: str, resume_id: str, content_hash: str):
    doc = IngestedDocument(
        file_path=f"{resume_id}.pdf",
        filename=f"{resume_id}.pdf",
        file_type="pdf",
        content_hash=content_hash,
        extraction_method="text",
        page_count=1,
        raw_text=text,
        cleaned_text=text,
    )
    return parse_resume_document(doc, resume_id=resume_id, ref_date=date(2026, 6, 1))


class TestScoringAndTieBreaker(unittest.TestCase):
    JD_TEXT = """
    Senior Python Backend Engineer
    Required Qualifications:
    - 3+ years of experience with Python, FastAPI, PostgreSQL, Docker
    - Bachelor's degree in Computer Science
    Preferred Qualifications:
    - Kubernetes, Redis, AWS
    """

    def test_evidence_weighted_scoring_and_determinism(self):
        jd = analyze_job_description(self.JD_TEXT)

        # Candidate A demonstrates Python, FastAPI, PostgreSQL, Docker inside recent Experience bullets
        cand_a_text = """
        Alice Builder
        alice@example.com | +1 555-111-2222

        SKILLS: Python, FastAPI, PostgreSQL, Docker, Kubernetes, Redis, AWS

        EXPERIENCE
        Senior Backend Engineer | CloudCore | Jan 2022 - Present
        - Architected FastAPI services in Python backed by PostgreSQL and Redis, cutting latency by 40%.
        - Containerized workloads with Docker and Kubernetes on AWS serving 2M requests/day.

        EDUCATION
        B.Tech in Computer Science, 2020
        """

        # Candidate B only lists the skills in Skills section without Experience evidence
        cand_b_text = """
        Bob Lister
        bob@example.com | +1 555-333-4444

        SKILLS: Python, FastAPI, PostgreSQL, Docker, Kubernetes, Redis, AWS

        EXPERIENCE
        Software Engineer | Legacy Co | Jan 2022 - Present
        - Maintained internal desktop reporting tools and spreadsheets.

        EDUCATION
        B.Tech in Computer Science, 2020
        """

        pa = _make_parsed(cand_a_text, "RES_A", "hash_a")
        pb = _make_parsed(cand_b_text, "RES_B", "hash_b")

        sa1 = score_resume(pa, jd, use_transformer=False)
        sa2 = score_resume(pa, jd, use_transformer=False)
        sb = score_resume(pb, jd, use_transformer=False)

        self.assertEqual(sa1.final_score, sa2.final_score)
        self.assertGreater(sa1.final_score, sb.final_score)
        self.assertGreater(
            sa1.sub_features["evidence_skill_score"],
            sb.sub_features["evidence_skill_score"],
        )
        self.assertTrue(sa1.passed_hard_filters)

    def test_hard_knockout_separate_from_soft_score(self):
        jd = analyze_job_description(self.JD_TEXT)
        missing_skill_text = """
        Carol Frontend
        carol@example.com | +1 555-444-5555

        SKILLS: Python, React, TypeScript
        EXPERIENCE
        Frontend Engineer | WebCo | Jan 2021 - Present
        - Built React apps and Python scripts improving conversion by 15%.
        EDUCATION
        B.Sc in Computer Science, 2020
        """
        pc = _make_parsed(missing_skill_text, "RES_C", "hash_c")
        sc = score_resume(pc, jd, use_transformer=False)
        self.assertFalse(sc.passed_hard_filters)
        self.assertEqual(sc.decision, "FILTERED_OUT")
        self.assertGreater(sc.final_score, 0.0)
        self.assertTrue(any("must-have" in r.lower() for r in sc.filter_evaluation.knockout_reasons))

    def test_tie_breaking_cascade_and_top_n(self):
        cands = [
            {
                "resume_id": "RES_1",
                "candidate_name": "Candidate One",
                "final_score": 78.50,
                "passed_hard_filters": True,
                "recent_relevant_years": 2.0,
                "sub_features": {
                    "required_skill_coverage": 0.80,
                    "evidence_skill_score": 0.65,
                    "relevant_experience": 0.70,
                    "semantic_similarity": 0.60,
                    "achievements_impact": 0.50,
                },
            },
            {
                "resume_id": "RES_2",
                "candidate_name": "Candidate Two",
                "final_score": 78.50,
                "passed_hard_filters": True,
                "recent_relevant_years": 2.0,
                "sub_features": {
                    "required_skill_coverage": 0.80,
                    "evidence_skill_score": 0.85,  # Wins step (b)
                    "relevant_experience": 0.70,
                    "semantic_similarity": 0.60,
                    "achievements_impact": 0.50,
                },
            },
            {
                "resume_id": "RES_3",
                "candidate_name": "Candidate Three",
                "final_score": 78.20,  # Within near_tie_delta (0.50)
                "passed_hard_filters": True,
                "recent_relevant_years": 1.5,
                "sub_features": {
                    "required_skill_coverage": 0.75,
                    "evidence_skill_score": 0.60,
                    "relevant_experience": 0.65,
                    "semantic_similarity": 0.55,
                    "achievements_impact": 0.40,
                },
            },
        ]

        ranked = rank_candidates(cands, near_tie_delta=0.50)
        self.assertEqual([r["resume_id"] for r in ranked], ["RES_2", "RES_1", "RES_3"])
        self.assertTrue(ranked[0]["tie_break"]["tie_broken"])
        self.assertEqual(ranked[0]["tie_break"]["tie_break_criterion"], "evidence_skill_score")
        self.assertTrue(ranked[0]["tie_break"]["near_tie"])

        top1 = select_top_n(cands, n=1)
        self.assertEqual(top1.selected[0]["resume_id"], "RES_2")
        self.assertEqual(top1.winning_margin, 0.0)
        self.assertIn("evidence-weighted", top1.winning_reason.lower())

    def test_distribution_percentile(self):
        dist = ScoreDistribution()
        for s in (30.0, 50.0, 70.0, 90.0):
            dist.add(s)
        self.assertEqual(dist.total, 4)
        self.assertGreater(dist.percentile(90.0), dist.percentile(50.0))


if __name__ == "__main__":
    unittest.main()
