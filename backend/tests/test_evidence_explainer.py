"""Tests for the local evidence explainer, hybrid Ollama polish (mocked) and LLM-mode mapping."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.features.jd_analyzer import analyze_job_description
from app.ingestion.schemas import IngestedDocument
from app.parsing.entity_extractor import parse_resume_document
from app.reasoning import ollama_client
from app.reasoning.evidence_explainer import (
    build_evidence_units,
    explain_with_evidence,
    extract_jd_requirements,
    semantic_unit_indices,
)
from app.reasoning.fallback_explainer import build_evidence_payload
from app.scoring.engine import score_resume

JD_TEXT = """
Senior Python Backend Engineer
Required Qualifications:
- 3+ years of experience with Python, FastAPI, PostgreSQL, Docker
- Bachelor's degree in Computer Science
Responsibilities:
- Design low-latency microservices that serve millions of requests
Preferred Qualifications:
- Kubernetes, Redis, AWS
"""

STRONG = """
Alice Builder
alice@example.com | +1 555-111-2222

SKILLS: Python, FastAPI, PostgreSQL, Docker, Kubernetes, Redis, AWS

EXPERIENCE
Senior Backend Engineer | CloudCore | Jan 2022 - Present
- Architected FastAPI services in Python backed by PostgreSQL and Redis, cutting latency by 40%.
- Containerized workloads with Docker and Kubernetes on AWS serving 2M requests/day.
Backend Engineer | DataWorks | Jan 2019 - Dec 2021
- Built Python ETL pipelines and REST APIs used by 30 internal teams.

EDUCATION
B.Tech in Computer Science, State University, 2018
"""

WEAK = """
Bob Listed
bob@example.com

SKILLS: Python, PostgreSQL, Docker

EXPERIENCE
Support Associate | HelpDesk Co | Jan 2025 - Present
- Answered customer tickets and maintained knowledge base articles.

EDUCATION
B.Com, City College, 2024
"""


def _parsed(text: str, rid: str, h: str):
    doc = IngestedDocument(
        file_path=f"{rid}.pdf", filename=f"{rid}.pdf", file_type="pdf", content_hash=h,
        extraction_method="text", page_count=1, raw_text=text, cleaned_text=text,
    )
    return parse_resume_document(doc, resume_id=rid, ref_date=date(2026, 6, 1))


def _explain(text: str, rid: str, h: str):
    jd = analyze_job_description(JD_TEXT)
    p = _parsed(text, rid, h)
    sr = score_resume(p, jd, use_transformer=False, use_cache=False)
    ev = build_evidence_payload(p, jd, sr)
    return jd, p, sr, explain_with_evidence(p, jd, sr, evidence_payload=ev)


class TestEvidenceExplainer(unittest.TestCase):
    def test_requirements_extracted_with_priorities(self):
        jd = analyze_job_description(JD_TEXT)
        reqs = extract_jd_requirements(jd)
        kinds = {r["kind"] for r in reqs}
        self.assertIn("skill", kinds)
        self.assertIn("experience", kinds)
        pr = {r["requirement"].lower(): r["priority"] for r in reqs if r["kind"] == "skill"}
        self.assertEqual(pr.get("python"), "must")
        for r in reqs:
            self.assertIn(r["priority"], ("must", "core", "nice"))
            self.assertTrue(r["id"].startswith("R"))

    def test_schema_and_grounded_evidence(self):
        _, p, _, ex = _explain(STRONG, "RES_A", "hash_a")
        d = ex.model_dump()
        for key in ("summary", "strengths", "gaps", "bullet_reasons", "differentiating_note", "source",
                    "explanation_source", "local_summary", "requirements_match", "match_summary", "facts", "risk_flags"):
            self.assertIn(key, d)
        self.assertEqual(d["source"], "local_evidence")
        self.assertEqual(d["explanation_source"], "local")
        full_text = STRONG.replace("\n", " ")
        for m in d["requirements_match"]:
            self.assertEqual(set(m) >= {"id", "requirement", "kind", "priority", "status", "score", "evidence", "note"}, True)
            self.assertIn(m["status"], ("met", "partial", "missing"))
            self.assertGreaterEqual(m["score"], 0.0)
            self.assertLessEqual(m["score"], 1.0)
            for e in m["evidence"]:
                if m["kind"] in ("skill", "statement") and e["section"] in ("experience", "projects"):
                    # quoted evidence must come from the resume, not be invented
                    self.assertIn(e["text"].split()[0], full_text)
        py = next(m for m in d["requirements_match"] if m["requirement"].lower() == "python")
        self.assertEqual(py["status"], "met")
        self.assertTrue(any("Python" in e["text"] for e in py["evidence"]))
        self.assertEqual(d["facts"]["candidate_name"], "Alice Builder")
        self.assertGreater(d["facts"]["total_experience_years"], 5)
        self.assertTrue(any("40%" in a["text"] for a in d["facts"]["achievements"]))
        self.assertIn("Alice", d["summary"])
        ms = d["match_summary"]
        self.assertEqual(ms["must_total"], ms["must_met"] + ms["must_partial"] + ms["must_missing"])

    def test_listed_only_skills_are_partial_and_gaps_specific(self):
        _, _, _, ex = _explain(WEAK, "RES_B", "hash_b")
        d = ex.model_dump()
        st = {m["requirement"].lower(): m["status"] for m in d["requirements_match"] if m["kind"] == "skill"}
        self.assertEqual(st.get("python"), "partial")  # only in the skills list
        self.assertEqual(st.get("fastapi"), "missing")
        self.assertTrue(d["gaps"])
        self.assertNotEqual(d["summary"], _explain(STRONG, "RES_A", "hash_a")[3].summary)

    def test_deterministic(self):
        a = _explain(STRONG, "RES_A", "hash_a")[3].model_dump()
        b = _explain(STRONG, "RES_A", "hash_a")[3].model_dump()
        self.assertEqual(json.dumps(a, sort_keys=True, default=str), json.dumps(b, sort_keys=True, default=str))

    def test_semantic_unit_budget(self):
        jd = analyze_job_description(JD_TEXT)
        units = build_evidence_units(_parsed(STRONG, "RES_A", "hash_a"))
        idx = semantic_unit_indices(units, budget=2, jd=jd)
        self.assertLessEqual(len(idx), 2)
        self.assertEqual(idx, sorted(idx))
        self.assertTrue(all(units[i]["section"] not in ("skills", "education") for i in idx))


class _Resp:
    def __init__(self, status: int, body: dict):
        self.status_code = status
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _Client:
    """Fake httpx.Client capturing the payload and returning a canned Ollama response."""

    calls: list = []
    response: _Resp = _Resp(200, {"response": "{}"})
    raise_exc: Exception | None = None

    def __init__(self, *a, **k):
        _Client.timeout = k.get("timeout")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def post(self, url, json=None):
        _Client.calls.append(json)
        if _Client.raise_exc:
            raise _Client.raise_exc
        return _Client.response


class TestHybridPolish(unittest.TestCase):
    def setUp(self):
        _, _, sr, ex = _explain(STRONG, "RES_A", "hash_a")
        self.expl = ex.model_dump()
        self.score = sr.final_score_pct if hasattr(sr, "final_score_pct") else 80.0
        _Client.calls = []
        _Client.raise_exc = None

    def _run(self, response_text: str):
        _Client.response = _Resp(200, {"response": response_text})
        with mock.patch.object(ollama_client.httpx, "Client", _Client):
            return ollama_client.polish_summary_with_ollama(self.expl, "Backend Engineer", 80.0, "SHORTLISTED")

    def test_payload_disables_thinking_and_uses_schema(self):
        good = json.dumps({"summary": "Alice Builder is a strong fit: she built FastAPI services in Python with PostgreSQL and Docker at CloudCore, so she is shortlisted."})
        out = self._run(good)
        self.assertIsNotNone(out)
        payload = _Client.calls[0]
        self.assertIs(payload["think"], False)
        self.assertFalse(payload["stream"])
        self.assertEqual(payload["format"]["required"], ["summary"])
        self.assertLessEqual(payload["options"]["num_predict"], 300)
        self.assertLessEqual(payload["options"]["temperature"], 0.3)
        self.assertIn("keep_alive", payload)
        # only compact structured evidence is sent, never the raw resume
        self.assertNotIn("alice@example.com", payload["prompt"])

    def test_think_tags_are_stripped(self):
        txt = "<think>let me reason about this</think>" + json.dumps({"summary": "Alice Builder matches the core stack (Python, FastAPI, PostgreSQL, Docker) with recent CloudCore experience and is shortlisted."})
        out = self._run(txt)
        self.assertIsNotNone(out)
        self.assertNotIn("<think>", out)

    def test_hallucinated_numbers_fall_back(self):
        bad = json.dumps({"summary": "Alice Builder has 27 years of experience and led a team of 950 engineers at CloudCore."})
        self.assertIsNone(self._run(bad))

    def test_invalid_json_and_errors_fall_back(self):
        self.assertIsNone(self._run("not json at all"))
        _Client.raise_exc = TimeoutError("timed out")
        with mock.patch.object(ollama_client.httpx, "Client", _Client):
            self.assertIsNone(ollama_client.polish_summary_with_ollama(self.expl, "Backend Engineer", 80.0, "SHORTLISTED"))

    def test_apply_polish_marks_source_and_keeps_local(self):
        hy = ollama_client.apply_polish(self.expl, "Polished text about Alice Builder and her FastAPI work at CloudCore.")
        self.assertEqual(hy["explanation_source"], "hybrid")
        self.assertEqual(hy["source"], "hybrid_ollama")
        self.assertEqual(hy["local_summary"], self.expl["summary"])
        lo = ollama_client.apply_polish(self.expl, None)
        self.assertEqual(lo["explanation_source"], "local")
        self.assertEqual(lo["summary"], self.expl["summary"])


class TestLlmModeMapping(unittest.TestCase):
    def test_mapping(self):
        from app.workers.batch_runner import resolve_llm_mode

        self.assertEqual(resolve_llm_mode("hybrid_all", False), "hybrid_all")
        self.assertEqual(resolve_llm_mode("none", True), "none")
        self.assertEqual(resolve_llm_mode(None, True), "hybrid_top_n")
        self.assertEqual(resolve_llm_mode("bogus", True), "hybrid_top_n")
        self.assertEqual(resolve_llm_mode(None, False), "none")
        self.assertEqual(resolve_llm_mode(None, None), "none")


class TestBatchPolishPass(unittest.TestCase):
    def test_polish_updates_store_and_never_touches_scores(self):
        from app.storage.sqlite_store import SQLiteStore
        from app.workers import batch_runner

        jd, p, sr, ex = _explain(STRONG, "RES_A", "hash_a")
        with tempfile.TemporaryDirectory() as d:
            st = SQLiteStore(str(Path(d) / "t.db"))
            st.upsert_job(job_id=jd.jd_hash, title="Backend", jd_text=jd.jd_text, requirements_dict=jd.model_dump(),
                          weights_dict={}, allow_missing_must_have=0)
            st.save_candidates_processing_many([("RES_A", jd.jd_hash, "hash_a", "a.pdf", "a.pdf")])
            from app.reasoning.trace_builder import build_pipeline_trace
            st.save_processed_resumes_batch(jd.jd_hash, [{
                "resume_id": "RES_A", "parsed_dict": p.model_dump(), "scoring_dict": sr.model_dump(),
                "explanation_dict": ex.model_dump(), "trace_dict": build_pipeline_trace(p, jd, sr).model_dump(),
                "chunks": [], "file_path": "a.pdf",
            }])
            before = st.get_explanation_rows(jd.jd_hash, ["RES_A"])["RES_A"]
            self.assertEqual(st.find_existing_processed_many(jd.jd_hash, ["hash_a", "nope"], __import__("app.config", fromlist=["settings"]).settings.config_version), {"hash_a": "RES_A"})
            polished = "Alice Builder built FastAPI services in Python at CloudCore and is shortlisted."
            with mock.patch.object(batch_runner, "is_llm_available", return_value=True), \
                 mock.patch.object(batch_runner, "resolve_provider", return_value="llamacpp"), \
                 mock.patch.object(batch_runner, "polish_summary", return_value=polished):
                stats = batch_runner.polish_explanations(st, jd.jd_hash, "Backend", ["RES_A"])
            self.assertEqual(stats["polished"], 1)
            after = st.get_explanation_rows(jd.jd_hash, ["RES_A"])["RES_A"]
            self.assertEqual(after["final_score"], before["final_score"])
            self.assertEqual(after["decision"], before["decision"])
            self.assertEqual(after["explanation"]["summary"], polished)
            self.assertEqual(after["explanation"]["explanation_source"], "hybrid")
            self.assertEqual(after["explanation"]["polish_provider"], "llamacpp")
            self.assertEqual(after["explanation"]["local_summary"], before["explanation"]["summary"])
            with mock.patch.object(batch_runner, "is_llm_available", return_value=False):
                stats = batch_runner.polish_explanations(st, jd.jd_hash, "Backend", ["RES_A"])
            self.assertEqual(stats["polished"], 0)


if __name__ == "__main__":
    unittest.main()
