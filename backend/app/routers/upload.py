"""
Upload router.

/api/analyze   — batch upload with a JD (the main endpoint)
/api/resumes/upload — batch upload without a JD

Performance design:
- All files in one request are dispatched as a SINGLE batch job to the
  thread pool, not N individual jobs.  The batch job uses nlp.pipe() so
  spaCy parses all resumes together (amortised cost).
- JD processing is cached by MD5 hash — computed once, reused for every
  resume in the batch and for future requests with the same JD.
- Worker count is set to 1 large batch worker + enough small workers for
  concurrent requests.  Spinning up N workers for N resumes actually
  thrashes the shared spaCy/transformer models via GIL contention.
"""

from fastapi import APIRouter, UploadFile, File, Depends, Form
from typing import List
import uuid
import os
import hashlib
import threading

from sqlalchemy.orm import Session
from app.database import get_db
from app.models.resume import Resume
from concurrent.futures import ThreadPoolExecutor
import multiprocessing

# One executor for batch jobs.
# Running many concurrent batches doesn't help because spaCy/torch are GIL-bound;
# keep it small to avoid memory pressure and GIL thrashing.
_batch_executor = ThreadPoolExecutor(max_workers=4)

# JD cache — keyed by MD5 of JD text
_jd_cache: dict  = {}
_jd_lock         = threading.Lock()

router          = APIRouter()
ALLOWED_EXT     = {".pdf", ".docx"}
UPLOAD_DIR      = "uploads"
MAX_FILE_BYTES  = 10 * 1024 * 1024  # 10 MB

os.makedirs(UPLOAD_DIR, exist_ok=True)


def _allowed(filename: str) -> bool:
    return any(filename.lower().endswith(ext) for ext in ALLOWED_EXT)


def get_or_compute_jd(jd_text: str) -> dict:
    """Return cached JD data, or compute and cache it."""
    key = hashlib.md5(jd_text.encode()).hexdigest()[:16]
    with _jd_lock:
        if key in _jd_cache:
            return _jd_cache[key]

    # Compute outside lock — this calls nlp() + model.encode() once
    from app.pipeline.jd_intelligence import jd_stage
    jd_data = jd_stage(jd_text)

    with _jd_lock:
        _jd_cache[key] = jd_data
        # Keep at most 20 JDs in memory
        if len(_jd_cache) > 20:
            oldest = next(iter(_jd_cache))
            del _jd_cache[oldest]
    return jd_data


# ---------------------------------------------------------------------------
# /api/analyze  — primary endpoint used by the frontend
# ---------------------------------------------------------------------------

@router.post("/analyze")
async def analyze_resumes(
    files:   List[UploadFile] = File(...),
    jd_text: str              = Form(...),
    db:      Session          = Depends(get_db),
):
    results       = []
    batch_items   = []            # (resume_id, file_path) for the batch worker
    jd_hash       = hashlib.md5(jd_text.encode()).hexdigest()[:16]

    # --- save files & create DB rows (async I/O, fast) ---
    for file in files:
        if not file.filename or not _allowed(file.filename):
            results.append({"filename": file.filename, "status": "REJECTED", "reason": "Unsupported file type"})
            continue

        try:
            content = await file.read()
        except Exception:
            results.append({"filename": file.filename, "status": "REJECTED", "reason": "Unreadable file"})
            continue

        if not content:
            results.append({"filename": file.filename, "status": "REJECTED", "reason": "Empty file"})
            continue
        if len(content) > MAX_FILE_BYTES:
            results.append({"filename": file.filename, "status": "REJECTED",
                             "reason": f"File too large ({len(content)/1024/1024:.1f} MB, max 10 MB)"})
            continue

        resume_id = f"RES_{uuid.uuid4().hex[:8].upper()}"
        file_path = os.path.join(UPLOAD_DIR, f"{resume_id}.pdf")

        try:
            with open(file_path, "wb") as f:
                f.write(content)
        except Exception:
            results.append({"filename": file.filename, "status": "ERROR", "reason": "Could not save file"})
            continue

        try:
            resume = Resume(
                resume_id=resume_id,
                jd_hash=jd_hash,
                status="PROCESSING",
            )
            db.add(resume)
            db.commit()
        except Exception:
            db.rollback()
            results.append({"filename": file.filename, "status": "ERROR", "reason": "Database error"})
            continue

        batch_items.append((resume_id, file_path))
        results.append({"resume_id": resume_id, "jd_hash": jd_hash, "status": "PROCESSING"})

    # --- dispatch the whole batch as ONE job ---
    if batch_items:
        _batch_executor.submit(_run_batch_with_jd, batch_items, jd_text)

    return {"message": "Processing started", "resumes": results}


def _run_batch_with_jd(items: list, jd_text: str):
    """Thread-pool target: compute JD (cached), then process all resumes."""
    try:
        jd_data = get_or_compute_jd(jd_text)
        from app.workers.resume_worker import process_batch
        process_batch(items, jd_data)
    except Exception as e:
        import traceback
        traceback.print_exc()
        # Mark all as error
        from app.database import SessionLocal
        db = SessionLocal()
        try:
            for resume_id, _ in items:
                r = db.query(Resume).filter(Resume.resume_id == resume_id).first()
                if r and r.status == "PROCESSING":
                    r.status = "ERROR"
                    r.error_message = str(e)
            db.commit()
        finally:
            db.close()


# ---------------------------------------------------------------------------
# /api/resumes/upload  — upload without JD
# ---------------------------------------------------------------------------

@router.post("/resumes/upload")
async def upload_resumes(
    files: List[UploadFile] = File(...),
    db:    Session          = Depends(get_db),
):
    responses   = []
    batch_items = []

    for file in files:
        if not file.filename or not _allowed(file.filename):
            responses.append({"filename": file.filename, "status": "REJECTED", "reason": "Unsupported file type"})
            continue

        try:
            content = await file.read()
            file.file.seek(0)
        except Exception:
            responses.append({"filename": file.filename, "status": "REJECTED", "reason": "Corrupt or unreadable file"})
            continue

        if not content:
            responses.append({"filename": file.filename, "status": "REJECTED", "reason": "Empty file"})
            continue
        if len(content) > MAX_FILE_BYTES:
            responses.append({"filename": file.filename, "status": "REJECTED",
                               "reason": f"File too large ({len(content)/1024/1024:.1f} MB)"})
            continue

        resume_id = f"RES_{uuid.uuid4().hex[:8].upper()}"
        file_path = os.path.join(UPLOAD_DIR, f"{resume_id}_{file.filename}")

        try:
            with open(file_path, "wb") as f:
                f.write(content)
        except Exception:
            responses.append({"filename": file.filename, "status": "REJECTED", "reason": "Could not save file"})
            continue

        try:
            resume = Resume(resume_id=resume_id, status="PROCESSING")
            db.add(resume)
            db.commit()
            db.refresh(resume)
        except Exception:
            db.rollback()
            responses.append({"filename": file.filename, "status": "ERROR", "reason": "Database error"})
            continue

        batch_items.append((resume_id, file_path))
        responses.append({"resume_id": resume_id, "status": "ACCEPTED"})

    if batch_items:
        _batch_executor.submit(_run_batch_no_jd, batch_items)

    return {"message": "UPLOAD_COMPLETE", "results": responses}


def _run_batch_no_jd(items: list):
    try:
        from app.workers.resume_worker import process_batch
        process_batch(items, jd_data={})
    except Exception:
        import traceback
        traceback.print_exc()
