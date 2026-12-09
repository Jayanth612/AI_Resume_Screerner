"""SQLite (WAL mode + FTS5) local storage designed for 100k+ resumes with paginated reads."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from app.config import settings
from app.core.logging_config import get_logger
from app.scoring.distribution import ScoreDistribution

logger = get_logger(__name__)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SQLiteStore:
    """Thread-safe SQLite WAL repository with FTS5 chunk search and paginated queries."""

    def __init__(self, db_path: Path | str | None = None):
        self.db_path = Path(db_path or settings.sqlite_db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.Lock()
        self._init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=settings.sqlite_busy_timeout_ms / 1000.0,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute(f"PRAGMA busy_timeout={settings.sqlite_busy_timeout_ms};")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._write_lock, self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    title TEXT,
                    jd_text TEXT NOT NULL,
                    requirements_json TEXT NOT NULL,
                    weights_json TEXT NOT NULL,
                    allow_missing_must_have INTEGER DEFAULT 0,
                    histogram_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS candidates (
                    resume_id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    candidate_name TEXT,
                    filename TEXT,
                    file_path TEXT,
                    status TEXT NOT NULL,
                    error_message TEXT,
                    extraction_method TEXT,
                    page_count INTEGER DEFAULT 1,
                    mean_ocr_confidence REAL,
                    warnings_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS parsed_resumes (
                    resume_id TEXT PRIMARY KEY,
                    content_hash TEXT NOT NULL,
                    parsed_json TEXT NOT NULL,
                    cleaned_text TEXT NOT NULL,
                    FOREIGN KEY (resume_id) REFERENCES candidates(resume_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS features (
                    id TEXT PRIMARY KEY,
                    resume_id TEXT NOT NULL,
                    job_id TEXT NOT NULL,
                    cache_key TEXT NOT NULL,
                    sub_features_json TEXT NOT NULL,
                    feature_details_json TEXT NOT NULL,
                    relations_json TEXT NOT NULL,
                    FOREIGN KEY (resume_id) REFERENCES candidates(resume_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS scores (
                    id TEXT PRIMARY KEY,
                    resume_id TEXT NOT NULL,
                    job_id TEXT NOT NULL,
                    cache_key TEXT NOT NULL,
                    config_version TEXT NOT NULL,
                    final_score REAL NOT NULL,
                    percentile REAL DEFAULT 0.0,
                    decision TEXT NOT NULL,
                    passed_hard_filters INTEGER NOT NULL,
                    knockout_reasons_json TEXT NOT NULL,
                    breakdown_json TEXT NOT NULL,
                    explanation_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (resume_id) REFERENCES candidates(resume_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS traces (
                    id TEXT PRIMARY KEY,
                    resume_id TEXT NOT NULL,
                    job_id TEXT NOT NULL,
                    trace_json TEXT NOT NULL,
                    FOREIGN KEY (resume_id) REFERENCES candidates(resume_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS tiebreaks (
                    id TEXT PRIMARY KEY,
                    resume_id TEXT NOT NULL,
                    job_id TEXT NOT NULL,
                    rank_pos INTEGER NOT NULL,
                    tie_broken INTEGER NOT NULL,
                    criterion TEXT,
                    reason TEXT,
                    near_tie INTEGER NOT NULL,
                    near_tie_with_json TEXT NOT NULL,
                    FOREIGN KEY (resume_id) REFERENCES candidates(resume_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS resume_chunks (
                    chunk_id TEXT PRIMARY KEY,
                    resume_id TEXT NOT NULL,
                    job_id TEXT NOT NULL,
                    section TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    chunk_text TEXT NOT NULL,
                    embedding_json TEXT,
                    FOREIGN KEY (resume_id) REFERENCES candidates(resume_id) ON DELETE CASCADE
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS resume_chunks_fts USING fts5(
                    chunk_id UNINDEXED,
                    resume_id UNINDEXED,
                    job_id UNINDEXED,
                    section,
                    chunk_text
                );

                CREATE TABLE IF NOT EXISTS batch_runs (
                    batch_id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    total_files INTEGER NOT NULL,
                    processed_count INTEGER DEFAULT 0,
                    skipped_count INTEGER DEFAULT 0,
                    failed_count INTEGER DEFAULT 0,
                    status TEXT NOT NULL,
                    failures_json TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT
                );

                CREATE TABLE IF NOT EXISTS chat_sessions (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    job_id TEXT,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    citations_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_scores_job_score ON scores(job_id, final_score DESC);
                CREATE INDEX IF NOT EXISTS idx_scores_resume ON scores(resume_id);
                CREATE INDEX IF NOT EXISTS idx_candidates_job_hash ON candidates(job_id, content_hash);
                CREATE INDEX IF NOT EXISTS idx_candidates_job_status ON candidates(job_id, status);
                CREATE INDEX IF NOT EXISTS idx_tiebreaks_job_rank ON tiebreaks(job_id, rank_pos ASC);
                CREATE INDEX IF NOT EXISTS idx_chunks_job_resume ON resume_chunks(job_id, resume_id);
                CREATE INDEX IF NOT EXISTS idx_chat_session ON chat_sessions(session_id, created_at ASC);
                """
            )
            conn.commit()

    # ------------------------------------------------------------------
    # Jobs & Distribution Histogram
    # ------------------------------------------------------------------

    def upsert_job(
        self,
        job_id: str,
        title: str,
        jd_text: str,
        requirements_dict: Dict[str, Any],
        weights_dict: Dict[str, float],
        allow_missing_must_have: int = 0,
    ) -> None:
        with self._write_lock, self.connect() as conn:
            existing = conn.execute("SELECT job_id FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE jobs SET title = ?, jd_text = ?, requirements_json = ?,
                        weights_json = ?, allow_missing_must_have = ?
                    WHERE job_id = ?
                    """,
                    (
                        title,
                        jd_text,
                        json.dumps(requirements_dict),
                        json.dumps(weights_dict),
                        allow_missing_must_have,
                        job_id,
                    ),
                )
            else:
                dist = ScoreDistribution()
                conn.execute(
                    """
                    INSERT INTO jobs (job_id, title, jd_text, requirements_json, weights_json,
                        allow_missing_must_have, histogram_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        job_id,
                        title,
                        jd_text,
                        json.dumps(requirements_dict),
                        json.dumps(weights_dict),
                        allow_missing_must_have,
                        json.dumps(dist.bins),
                        _utc_now(),
                    ),
                )
            conn.commit()

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if not row:
                return None
            return {
                "job_id": row["job_id"],
                "title": row["title"],
                "jd_text": row["jd_text"],
                "requirements": json.loads(row["requirements_json"]),
                "weights": json.loads(row["weights_json"]),
                "allow_missing_must_have": row["allow_missing_must_have"],
                "histogram": json.loads(row["histogram_json"]),
                "created_at": row["created_at"],
            }

    def list_jobs(self, limit: int = 25) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT j.job_id, j.title, j.created_at,
                       (SELECT COUNT(*) FROM candidates c WHERE c.job_id = j.job_id) AS candidate_count
                FROM jobs j
                ORDER BY j.created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def update_histogram_and_percentile(self, job_id: str, score_pct: float) -> float:
        """Incrementally update stored histogram and return candidate's percentile rank."""
        with self._write_lock, self.connect() as conn:
            row = conn.execute("SELECT histogram_json FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            bins = json.loads(row["histogram_json"]) if row else None
            dist = ScoreDistribution(bins)
            dist.add(score_pct)
            pct = dist.percentile(score_pct)
            if row:
                conn.execute(
                    "UPDATE jobs SET histogram_json = ? WHERE job_id = ?",
                    (json.dumps(dist.bins), job_id),
                )
                conn.commit()
            return pct

    # ------------------------------------------------------------------
    # Deduplication / Resumable Check
    # ------------------------------------------------------------------

    def find_existing_processed(
        self,
        job_id: str,
        content_hash: str,
        config_version: str,
    ) -> Optional[str]:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT c.resume_id
                FROM candidates c
                JOIN scores s ON s.resume_id = c.resume_id AND s.job_id = c.job_id
                WHERE c.job_id = ? AND c.content_hash = ? AND c.status = 'PROCESSED'
                  AND s.config_version = ?
                LIMIT 1
                """,
                (job_id, content_hash, config_version),
            ).fetchone()
            return row["resume_id"] if row else None

    # ------------------------------------------------------------------
    # Persistence of Complete Resume Result
    # ------------------------------------------------------------------

    def save_candidate_processing(
        self,
        resume_id: str,
        job_id: str,
        content_hash: str,
        filename: str,
        file_path: str,
    ) -> None:
        now = _utc_now()
        with self._write_lock, self.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO candidates (
                    resume_id, job_id, content_hash, candidate_name, filename, file_path,
                    status, error_message, extraction_method, page_count, mean_ocr_confidence,
                    warnings_json, created_at, updated_at
                ) VALUES (?, ?, ?, NULL, ?, ?, 'PROCESSING', NULL, NULL, 1, NULL, '[]', ?, ?)
                """,
                (resume_id, job_id, content_hash, filename, file_path, now, now),
            )
            conn.commit()

    def save_candidate_error(
        self,
        resume_id: str,
        job_id: str,
        content_hash: str,
        filename: str,
        file_path: str,
        error_message: str,
    ) -> None:
        now = _utc_now()
        with self._write_lock, self.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO candidates (
                    resume_id, job_id, content_hash, candidate_name, filename, file_path,
                    status, error_message, extraction_method, page_count, mean_ocr_confidence,
                    warnings_json, created_at, updated_at
                ) VALUES (?, ?, ?, 'Unknown', ?, ?, 'ERROR', ?, NULL, 0, NULL, '[]', ?, ?)
                """,
                (resume_id, job_id, content_hash, filename, file_path, error_message, now, now),
            )
            conn.commit()

    def save_processed_resume(
        self,
        resume_id: str,
        job_id: str,
        parsed_dict: Dict[str, Any],
        scoring_dict: Dict[str, Any],
        explanation_dict: Dict[str, Any],
        trace_dict: Dict[str, Any],
        chunks: List[Dict[str, Any]],
        percentile: float,
        file_path: str,
    ) -> None:
        now = _utc_now()
        ext = parsed_dict.get("extraction", {})
        contact = parsed_dict.get("contact", {})
        content_hash = ext.get("content_hash", "")
        candidate_name = contact.get("name") or "Unknown"
        filename = parsed_dict.get("filename", "")

        with self._write_lock, self.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO candidates (
                    resume_id, job_id, content_hash, candidate_name, filename, file_path,
                    status, error_message, extraction_method, page_count, mean_ocr_confidence,
                    warnings_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'PROCESSED', NULL, ?, ?, ?, ?, ?, ?)
                """,
                (
                    resume_id,
                    job_id,
                    content_hash,
                    candidate_name,
                    filename,
                    file_path,
                    ext.get("extraction_method", "text"),
                    int(ext.get("page_count", 1)),
                    ext.get("mean_ocr_confidence"),
                    json.dumps(ext.get("warnings", [])),
                    now,
                    now,
                ),
            )

            conn.execute(
                """
                INSERT OR REPLACE INTO parsed_resumes (resume_id, content_hash, parsed_json, cleaned_text)
                VALUES (?, ?, ?, ?)
                """,
                (resume_id, content_hash, json.dumps(parsed_dict), parsed_dict.get("cleaned_text", "")),
            )

            feat_details = scoring_dict.get("feature_details", {})
            conn.execute("DELETE FROM features WHERE resume_id = ? AND job_id = ?", (resume_id, job_id))
            conn.execute(
                """
                INSERT INTO features (id, resume_id, job_id, cache_key, sub_features_json,
                    feature_details_json, relations_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uuid.uuid4().hex,
                    resume_id,
                    job_id,
                    scoring_dict.get("cache_key", ""),
                    json.dumps(scoring_dict.get("sub_features", {})),
                    json.dumps(feat_details),
                    json.dumps(feat_details.get("relations", {})),
                ),
            )

            fe = scoring_dict.get("filter_evaluation", {})
            conn.execute("DELETE FROM scores WHERE resume_id = ? AND job_id = ?", (resume_id, job_id))
            conn.execute(
                """
                INSERT INTO scores (id, resume_id, job_id, cache_key, config_version, final_score,
                    percentile, decision, passed_hard_filters, knockout_reasons_json,
                    breakdown_json, explanation_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uuid.uuid4().hex,
                    resume_id,
                    job_id,
                    scoring_dict.get("cache_key", ""),
                    scoring_dict.get("config_version", settings.config_version),
                    float(scoring_dict.get("final_score", 0.0)),
                    float(percentile),
                    scoring_dict.get("decision", "REVIEW"),
                    1 if scoring_dict.get("passed_hard_filters", True) else 0,
                    json.dumps(fe.get("knockout_reasons", [])),
                    json.dumps(scoring_dict.get("breakdown", [])),
                    json.dumps(explanation_dict),
                    now,
                ),
            )

            conn.execute("DELETE FROM traces WHERE resume_id = ? AND job_id = ?", (resume_id, job_id))
            conn.execute(
                "INSERT INTO traces (id, resume_id, job_id, trace_json) VALUES (?, ?, ?, ?)",
                (uuid.uuid4().hex, resume_id, job_id, json.dumps(trace_dict)),
            )

            # Replace chunks + FTS5 entries
            conn.execute("DELETE FROM resume_chunks WHERE resume_id = ? AND job_id = ?", (resume_id, job_id))
            conn.execute("DELETE FROM resume_chunks_fts WHERE resume_id = ? AND job_id = ?", (resume_id, job_id))
            for ch in chunks:
                cid = ch["chunk_id"]
                conn.execute(
                    """
                    INSERT INTO resume_chunks (chunk_id, resume_id, job_id, section, chunk_index, chunk_text, embedding_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cid,
                        resume_id,
                        job_id,
                        ch["section"],
                        ch["chunk_index"],
                        ch["chunk_text"],
                        json.dumps(ch["embedding"]) if ch.get("embedding") is not None else None,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO resume_chunks_fts (chunk_id, resume_id, job_id, section, chunk_text)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (cid, resume_id, job_id, ch["section"], ch["chunk_text"]),
                )

            conn.commit()

    def save_processed_resumes_batch(
        self,
        job_id: str,
        records: List[Dict[str, Any]],
    ) -> List[float]:
        """
        Persist an entire chunk of processed resumes + histogram updates in ONE SQLite WAL transaction.
        Each record has: resume_id, parsed_dict, scoring_dict, explanation_dict, trace_dict, chunks, file_path.
        Returns list of computed percentiles in the same order.
        """
        if not records:
            return []
        now = _utc_now()
        percentiles: List[float] = []

        with self._write_lock, self.connect() as conn:
            jrow = conn.execute("SELECT histogram_json FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            bins = json.loads(jrow["histogram_json"]) if jrow else None
            dist = ScoreDistribution(bins)

            for rec in records:
                resume_id = rec["resume_id"]
                parsed_dict = rec["parsed_dict"]
                scoring_dict = rec["scoring_dict"]
                explanation_dict = rec["explanation_dict"]
                trace_dict = rec["trace_dict"]
                chunks = rec["chunks"]
                file_path = rec["file_path"]

                final_score = float(scoring_dict.get("final_score", 0.0))
                dist.add(final_score)
                pct = dist.percentile(final_score)
                percentiles.append(pct)

                stages = trace_dict.get("stages", [])
                if stages and stages[-1].get("stage") == "Final Rank & Decision":
                    stages[-1].setdefault("details", {})["percentile"] = pct

                ext = parsed_dict.get("extraction", {})
                contact = parsed_dict.get("contact", {})
                content_hash = ext.get("content_hash", "")
                candidate_name = contact.get("name") or "Unknown"
                filename = parsed_dict.get("filename", "")

                conn.execute(
                    """
                    INSERT OR REPLACE INTO candidates (
                        resume_id, job_id, content_hash, candidate_name, filename, file_path,
                        status, error_message, extraction_method, page_count, mean_ocr_confidence,
                        warnings_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'PROCESSED', NULL, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        resume_id,
                        job_id,
                        content_hash,
                        candidate_name,
                        filename,
                        file_path,
                        ext.get("extraction_method", "text"),
                        int(ext.get("page_count", 1)),
                        ext.get("mean_ocr_confidence"),
                        json.dumps(ext.get("warnings", [])),
                        now,
                        now,
                    ),
                )
                conn.execute(
                    """
                    INSERT OR REPLACE INTO parsed_resumes (resume_id, content_hash, parsed_json, cleaned_text)
                    VALUES (?, ?, ?, ?)
                    """,
                    (resume_id, content_hash, json.dumps(parsed_dict), parsed_dict.get("cleaned_text", "")),
                )

                feat_details = scoring_dict.get("feature_details", {})
                conn.execute("DELETE FROM features WHERE resume_id = ? AND job_id = ?", (resume_id, job_id))
                conn.execute(
                    """
                    INSERT INTO features (id, resume_id, job_id, cache_key, sub_features_json,
                        feature_details_json, relations_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        uuid.uuid4().hex,
                        resume_id,
                        job_id,
                        scoring_dict.get("cache_key", ""),
                        json.dumps(scoring_dict.get("sub_features", {})),
                        json.dumps(feat_details),
                        json.dumps(feat_details.get("relations", {})),
                    ),
                )

                fe = scoring_dict.get("filter_evaluation", {})
                conn.execute("DELETE FROM scores WHERE resume_id = ? AND job_id = ?", (resume_id, job_id))
                conn.execute(
                    """
                    INSERT INTO scores (id, resume_id, job_id, cache_key, config_version, final_score,
                        percentile, decision, passed_hard_filters, knockout_reasons_json,
                        breakdown_json, explanation_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        uuid.uuid4().hex,
                        resume_id,
                        job_id,
                        scoring_dict.get("cache_key", ""),
                        scoring_dict.get("config_version", settings.config_version),
                        final_score,
                        float(pct),
                        scoring_dict.get("decision", "REVIEW"),
                        1 if scoring_dict.get("passed_hard_filters", True) else 0,
                        json.dumps(fe.get("knockout_reasons", [])),
                        json.dumps(scoring_dict.get("breakdown", [])),
                        json.dumps(explanation_dict),
                        now,
                    ),
                )

                conn.execute("DELETE FROM traces WHERE resume_id = ? AND job_id = ?", (resume_id, job_id))
                conn.execute(
                    "INSERT INTO traces (id, resume_id, job_id, trace_json) VALUES (?, ?, ?, ?)",
                    (uuid.uuid4().hex, resume_id, job_id, json.dumps(trace_dict)),
                )

                conn.execute("DELETE FROM resume_chunks WHERE resume_id = ? AND job_id = ?", (resume_id, job_id))
                conn.execute("DELETE FROM resume_chunks_fts WHERE resume_id = ? AND job_id = ?", (resume_id, job_id))
                for ch in chunks:
                    cid = ch["chunk_id"]
                    conn.execute(
                        """
                        INSERT INTO resume_chunks (chunk_id, resume_id, job_id, section, chunk_index, chunk_text, embedding_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            cid,
                            resume_id,
                            job_id,
                            ch["section"],
                            ch["chunk_index"],
                            ch["chunk_text"],
                            json.dumps(ch["embedding"]) if ch.get("embedding") is not None else None,
                        ),
                    )
                    conn.execute(
                        """
                        INSERT INTO resume_chunks_fts (chunk_id, resume_id, job_id, section, chunk_text)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (cid, resume_id, job_id, ch["section"], ch["chunk_text"]),
                    )

            if jrow:
                conn.execute(
                    "UPDATE jobs SET histogram_json = ? WHERE job_id = ?",
                    (json.dumps(dist.bins), job_id),
                )
            conn.commit()
        return percentiles

    def update_chunk_embeddings(self, updates: List[Tuple[str, List[float]]]) -> None:
        """Populate embedding_json on existing resume_chunks rows in one transaction."""
        if not updates:
            return
        with self._write_lock, self.connect() as conn:
            conn.executemany(
                "UPDATE resume_chunks SET embedding_json = ? WHERE chunk_id = ?",
                [(json.dumps(vec), cid) for cid, vec in updates],
            )
            conn.commit()

    def save_tiebreaks_for_job(self, job_id: str, ranked_items: List[Dict[str, Any]]) -> None:
        with self._write_lock, self.connect() as conn:
            conn.execute("DELETE FROM tiebreaks WHERE job_id = ?", (job_id,))
            for item in ranked_items:
                tb = item.get("tie_break", {})
                conn.execute(
                    """
                    INSERT INTO tiebreaks (id, resume_id, job_id, rank_pos, tie_broken,
                        criterion, reason, near_tie, near_tie_with_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        uuid.uuid4().hex,
                        item["resume_id"],
                        job_id,
                        int(tb.get("rank", item.get("rank", 0))),
                        1 if tb.get("tie_broken") else 0,
                        tb.get("tie_break_criterion"),
                        tb.get("tie_break_reason", ""),
                        1 if tb.get("near_tie") else 0,
                        json.dumps(tb.get("near_tie_with", [])),
                    ),
                )
            conn.commit()

    def get_all_scoring_rows_for_ranking(self, job_id: str) -> List[Dict[str, Any]]:
        """Fetch lightweight ranking projection for tie-break cascade on a job."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT c.resume_id, c.candidate_name, s.final_score, s.passed_hard_filters,
                       f.sub_features_json, f.feature_details_json
                FROM candidates c
                JOIN scores s ON s.resume_id = c.resume_id AND s.job_id = c.job_id
                JOIN features f ON f.resume_id = c.resume_id AND f.job_id = c.job_id
                WHERE c.job_id = ? AND c.status = 'PROCESSED'
                """,
                (job_id,),
            ).fetchall()
            out = []
            for r in rows:
                fd = json.loads(r["feature_details_json"])
                out.append(
                    {
                        "resume_id": r["resume_id"],
                        "candidate_name": r["candidate_name"],
                        "final_score": r["final_score"],
                        "passed_hard_filters": bool(r["passed_hard_filters"]),
                        "sub_features": json.loads(r["sub_features_json"]),
                        "recent_relevant_years": float(
                            fd.get("experience", {}).get("recent_relevant_years", 0.0)
                        ),
                    }
                )
            return out

    # ------------------------------------------------------------------
    # Paginated Reads & Candidate Details (Streaming / Memory-safe)
    # ------------------------------------------------------------------

    def list_candidates_paginated(
        self,
        job_id: Optional[str] = None,
        page: int = 1,
        page_size: int = 25,
        decision: Optional[str] = None,
        search: Optional[str] = None,
        sort_by: str = "rank",
    ) -> Dict[str, Any]:
        page = max(1, page)
        page_size = max(1, min(200, page_size))
        offset = (page - 1) * page_size

        where_clauses = ["1=1"]
        params: List[Any] = []
        if job_id:
            where_clauses.append("c.job_id = ?")
            params.append(job_id)
        if decision and decision != "all":
            if decision.lower() == "error":
                where_clauses.append("c.status IN ('ERROR', 'INVALID_RESUME')")
            elif decision.lower() == "pending":
                where_clauses.append("c.status = 'PROCESSING'")
            else:
                where_clauses.append("UPPER(s.decision) = ?")
                params.append(decision.upper())
        if search:
            where_clauses.append("(LOWER(c.candidate_name) LIKE ? OR LOWER(c.resume_id) LIKE ? OR LOWER(c.filename) LIKE ?)")
            pat = f"%{search.lower()}%"
            params.extend([pat, pat, pat])

        where_sql = " AND ".join(where_clauses)
        order_sql = {
            "rank": "COALESCE(t.rank_pos, 9999999) ASC, COALESCE(s.final_score, -1) DESC, c.created_at DESC",
            "score_desc": "COALESCE(s.final_score, -1) DESC, COALESCE(t.rank_pos, 9999999) ASC",
            "score_asc": "COALESCE(s.final_score, 999) ASC",
            "recent": "c.created_at DESC",
        }.get(sort_by, "COALESCE(t.rank_pos, 9999999) ASC")

        with self.connect() as conn:
            total = conn.execute(
                f"""
                SELECT COUNT(*) AS cnt
                FROM candidates c
                LEFT JOIN scores s ON s.resume_id = c.resume_id AND s.job_id = c.job_id
                WHERE {where_sql}
                """,
                params,
            ).fetchone()["cnt"]

            rows = conn.execute(
                f"""
                SELECT c.resume_id, c.job_id, c.candidate_name, c.filename, c.status,
                       c.error_message, c.extraction_method, c.page_count, c.mean_ocr_confidence,
                       c.warnings_json, c.created_at,
                       s.final_score, s.percentile, s.decision, s.passed_hard_filters,
                       s.knockout_reasons_json,
                       t.rank_pos, t.tie_broken, t.criterion, t.reason AS tie_reason,
                       t.near_tie, t.near_tie_with_json,
                       f.sub_features_json, f.feature_details_json
                FROM candidates c
                LEFT JOIN scores s ON s.resume_id = c.resume_id AND s.job_id = c.job_id
                LEFT JOIN tiebreaks t ON t.resume_id = c.resume_id AND t.job_id = c.job_id
                LEFT JOIN features f ON f.resume_id = c.resume_id AND f.job_id = c.job_id
                WHERE {where_sql}
                ORDER BY {order_sql}
                LIMIT ? OFFSET ?
                """,
                params + [page_size, offset],
            ).fetchall()

            items = []
            for r in rows:
                fd = json.loads(r["feature_details_json"]) if r["feature_details_json"] else {}
                skills_fd = fd.get("skills", {})
                items.append(
                    {
                        "resume_id": r["resume_id"],
                        "job_id": r["job_id"],
                        "jd_hash": r["job_id"],
                        "candidate_name": r["candidate_name"] or "Unknown",
                        "filename": r["filename"],
                        "status": r["status"],
                        "error_message": r["error_message"],
                        "extraction_method": r["extraction_method"],
                        "page_count": r["page_count"],
                        "mean_ocr_confidence": r["mean_ocr_confidence"],
                        "warnings": json.loads(r["warnings_json"]) if r["warnings_json"] else [],
                        "upload_time": r["created_at"],
                        "final_score": r["final_score"],
                        "percentile": r["percentile"],
                        "decision": r["decision"],
                        "passed_hard_filters": bool(r["passed_hard_filters"]) if r["passed_hard_filters"] is not None else None,
                        "knockout_reasons": json.loads(r["knockout_reasons_json"]) if r["knockout_reasons_json"] else [],
                        "rank": r["rank_pos"],
                        "tie_break": {
                            "rank": r["rank_pos"],
                            "tie_broken": bool(r["tie_broken"]),
                            "criterion": r["criterion"],
                            "reason": r["tie_reason"] or "",
                            "near_tie": bool(r["near_tie"]),
                            "near_tie_with": json.loads(r["near_tie_with_json"]) if r["near_tie_with_json"] else [],
                        }
                        if r["rank_pos"] is not None
                        else None,
                        "sub_features": json.loads(r["sub_features_json"]) if r["sub_features_json"] else {},
                        "skill_data": {
                            "matched": skills_fd.get("matched_must_have", []),
                            "missing": skills_fd.get("missing_must_have", []),
                            "matched_preferred": skills_fd.get("matched_preferred", []),
                        },
                        "experience_years": fd.get("experience", {}).get("total_years", 0.0),
                    }
                )

            return {
                "items": items,
                "total": total,
                "page": page,
                "page_size": page_size,
                "total_pages": max(1, (total + page_size - 1) // page_size),
            }

    def get_candidate_detail(self, resume_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            cand = conn.execute("SELECT * FROM candidates WHERE resume_id = ?", (resume_id,)).fetchone()
            if not cand:
                return None

            parsed_row = conn.execute("SELECT * FROM parsed_resumes WHERE resume_id = ?", (resume_id,)).fetchone()
            feat_row = conn.execute(
                "SELECT * FROM features WHERE resume_id = ? AND job_id = ?",
                (resume_id, cand["job_id"]),
            ).fetchone()
            score_row = conn.execute(
                "SELECT * FROM scores WHERE resume_id = ? AND job_id = ?",
                (resume_id, cand["job_id"]),
            ).fetchone()
            trace_row = conn.execute(
                "SELECT * FROM traces WHERE resume_id = ? AND job_id = ?",
                (resume_id, cand["job_id"]),
            ).fetchone()
            tie_row = conn.execute(
                "SELECT * FROM tiebreaks WHERE resume_id = ? AND job_id = ?",
                (resume_id, cand["job_id"]),
            ).fetchone()

            parsed = json.loads(parsed_row["parsed_json"]) if parsed_row else {}
            explanation = json.loads(score_row["explanation_json"]) if score_row else {}
            breakdown = json.loads(score_row["breakdown_json"]) if score_row else []
            feat_details = json.loads(feat_row["feature_details_json"]) if feat_row else {}
            sub_features = json.loads(feat_row["sub_features_json"]) if feat_row else {}
            relations = json.loads(feat_row["relations_json"]) if feat_row else {}
            trace = json.loads(trace_row["trace_json"]) if trace_row else {}

            skills_fd = feat_details.get("skills", {})

            return {
                "resume_id": cand["resume_id"],
                "job_id": cand["job_id"],
                "candidate_name": cand["candidate_name"] or "Unknown",
                "filename": cand["filename"],
                "file_path": cand["file_path"],
                "status": cand["status"],
                "error_message": cand["error_message"],
                "extraction": {
                    "extraction_method": cand["extraction_method"],
                    "page_count": cand["page_count"],
                    "mean_ocr_confidence": cand["mean_ocr_confidence"],
                    "warnings": json.loads(cand["warnings_json"]) if cand["warnings_json"] else [],
                },
                "final_score": score_row["final_score"] if score_row else None,
                "percentile": score_row["percentile"] if score_row else None,
                "decision": score_row["decision"] if score_row else None,
                "passed_hard_filters": bool(score_row["passed_hard_filters"]) if score_row else None,
                "knockout_reasons": json.loads(score_row["knockout_reasons_json"]) if score_row else [],
                "breakdown": breakdown,
                "engine_scores": [
                    {"engine": b["label"], "score": round(b["raw_value"] * 100, 2)}
                    for b in breakdown
                ],
                "sub_features": sub_features,
                "feature_details": feat_details,
                "relations": relations,
                "explanation": explanation,
                "explanations": explanation.get("bullet_reasons", []),
                "trace": trace,
                "tie_break": {
                    "rank": tie_row["rank_pos"],
                    "tie_broken": bool(tie_row["tie_broken"]),
                    "criterion": tie_row["criterion"],
                    "reason": tie_row["reason"],
                    "near_tie": bool(tie_row["near_tie"]),
                    "near_tie_with": json.loads(tie_row["near_tie_with_json"]),
                }
                if tie_row
                else None,
                "parsed_resume": parsed,
                "extracted_text": parsed_row["cleaned_text"] if parsed_row else "",
                "skill_data": {
                    "matched": skills_fd.get("matched_must_have", []),
                    "missing": skills_fd.get("missing_must_have", []),
                    "matched_preferred": skills_fd.get("matched_preferred", []),
                },
            }

    def get_dashboard_stats(self, job_id: Optional[str] = None) -> Dict[str, Any]:
        """Compute funnel, distribution, extraction quality, and top skills via streaming queries."""
        where = "WHERE job_id = ?" if job_id else ""
        params = (job_id,) if job_id else ()

        with self.connect() as conn:
            uploaded = conn.execute(f"SELECT COUNT(*) AS c FROM candidates {where}", params).fetchone()["c"]
            parsed_cnt = conn.execute(
                f"SELECT COUNT(*) AS c FROM candidates {where} {'AND' if where else 'WHERE'} status = 'PROCESSED'",
                params,
            ).fetchone()["c"]
            err_cnt = conn.execute(
                f"SELECT COUNT(*) AS c FROM candidates {where} {'AND' if where else 'WHERE'} status IN ('ERROR', 'INVALID_RESUME')",
                params,
            ).fetchone()["c"]
            pending_cnt = conn.execute(
                f"SELECT COUNT(*) AS c FROM candidates {where} {'AND' if where else 'WHERE'} status = 'PROCESSING'",
                params,
            ).fetchone()["c"]

            score_where = "WHERE s.job_id = ?" if job_id else ""
            passed_filters = conn.execute(
                f"SELECT COUNT(*) AS c FROM scores s {score_where} {'AND' if score_where else 'WHERE'} s.passed_hard_filters = 1",
                params,
            ).fetchone()["c"]
            shortlisted = conn.execute(
                f"SELECT COUNT(*) AS c FROM scores s {score_where} {'AND' if score_where else 'WHERE'} s.decision = 'SHORTLISTED'",
                params,
            ).fetchone()["c"]
            review_cnt = conn.execute(
                f"SELECT COUNT(*) AS c FROM scores s {score_where} {'AND' if score_where else 'WHERE'} s.decision = 'REVIEW'",
                params,
            ).fetchone()["c"]
            rejected_cnt = conn.execute(
                f"SELECT COUNT(*) AS c FROM scores s {score_where} {'AND' if score_where else 'WHERE'} s.decision IN ('REJECTED', 'FILTERED_OUT')",
                params,
            ).fetchone()["c"]
            avg_score_row = conn.execute(
                f"SELECT AVG(s.final_score) AS avg_s FROM scores s {score_where}",
                params,
            ).fetchone()
            avg_score = round(float(avg_score_row["avg_s"] or 0.0), 2)

            # Extraction quality summary
            ext_rows = conn.execute(
                f"""
                SELECT extraction_method, COUNT(*) AS cnt, AVG(mean_ocr_confidence) AS avg_ocr
                FROM candidates {where}
                GROUP BY extraction_method
                """,
                params,
            ).fetchall()
            extraction_summary = [
                {
                    "method": r["extraction_method"] or "unknown",
                    "count": r["cnt"],
                    "avg_ocr_confidence": round(r["avg_ocr"], 1) if r["avg_ocr"] is not None else None,
                }
                for r in ext_rows
            ]

            # Score distribution histogram
            dist = ScoreDistribution()
            if job_id:
                jrow = conn.execute("SELECT histogram_json FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
                if jrow:
                    dist = ScoreDistribution(json.loads(jrow["histogram_json"]))
            else:
                cursor = conn.execute("SELECT final_score FROM scores")
                for row in cursor:
                    dist.add(float(row["final_score"]))

            # Top skills streamed from parsed_resumes (bounded sample for speed if >10k)
            skill_counts: Dict[str, int] = {}
            join_where = "WHERE c.job_id = ?" if job_id else ""
            cursor = conn.execute(
                f"""
                SELECT p.parsed_json
                FROM parsed_resumes p
                JOIN candidates c ON c.resume_id = p.resume_id
                {join_where}
                LIMIT 5000
                """,
                params,
            )
            for row in cursor:
                pdata = json.loads(row["parsed_json"])
                for sk in pdata.get("skills_normalized", []):
                    skill_counts[sk] = skill_counts.get(sk, 0) + 1

            top_skills = [
                {"skill": k, "count": v}
                for k, v in sorted(skill_counts.items(), key=lambda kv: -kv[1])[:12]
            ]

            return {
                "funnel": {
                    "uploaded": uploaded,
                    "parsed": parsed_cnt,
                    "passed_filters": passed_filters,
                    "shortlisted": shortlisted,
                    "review": review_cnt,
                    "rejected": rejected_cnt,
                    "errors": err_cnt,
                    "pending": pending_cnt,
                },
                "average_score": avg_score,
                "score_distribution": dist.summary_buckets(),
                "extraction_summary": extraction_summary,
                "top_skills": top_skills,
            }

    # ------------------------------------------------------------------
    # Batch Progress, Delete, FTS5 Search & Chat History
    # ------------------------------------------------------------------

    def create_or_update_batch(
        self,
        batch_id: str,
        job_id: str,
        total_files: int,
        processed_count: int = 0,
        skipped_count: int = 0,
        failed_count: int = 0,
        status: str = "RUNNING",
        failures: Optional[List[Dict[str, str]]] = None,
        finished: bool = False,
    ) -> None:
        with self._write_lock, self.connect() as conn:
            existing = conn.execute("SELECT batch_id FROM batch_runs WHERE batch_id = ?", (batch_id,)).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE batch_runs
                    SET processed_count = ?, skipped_count = ?, failed_count = ?,
                        status = ?, failures_json = ?, finished_at = ?
                    WHERE batch_id = ?
                    """,
                    (
                        processed_count,
                        skipped_count,
                        failed_count,
                        status,
                        json.dumps(failures or []),
                        _utc_now() if finished else None,
                        batch_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO batch_runs (batch_id, job_id, total_files, processed_count,
                        skipped_count, failed_count, status, failures_json, started_at, finished_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        batch_id,
                        job_id,
                        total_files,
                        processed_count,
                        skipped_count,
                        failed_count,
                        status,
                        json.dumps(failures or []),
                        _utc_now(),
                        _utc_now() if finished else None,
                    ),
                )
            conn.commit()

    def get_batch_status(self, batch_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM batch_runs WHERE batch_id = ?", (batch_id,)).fetchone()
            if not row:
                return None
            return {
                "batch_id": row["batch_id"],
                "job_id": row["job_id"],
                "total_files": row["total_files"],
                "processed_count": row["processed_count"],
                "skipped_count": row["skipped_count"],
                "failed_count": row["failed_count"],
                "status": row["status"],
                "failures": json.loads(row["failures_json"]),
                "started_at": row["started_at"],
                "finished_at": row["finished_at"],
            }

    # ------------------------------------------------------------------
    # Bulk helpers (bulk upload / dedupe / progress / explanation polish)
    # ------------------------------------------------------------------

    def find_existing_processed_many(
        self,
        job_id: str,
        content_hashes: List[str],
        config_version: str,
    ) -> Dict[str, str]:
        """content_hash -> existing processed resume_id, in one query per 500 hashes."""
        hashes = list(dict.fromkeys(h for h in content_hashes if h))
        out: Dict[str, str] = {}
        if not hashes:
            return out
        with self.connect() as conn:
            for i in range(0, len(hashes), 500):
                part = hashes[i : i + 500]
                qs = ",".join("?" * len(part))
                rows = conn.execute(
                    f"""
                    SELECT c.content_hash, c.resume_id
                    FROM candidates c
                    JOIN scores s ON s.resume_id = c.resume_id AND s.job_id = c.job_id
                    WHERE c.job_id = ? AND c.status = 'PROCESSED' AND s.config_version = ?
                      AND c.content_hash IN ({qs})
                    """,
                    (job_id, config_version, *part),
                ).fetchall()
                for r in rows:
                    out.setdefault(r["content_hash"], r["resume_id"])
        return out

    def save_candidates_processing_many(self, rows: List[Tuple[str, str, str, str, str]]) -> None:
        """Bulk version of save_candidate_processing: rows of (resume_id, job_id, content_hash, filename, file_path)."""
        if not rows:
            return
        now = _utc_now()
        with self._write_lock, self.connect() as conn:
            conn.executemany(
                """
                INSERT OR REPLACE INTO candidates (
                    resume_id, job_id, content_hash, candidate_name, filename, file_path,
                    status, error_message, extraction_method, page_count, mean_ocr_confidence,
                    warnings_json, created_at, updated_at
                ) VALUES (?, ?, ?, NULL, ?, ?, 'PROCESSING', NULL, NULL, 1, NULL, '[]', ?, ?)
                """,
                [(rid, jid, h, fn, fp, now, now) for rid, jid, h, fn, fp in rows],
            )
            conn.commit()

    def list_batches_for_job(self, job_id: str) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT batch_id FROM batch_runs WHERE job_id = ? ORDER BY started_at ASC", (job_id,)
            ).fetchall()
        return [b for b in (self.get_batch_status(r["batch_id"]) for r in rows) if b]

    def get_top_ranked_resume_ids(self, job_id: str, n: int) -> List[str]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT resume_id FROM tiebreaks WHERE job_id = ? ORDER BY rank_pos ASC LIMIT ?",
                (job_id, int(n)),
            ).fetchall()
        return [r["resume_id"] for r in rows]

    def get_explanation_rows(self, job_id: str, resume_ids: List[str]) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        if not resume_ids:
            return out
        with self.connect() as conn:
            for i in range(0, len(resume_ids), 500):
                part = resume_ids[i : i + 500]
                qs = ",".join("?" * len(part))
                for r in conn.execute(
                    f"SELECT resume_id, final_score, decision, explanation_json FROM scores WHERE job_id = ? AND resume_id IN ({qs})",
                    (job_id, *part),
                ).fetchall():
                    out[r["resume_id"]] = {
                        "final_score": r["final_score"],
                        "decision": r["decision"],
                        "explanation": json.loads(r["explanation_json"]) if r["explanation_json"] else {},
                    }
        return out

    def update_explanation(self, resume_id: str, job_id: str, explanation: Dict[str, Any]) -> None:
        with self._write_lock, self.connect() as conn:
            conn.execute(
                "UPDATE scores SET explanation_json = ? WHERE resume_id = ? AND job_id = ?",
                (json.dumps(explanation), resume_id, job_id),
            )
            conn.commit()

    def delete_resume(self, resume_id: str) -> bool:
        with self._write_lock, self.connect() as conn:
            conn.execute("DELETE FROM resume_chunks_fts WHERE resume_id = ?", (resume_id,))
            cur = conn.execute("DELETE FROM candidates WHERE resume_id = ?", (resume_id,))
            conn.commit()
            return cur.rowcount > 0

    def delete_all_resumes(self) -> None:
        with self._write_lock, self.connect() as conn:
            conn.executescript(
                """
                DELETE FROM resume_chunks_fts;
                DELETE FROM resume_chunks;
                DELETE FROM tiebreaks;
                DELETE FROM traces;
                DELETE FROM scores;
                DELETE FROM features;
                DELETE FROM parsed_resumes;
                DELETE FROM candidates;
                """
            )
            conn.commit()

    def append_chat_message(
        self,
        session_id: str,
        role: str,
        content: str,
        citations: List[Dict[str, Any]] | None = None,
        job_id: Optional[str] = None,
    ) -> None:
        with self._write_lock, self.connect() as conn:
            conn.execute(
                """
                INSERT INTO chat_sessions (id, session_id, job_id, role, content, citations_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (uuid.uuid4().hex, session_id, job_id, role, content, json.dumps(citations or []), _utc_now()),
            )
            conn.commit()

    def get_chat_history(self, session_id: str, limit: int = 20) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT role, content, citations_json, created_at
                FROM chat_sessions
                WHERE session_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (session_id, limit),
            ).fetchall()
            items = [
                {
                    "role": r["role"],
                    "content": r["content"],
                    "citations": json.loads(r["citations_json"]),
                    "created_at": r["created_at"],
                }
                for r in reversed(rows)
            ]
            return items


_STORE_SINGLETON: Optional[SQLiteStore] = None
_STORE_LOCK = threading.Lock()


def get_store() -> SQLiteStore:
    global _STORE_SINGLETON
    if _STORE_SINGLETON is None:
        with _STORE_LOCK:
            if _STORE_SINGLETON is None:
                _STORE_SINGLETON = SQLiteStore()
    return _STORE_SINGLETON
