"""Upload & batch analysis router (preserves extensions, supports PDF/DOCX/images, SQLite WAL)."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, File, Form, UploadFile

from app.config import settings
from app.core.logging_config import get_logger
from app.features.jd_analyzer import JobRequirements, analyze_job_description
from app.storage.sqlite_store import get_store
from app.workers.batch_runner import VALID_LLM_MODES, process_batch_resumable, resolve_llm_mode

logger = get_logger(__name__)
router = APIRouter()
_batch_executor = ThreadPoolExecutor(max_workers=max(1, settings.batch_concurrency))


def _allowed(filename: str) -> bool:
    return Path(filename).suffix.lower() in settings.allowed_extensions


def _run_batch_job(
    batch_id: str,
    items: list,
    jd: JobRequirements,
    allow_llm: bool,
    llm_mode: Optional[str] = None,
    llm_top_n: Optional[int] = None,
) -> None:
    try:
        process_batch_resumable(
            batch_id=batch_id,
            items=items,
            jd=jd,
            allow_llm_explain=allow_llm,
            llm_mode=llm_mode,
            llm_top_n=llm_top_n,
        )
    except Exception as exc:
        logger.exception("Batch job %s failed: %s", batch_id, exc)
        store = get_store()
        store.create_or_update_batch(
            batch_id=batch_id,
            job_id=jd.jd_hash,
            total_files=len(items),
            status="FAILED",
            failures=[{"resume_id": "-", "filename": "-", "reason": str(exc)}],
            finished=True,
        )


@router.post("/analyze")
async def analyze_resumes(
    files: List[UploadFile] = File(...),
    jd_text: str = Form(...),
    job_title: str = Form(""),
    weights_json: Optional[str] = Form(None),
    allow_missing_must_have: int = Form(0),
    use_llm: bool = Form(True),
    llm_mode: Optional[str] = Form(None),
    llm_top_n: Optional[int] = Form(None),
):
    """
    Upload a batch of resumes (PDF, DOCX, JPG/PNG/WEBP/TIFF) and analyze against a JD.
    Returns immediately with a batch_id; poll GET /api/batches/{batch_id} for progress.

    llm_mode (optional): none | hybrid_top_n | hybrid_all | legacy_all. If omitted, the legacy
    use_llm flag maps to LLM_MODE_FOR_USE_LLM (default hybrid_top_n) when true and to none when false.
    """
    settings.ensure_dirs()
    store = get_store()

    weight_overrides = {}
    if weights_json:
        try:
            weight_overrides = json.loads(weights_json)
        except json.JSONDecodeError:
            weight_overrides = {}

    jd = analyze_job_description(
        jd_text=jd_text,
        title=job_title,
        weight_overrides=weight_overrides,
        allow_missing_must_have=allow_missing_must_have,
    )
    effective_mode = resolve_llm_mode(llm_mode, use_llm)
    top_n = llm_top_n if (llm_top_n and llm_top_n > 0) else settings.llm_top_n

    batch_id = f"BATCH_{uuid.uuid4().hex[:10].upper()}"
    results: list = []
    batch_items = []

    # Pass 1: read + validate + hash (results keep the upload order)
    accepted = []  # (result_index, orig_name, content, c_hash)
    for file in files:
        orig_name = file.filename or "resume"
        if not _allowed(orig_name):
            results.append(
                {
                    "filename": orig_name,
                    "status": "REJECTED",
                    "reason": f"Unsupported file type. Allowed: {sorted(settings.allowed_extensions)}",
                }
            )
            continue

        try:
            content = await file.read()
        except Exception as exc:
            results.append({"filename": orig_name, "status": "REJECTED", "reason": f"Unreadable file: {exc}"})
            continue

        if not content:
            results.append({"filename": orig_name, "status": "REJECTED", "reason": "Empty file"})
            continue
        if len(content) > settings.max_file_bytes:
            results.append(
                {
                    "filename": orig_name,
                    "status": "REJECTED",
                    "reason": f"File too large ({len(content)/1024/1024:.1f} MB)",
                }
            )
            continue

        c_hash = hashlib.sha256(content).hexdigest()
        results.append(None)  # placeholder
        accepted.append((len(results) - 1, orig_name, content, c_hash))

    # One query for all duplicates of this request
    existing = store.find_existing_processed_many(jd.jd_hash, [a[3] for a in accepted], settings.config_version)

    new_rows = []
    for idx, orig_name, content, c_hash in accepted:
        existing_id = existing.get(c_hash)
        if existing_id:
            results[idx] = {
                "resume_id": existing_id,
                "jd_hash": jd.jd_hash,
                "job_id": jd.jd_hash,
                "filename": orig_name,
                "status": "PROCESSED",
                "skipped_duplicate": True,
            }
            continue

        resume_id = f"RES_{uuid.uuid4().hex[:8].upper()}"
        ext = Path(orig_name).suffix.lower()
        file_path = str(settings.upload_dir / f"{resume_id}{ext}")
        try:
            with open(file_path, "wb") as f:
                f.write(content)
        except Exception as exc:
            results[idx] = {"filename": orig_name, "status": "ERROR", "reason": f"Could not save file: {exc}"}
            continue

        new_rows.append((resume_id, jd.jd_hash, c_hash, orig_name, file_path))
        batch_items.append((resume_id, file_path, orig_name))
        results[idx] = {
            "resume_id": resume_id,
            "jd_hash": jd.jd_hash,
            "job_id": jd.jd_hash,
            "filename": orig_name,
            "status": "PROCESSING",
        }

    store.save_candidates_processing_many(new_rows)  # one transaction instead of one per file

    if batch_items:
        store.create_or_update_batch(batch_id=batch_id, job_id=jd.jd_hash, total_files=len(batch_items), status="QUEUED")
        _batch_executor.submit(_run_batch_job, batch_id, batch_items, jd, use_llm, effective_mode, top_n)

    return {
        "message": "Processing started" if batch_items else "All files already cached or rejected",
        "batch_id": batch_id,
        "job_id": jd.jd_hash,
        "jd_hash": jd.jd_hash,
        "job_requirements": jd.model_dump(),
        "resumes": results,
        "llm_mode": effective_mode,
        "llm_top_n": top_n,
        "accepted_count": len(batch_items),
    }


@router.post("/resumes/upload")
async def upload_resumes(files: List[UploadFile] = File(...)):
    """Backward-compatible upload endpoint using active or generic JD."""
    from app.routers.jd import ACTIVE_JD

    jd_text = ACTIVE_JD.get("text") or "General Software Engineering Role"
    resp = await analyze_resumes(
        files=files,
        jd_text=jd_text,
        job_title="",
        weights_json=None,
        allow_missing_must_have=0,
        use_llm=True,
        llm_mode=None,
        llm_top_n=None,
    )
    return {"message": "UPLOAD_COMPLETE", "results": resp["resumes"], "batch_id": resp["batch_id"]}