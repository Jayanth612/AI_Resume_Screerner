# Changelog — v1.0 → v2.0

## Summary of Old vs. New Behaviour

| Area | Old Behaviour (v1.0) | New Behaviour (v2.0) |
|---|---|---|
| **Config & Logging** | Hardcoded thresholds/weights scattered across files; `print()` logging. | Centralized [config.py](file:///c:/CODING/final/ResumeScreener/backend/app/config.py) + structured `logging`. |
| **Ingestion & OCR** | Saved `.docx` as `.pdf`; flat `get_text()`; no image formats; all-or-nothing 200 DPI OCR; no preprocessing or telemetry. | Preserves extensions; supports PDF, DOCX, JPG/PNG/WEBP/TIFF; two-column reading order + `pdftotext -layout` fallback; per-page 300 DPI OCR with OpenCV preprocessing, per-word confidence, post-processing, and `extraction_method`/`page_count`/`mean_ocr_confidence`/`warnings`. |
| **Parsing & Entities** | No section segmentation; regex bugs in `consistency_engine.py` & `ner_engine.py`; naive substring skill match; `max(year)-min(year)` experience. | Typed `ParsedResume` schema; layout+synonym section segmenter; normalized skill taxonomy (`JS` → `JavaScript`); interval-merged experience date math handling `Present` and employment gaps; quantified achievements. |
| **Scoring & Tie-Breaking** | Coarse bucket scores; raw text heuristics; frequent ties; quality gate rejected bulleted resumes early. | Deterministic `0–100.00%` weighted fusion cached by `(content_hash, jd_hash, config_version)`; evidence- & recency-weighted skills; section-wise semantic similarity; relation modeling; separate hard knockouts; O(1) quantile histogram percentile; 6-step deterministic tie-break cascade + near-tie flag + Top-N selection. |
| **Reasoning & Trace** | 7 generic template sentences; no stage trace. | 7-stage `PipelineTrace` + Ollama (`temperature=0`, JSON schema) over structured evidence with deterministic evidence-quoting fallback. |
| **Storage & Scale** | MySQL with 3 tables; 5,000-char truncation; loaded all resumes into memory. | SQLite WAL + FTS5 (`jobs`, `candidates`, `parsed_resumes`, `features`, `scores`, `traces`, `tiebreaks`, `resume_chunks`), resumable chunked batch runner with multiprocessing + duplicate-hash skipping, paginated APIs, and streaming JSON export. |
| **Chatbot & Resume Prep** | Not present (only static JS tips). | Intent-routed SQL + FTS5/embedding RAG chatbot with citations & session history; Resume Prep mode with real counterfactual score-gain simulations. |
| **UI** | 2,643-line monolithic `App.jsx` with 3 columns. | 6-tab modular UI (`Dashboard`, `Screening`, `Ranked Candidates`, `Candidate Detail`, `Chatbot`, `Resume Prep`), smooth red→amber→green percentage gradient + legend, pipeline trace timeline, and side-by-side original vs parsed view. |

## Manual Configuration Required
1. Install **Tesseract OCR** and **Poppler** if not already on `PATH` (or set `TESSERACT_CMD` and `POPPLER_PATH` in `backend/.env`).
2. Install **Ollama** and run `ollama pull llama3.2:3b` (optional; deterministic fallback works offline).
3. Install updated Python dependencies (`pip install -r backend/requirements.txt`) and `python -m spacy download en_core_web_sm`.
