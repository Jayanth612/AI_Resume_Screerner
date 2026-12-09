"""Lightweight ingestion+parsing task and a persistent process pool.

Kept in its own module so spawned worker processes import only the ingestion/parsing code
(no torch / sentence-transformers / sklearn). The pool is created once and reused across
batches, so Windows process-spawn cost is paid only on the first batch.
"""

from __future__ import annotations

import os
import threading
from concurrent.futures import ProcessPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

_POOL: Optional[ProcessPoolExecutor] = None
_POOL_LOCK = threading.Lock()


def ingest_and_parse(args: Tuple[str, str, List[str]]) -> Dict[str, Any]:
    """Ingest and parse one resume. Same behaviour as batch_runner._ingest_and_parse_task."""
    from app.ingestion.pipeline import ingest_file
    from app.parsing.entity_extractor import parse_resume_document

    resume_id, file_path, extra_skills = args
    try:
        ingested = ingest_file(file_path)
        parsed = parse_resume_document(ingested, resume_id=resume_id, extra_skills=extra_skills)
        return {"ok": True, "resume_id": resume_id, "file_path": file_path, "parsed": parsed}
    except Exception as exc:
        # Full traceback to the server log for diagnosis; the UI only gets the short message.
        from app.core.logging_config import get_logger

        get_logger(__name__).exception(
            "Ingest/parse failed for %s: %s", os.path.basename(file_path), exc
        )
        return {
            "ok": False,
            "resume_id": resume_id,
            "file_path": file_path,
            "filename": os.path.basename(file_path),
            "error": str(exc),
        }


def _worker_init() -> None:
    # Warm imports once per worker process.
    import app.ingestion.pipeline  # noqa: F401
    import app.parsing.entity_extractor  # noqa: F401


def get_process_pool(workers: int) -> Optional[ProcessPoolExecutor]:
    """Return the shared process pool (created lazily), or None if workers <= 0."""
    global _POOL
    if workers <= 0:
        return None
    with _POOL_LOCK:
        if _POOL is None:
            _POOL = ProcessPoolExecutor(max_workers=workers, initializer=_worker_init)
        return _POOL


def reset_process_pool() -> None:
    """Drop a broken pool so the next batch creates a fresh one."""
    global _POOL
    with _POOL_LOCK:
        if _POOL is not None:
            try:
                _POOL.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
        _POOL = None