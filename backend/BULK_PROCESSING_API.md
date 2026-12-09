# Bulk processing, explanations and serving — API notes

Run: `python main.py` (from `backend/`) or `uvicorn app.main:app`. With `frontend/dist` built (`npm run build`),
the UI is served at `/` (SPA fallback); `/api/*`, `/docs`, `/openapi.json` always take priority.

## POST /api/analyze  (multipart, backward compatible)
Fields: `files[]`, `jd_text`, `job_title=""`, `weights_json`, `allow_missing_must_have=0`, `use_llm=true`,
NEW `llm_mode` (none | hybrid_top_n | hybrid_all | legacy_all), NEW `llm_top_n` (int).
Mode resolution: valid `llm_mode` wins; else `use_llm=true` -> `LLM_MODE_FOR_USE_LLM` (default `hybrid_top_n`),
`use_llm=false` -> `none`. Returns immediately:
`{message, batch_id, job_id, jd_hash, job_requirements, resumes:[{resume_id, job_id, jd_hash, filename, status, skipped_duplicate?|reason?}], llm_mode, llm_top_n, accepted_count}`
Per-file limit unchanged (15 MB). Send 1000 files as several requests (e.g. 50 per request) with the same JD -> same job_id.

## GET /api/batches/{batch_id}   (old fields unchanged + live fields)
`{batch_id, job_id, total_files, processed_count, skipped_count, failed_count, status (QUEUED|RUNNING|COMPLETED|FAILED), failures, started_at, finished_at,
  stage (queued|hashing|ingesting|scoring|ranking|completed|failed), current_file, ingested_count, files_per_sec, eta_seconds, elapsed_seconds, done_count,
  llm_polish: null | {mode, status (queued|running|completed|skipped|failed), total, done, polished, fallback, reason?}}`
Live fields are null after a server restart (status counts stay in SQLite).

## GET /api/jobs/{job_id}/progress   (NEW, all batches of a job)
`{job_id, status, total_files, processed_count, skipped_count, failed_count, done_count, files_per_sec, eta_seconds, batches:[<batch object above>]}` — 404 if the job has no batches.

## POST /api/resumes/{resume_id}/explain/polish?job_id=&force=false   (NEW)
On-demand Ollama polish of one candidate's summary. Scores/decisions are never changed.
`{resume_id, job_id, ollama_available, polished, explanation_source ("local"|"hybrid"), summary, local_summary}`

## GET /api/config  (added keys)
`llm_mode, llm_mode_for_use_llm, llm_top_n, llm_modes, ingest_process_workers, batch_chunk_size, max_file_bytes`

## Explanation object (`explanation` in GET /api/resumes/results/{id}; stored in scores.explanation_json)
Old keys kept: `summary, strengths[{claim, evidence}], gaps[{gap, impact}], bullet_reasons[], differentiating_note, source`.
`source`: `local_evidence` | `hybrid_ollama` | (legacy_all) `ollama` / `deterministic_fallback`.
New keys:
- `explanation_source`: `local` | `hybrid`;  `local_summary`: the deterministic summary (kept when Ollama polishes)
- `requirements_match`: `[{id, requirement, kind (skill|experience|education|seniority|statement|certification), priority (must|core|nice), status (met|partial|missing), score 0..1, evidence:[{text, section, source, similarity?}], note}]`
- `match_summary`: `{requirements_total, must_total, must_met, must_partial, must_missing, core_total, core_met, nice_total, nice_met, coverage_pct, semantic}`
- `facts`: `{candidate_name, total_experience_years, relevant_experience_years, current_title, current_company, roles, companies, avg_tenure_months, seniority, education, highest_degree_level, certifications, skills_with_years, achievements, projects, employment_gaps}`
- `risk_flags`: `[{flag (short_tenure|employment_gap|unverified_must_haves|undated_experience|low_ocr_confidence|thin_resume), severity, detail}]`

## Hybrid Ollama (optional)
Local explainer always runs first; Ollama only rewrites the summary from compact structured evidence
(`think:false`, JSON `format` schema, temperature 0.2, num_predict 256, num_ctx 3072, keep_alive 15m, 10 s timeout,
2 concurrent calls). Timeout / error / invalid JSON / numbers not present in the evidence -> local summary kept.
`hybrid_top_n` polishes the job's current top N after each batch; `hybrid_all` polishes every resume of the batch.