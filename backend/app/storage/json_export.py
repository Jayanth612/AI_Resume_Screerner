"""Streaming JSON export alternative to SQLite."""

from __future__ import annotations

import json
from typing import Any, Dict, Iterator, Optional

from app.storage.sqlite_store import SQLiteStore


def iter_job_export_json(store: SQLiteStore, job_id: Optional[str] = None) -> Iterator[str]:
    """
    Stream a full JSON export of job metadata, candidate scores, tiebreaks, and traces
    in chunks so 100k+ resumes never exhaust memory.
    """
    job_meta = store.get_job(job_id) if job_id else None
    yield "{\n"
    yield f'  "job": {json.dumps(job_meta, ensure_ascii=False)},\n'
    yield '  "candidates": [\n'

    page = 1
    first = True
    while True:
        batch = store.list_candidates_paginated(job_id=job_id, page=page, page_size=100, sort_by="rank")
        items = batch["items"]
        if not items:
            break
        for item in items:
            detail = store.get_candidate_detail(item["resume_id"])
            record: Dict[str, Any] = detail or item
            prefix = "    " if first else ",\n    "
            first = False
            yield prefix + json.dumps(record, ensure_ascii=False)
        if page >= batch["total_pages"]:
            break
        page += 1

    yield "\n  ]\n}\n"
