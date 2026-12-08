"""Unit tests for Phase 5 SQLite WAL store, Phase 6 chatbot routing, and Phase 7 Resume Prep."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.chat.service import ask_resume_chatbot
from app.features.jd_analyzer import analyze_job_description
from app.ingestion.schemas import IngestedDocument
from app.parsing.entity_extractor import parse_resume_document
from app.prep.analyzer import analyze_resume_for_prep
from app.reasoning.fallback_explainer import build_evidence_payload, generate_deterministic_explanation
from app.reasoning.trace_builder import build_pipeline_trace
from app.scoring.engine import score_resume
from app.scoring.tiebreaker import rank_candidates
from app.storage.sqlite_store import SQLiteStore
from app.workers.batch_runner import build_resume_chunks


class TestStorageChatPrep(unittest.TestCase):
    JD_TEXT = """
    Backend Engineer
    Required:
    - 2+ years Python, FastAPI, SQL
    Preferred:
    - Docker, Redis
    """

    RESUME_1 = """
    Alice Strong
    alice@example.com | +1 555-123-4567

    SKILLS: Python, FastAPI, SQL, Docker, Redis

    EXPERIENCE
    Backend Engineer | FinTech Labs | Jan 2022 - Present
    - Built FastAPI microservices with Python and SQL handling 40k req/min, cutting p95 latency by 35%.
    - Deployed Redis caching in Docker containers.

    EDUCATION
    B.Tech in Computer Science, 2021
    """

    RESUME_2 = """
    Bob Junior
    bob@example.com | +1 555-987-6543

    SKILLS: Python, SQL

    EXPERIENCE
    Junior Developer | Retail Co | Jan 2025 - Present
    - Responsible for writing Python scripts for daily CSV reports.

    EDUCATION
    B.Sc in Physics, 2024
    """

    def test_sqlite_wal_store_chat_and_prep(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test.db"
            store = SQLiteStore(db_path=db_path)

            jd = analyze_job_description(self.JD_TEXT, title="Backend Engineer")
            store.upsert_job(
                job_id=jd.jd_hash,
                title=jd.title,
                jd_text=jd.jd_text,
                requirements_dict=jd.model_dump(),
                weights_dict={},
            )

            for rid, name_text, h in (
                ("RES_ALICE", self.RESUME_1, "h_alice"),
                ("RES_BOB", self.RESUME_2, "h_bob"),
            ):
                doc = IngestedDocument(
                    file_path=f"{rid}.pdf",
                    filename=f"{rid}.pdf",
                    file_type="pdf",
                    content_hash=h,
                    extraction_method="text",
                    page_count=1,
                    raw_text=name_text,
                    cleaned_text=name_text,
                )
                parsed = parse_resume_document(doc, resume_id=rid, extra_skills=jd.must_have_skills + jd.preferred_skills)
                scoring = score_resume(parsed, jd, use_transformer=False)
                pct = store.update_histogram_and_percentile(jd.jd_hash, scoring.final_score)
                ev = build_evidence_payload(parsed, jd, scoring, percentile=pct)
                expl = generate_deterministic_explanation(ev)
                trace = build_pipeline_trace(parsed, jd, scoring, percentile=pct)
                chunks = build_resume_chunks(parsed)
                store.save_processed_resume(
                    resume_id=rid,
                    job_id=jd.jd_hash,
                    parsed_dict=parsed.model_dump(),
                    scoring_dict=scoring.model_dump(),
                    explanation_dict=expl.model_dump(),
                    trace_dict=trace.model_dump(),
                    chunks=chunks,
                    percentile=pct,
                    file_path=f"{rid}.pdf",
                )

            ranked = rank_candidates(store.get_all_scoring_rows_for_ranking(jd.jd_hash))
            store.save_tiebreaks_for_job(jd.jd_hash, ranked)

            # Paginated read & dashboard stats
            page1 = store.list_candidates_paginated(job_id=jd.jd_hash, page=1, page_size=10)
            self.assertEqual(page1["total"], 2)
            self.assertEqual(page1["items"][0]["resume_id"], "RES_ALICE")
            stats = store.get_dashboard_stats(job_id=jd.jd_hash)
            self.assertEqual(stats["funnel"]["parsed"], 2)

            # Chatbot SQL top-N, why rejected, and FTS5 RAG
            top_ans = ask_resume_chatbot("sess1", "top 1 candidate", job_id=jd.jd_hash, store=store)
            self.assertEqual(top_ans["intent"], "top_n")
            self.assertIn("RES_ALICE", top_ans["answer"])

            why_ans = ask_resume_chatbot("sess1", "why was RES_BOB rejected?", job_id=jd.jd_hash, store=store)
            self.assertEqual(why_ans["intent"], "why_rejected")
            self.assertIn("FastAPI", why_ans["answer"])

            rag_ans = ask_resume_chatbot("sess1", "who worked on Redis caching?", job_id=jd.jd_hash, store=store)
            self.assertEqual(rag_ans["intent"], "semantic_rag")
            self.assertIn("RES_ALICE", rag_ans["answer"])

            # Phase 7 Resume Prep counterfactual simulation on Bob's resume
            bob_doc = IngestedDocument(
                file_path="bob.pdf",
                filename="bob.pdf",
                file_type="pdf",
                content_hash="h_bob_prep",
                extraction_method="text",
                page_count=1,
                raw_text=self.RESUME_2,
                cleaned_text=self.RESUME_2,
            )
            prep = analyze_resume_for_prep(bob_doc, self.JD_TEXT, target_role="Backend Engineer")
            self.assertIn("FastAPI", prep["missing_keywords"]["must_have"])
            self.assertGreater(len(prep["weak_bullet_rewrites"]), 0)
            self.assertGreater(len(prep["what_raises_your_score"]), 0)


if __name__ == "__main__":
    unittest.main()
