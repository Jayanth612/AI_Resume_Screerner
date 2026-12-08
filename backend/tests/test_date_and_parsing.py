"""Focused unit tests for Phase 2 date math and section-aware parsing."""

from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.ingestion.schemas import IngestedDocument
from app.parsing.date_parser import (
    YearMonth,
    extract_date_range,
    inclusive_months,
    merge_intervals_and_compute_tenure,
    parse_single_date,
)
from app.parsing.entity_extractor import parse_resume_document
from app.parsing.section_segmenter import segment_into_sections
from app.parsing.skill_taxonomy import find_skills_in_text, normalize_skill_name


class TestDateParser(unittest.TestCase):
    def test_present_and_month_year(self):
        ref = date(2026, 6, 15)
        ym_start, is_pres_s = parse_single_date("Jan 2023", ref_date=ref)
        ym_end, is_pres_e = parse_single_date("Present", ref_date=ref)
        self.assertEqual(ym_start, YearMonth(2023, 1))
        self.assertFalse(is_pres_s)
        self.assertEqual(ym_end, YearMonth(2026, 6))
        self.assertTrue(is_pres_e)
        self.assertEqual(inclusive_months(ym_start, ym_end), 42)

    def test_merge_overlapping_intervals_and_gaps(self):
        # 2020-01..2021-12 (24m) overlaps 2021-06..2022-06 -> merged 2020-01..2022-06 (30m)
        # Gap: 2022-07..2022-12 (6 months)
        # 2023-01..2023-12 (12m)
        intervals = [
            (YearMonth(2020, 1), YearMonth(2021, 12)),
            (YearMonth(2021, 6), YearMonth(2022, 6)),
            (YearMonth(2023, 1), YearMonth(2023, 12)),
        ]
        total_m, total_y, gaps = merge_intervals_and_compute_tenure(intervals, gap_threshold_months=4)
        self.assertEqual(total_m, 42)
        self.assertEqual(total_y, 3.5)
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0].gap_months, 6)

    def test_extract_date_range_formats(self):
        ref = date(2026, 12, 1)
        dr = extract_date_range("Senior Backend Engineer @ Acme | Mar 2022 - Present", ref_date=ref)
        self.assertIsNotNone(dr)
        s, e, is_curr, _ = dr
        self.assertEqual(s, YearMonth(2022, 3))
        self.assertEqual(e, YearMonth(2026, 12))
        self.assertTrue(is_curr)


class TestSectionParsingAndEntities(unittest.TestCase):
    SAMPLE_RESUME = """
    Jane Doe
    jane.doe@example.com | +1 555-234-5678 | github.com/janedoe | linkedin.com/in/janedoe

    SUMMARY
    Backend engineer focused on scalable APIs and ML pipelines.

    SKILLS: Python, JS, FastAPI, PostgreSQL, Docker

    WORK EXPERIENCE
    Senior Software Engineer | Acme Corp | Jan 2022 - Present
    - Architected FastAPI microservices serving 50k requests/min and reduced latency by 35%.
    - Deployed ML inference pipelines using PyTorch and Docker on AWS.

    Software Engineer | Beta Labs | Jun 2020 - Jun 2022
    - Built React and TypeScript dashboards backed by PostgreSQL.

    PROJECTS
    Resume Ranker: Built an NLP pipeline with Python and scikit-learn achieving 92% F1.

    EDUCATION
    B.Tech in Computer Science, NIT State University, 2020, CGPA: 8.9/10

    CERTIFICATIONS
    AWS Certified Solutions Architect - Amazon Web Services, 2023
    """

    def test_section_segmentation_and_inline_heading(self):
        sections, order, _ = segment_into_sections(self.SAMPLE_RESUME)
        self.assertIn("summary", sections)
        self.assertIn("skills", sections)
        self.assertIn("experience", sections)
        self.assertIn("projects", sections)
        self.assertIn("education", sections)
        self.assertIn("certifications", sections)
        self.assertIn("Python", sections["skills"])
        non_header_order = [s for s in order if s != "other"]
        self.assertEqual(non_header_order[0], "summary")

    def test_skill_normalization_and_entity_extraction(self):
        self.assertEqual(normalize_skill_name("JS"), "JavaScript")
        self.assertEqual(normalize_skill_name("ml"), "Machine Learning")
        # Ensure 'go' doesn't match 'good', 'r' doesn't match 'engineer'
        hits = [c for c, _ in find_skills_in_text("A good senior engineer using Python and JS")]
        self.assertIn("Python", hits)
        self.assertIn("JavaScript", hits)
        self.assertNotIn("Go", hits)
        self.assertNotIn("R", hits)

        doc = IngestedDocument(
            file_path="jane.pdf",
            filename="jane.pdf",
            file_type="pdf",
            content_hash="abc123",
            extraction_method="text",
            page_count=1,
            raw_text=self.SAMPLE_RESUME,
            cleaned_text=self.SAMPLE_RESUME,
        )
        parsed = parse_resume_document(doc, resume_id="RES_TEST1", ref_date=date(2026, 6, 1))
        self.assertEqual(parsed.contact.name, "Jane Doe")
        self.assertEqual(parsed.contact.emails, ["jane.doe@example.com"])
        self.assertEqual(len(parsed.experience), 2)
        # Merged 2020-06..2026-06 = 73 months = 6.08 years (overlap 2022-01..2022-06 not double counted)
        self.assertEqual(parsed.total_experience_months, 73)
        self.assertEqual(parsed.highest_degree_level, "bachelors")
        self.assertGreaterEqual(len(parsed.quantified_achievements), 2)
        fastapi_occ = [o for o in parsed.skill_occurrences if o.canonical_name == "FastAPI"]
        self.assertTrue(any(o.section == "experience" and o.in_action_bullet for o in fastapi_occ))


if __name__ == "__main__":
    unittest.main()
