"""Workspace router: Dashboard stats, Jobs/Top-N, Batch status, JSON export, Chatbot, Resume Prep, Config."""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.chat.service import ask_resume_chatbot
from app.config import settings
from app.reasoning.llm_provider import active_model_name, is_llm_available, provider_status, resolve_provider
from app.ingestion.pipeline import ingest_file
from app.ingestion.schemas import IngestedDocument
from app.prep.analyzer import analyze_resume_for_prep
from app.scoring.tiebreaker import select_top_n
from app.storage.json_export import iter_job_export_json
from app.storage.sqlite_store import get_store

router = APIRouter()


class ChatRequest(BaseModel):
    session_id: str
    question: str
    job_id: Optional[str] = None


@router.get("/config")
def get_public_config():
    return {
        "config_version": settings.config_version,
        "weights": settings.scoring_weights.normalized(),
        "shortlist_threshold": settings.shortlist_threshold,
        "review_threshold": settings.review_threshold,
        "near_tie_delta": settings.near_tie_delta,
        "ollama_model": settings.ollama_model,
        "llm": provider_status(),
        "llm_provider": resolve_provider(),
        "llm_model": active_model_name(),
        "llm_available": is_llm_available(),
        "embedding_model": settings.embedding_model,
        "allowed_extensions": sorted(settings.allowed_extensions),
        "llm_mode": settings.llm_mode,
        "llm_mode_for_use_llm": settings.llm_mode_for_use_llm,
        "llm_top_n": settings.llm_top_n,
        "llm_modes": ["none", "hybrid_top_n", "hybrid_all", "legacy_all"],
        "ingest_process_workers": settings.ingest_process_workers,
        "batch_chunk_size": settings.batch_chunk_size,
        "max_file_bytes": settings.max_file_bytes,
    }


@router.get("/dashboard/stats")
def dashboard_stats(job_id: Optional[str] = Query(None)):
    store = get_store()
    return store.get_dashboard_stats(job_id=job_id)


@router.get("/jobs")
def list_jobs(limit: int = Query(25, ge=1, le=100)):
    store = get_store()
    return {"jobs": store.list_jobs(limit=limit)}


@router.get("/jobs/{job_id}/top-n")
def get_top_n_candidates(
    job_id: str,
    n: int = Query(1, ge=1, le=50),
    eligible_only: bool = Query(True),
):
    store = get_store()
    rows = store.get_all_scoring_rows_for_ranking(job_id)
    if not rows:
        return {"job_id": job_id, "n": n, "selected": [], "winning_margin": 0.0, "winning_reason": "No processed resumes for this job."}
    sel = select_top_n(rows, n=n, eligible_only=eligible_only)
    return {"job_id": job_id, **sel.model_dump()}


@router.get("/batches/{batch_id}")
def get_batch_progress(batch_id: str):
    store = get_store()
    info = store.get_batch_status(batch_id)
    if not info:
        raise HTTPException(status_code=404, detail="Batch not found")
    return _with_live_progress(info)


def _with_live_progress(info: dict) -> dict:
    """Add live fields (stage, current_file, files_per_sec, eta_seconds, ingested_count, llm_polish)."""
    from app.workers import progress

    live = progress.get(info["batch_id"]) or {}
    out = dict(info)
    out["stage"] = live.get("stage") or str(info.get("status", "")).lower()
    for k in ("current_file", "files_per_sec", "eta_seconds", "ingested_count", "elapsed_seconds", "llm_polish"):
        out[k] = live.get(k)
    out["done_count"] = (info.get("processed_count") or 0) + (info.get("skipped_count") or 0) + (info.get("failed_count") or 0)
    return out


@router.get("/jobs/{job_id}/progress")
def get_job_progress(job_id: str):
    """Aggregate progress over every batch of a job (e.g. 20 x 50-file uploads = 1000 resumes)."""
    store = get_store()
    batches = [_with_live_progress(b) for b in store.list_batches_for_job(job_id)]
    if not batches:
        raise HTTPException(status_code=404, detail="No batches for this job")
    total = sum(b["total_files"] or 0 for b in batches)
    processed = sum(b["processed_count"] or 0 for b in batches)
    skipped = sum(b["skipped_count"] or 0 for b in batches)
    failed = sum(b["failed_count"] or 0 for b in batches)
    running = [b for b in batches if b["status"] not in ("COMPLETED", "FAILED")]
    fps = sum((b.get("files_per_sec") or 0.0) for b in running)
    remaining = max(0, total - processed - skipped - failed)
    status = "RUNNING" if running else ("FAILED" if any(b["status"] == "FAILED" for b in batches) else "COMPLETED")
    return {
        "job_id": job_id,
        "status": status,
        "total_files": total,
        "processed_count": processed,
        "skipped_count": skipped,
        "failed_count": failed,
        "done_count": processed + skipped + failed,
        "files_per_sec": round(fps, 2),
        "eta_seconds": (round(remaining / fps, 1) if fps > 0 else None) if running else 0.0,
        "batches": batches,
    }


@router.post("/resumes/{resume_id}/explain/polish")
def polish_resume_explanation(resume_id: str, job_id: Optional[str] = Query(None), force: bool = Query(False)):
    """On-demand hybrid polish of one candidate's summary via the local LLM (llama.cpp in-process, or Ollama).
    The local evidence summary is kept as the fallback."""
    from app.workers.batch_runner import polish_explanations

    store = get_store()
    with store.connect() as conn:
        if job_id:
            row = conn.execute("SELECT job_id FROM scores WHERE resume_id = ? AND job_id = ?", (resume_id, job_id)).fetchone()
        else:
            row = conn.execute("SELECT job_id FROM scores WHERE resume_id = ? LIMIT 1", (resume_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Scored resume not found")
    jid = row["job_id"]
    with store.connect() as conn:
        jrow = conn.execute("SELECT title FROM jobs WHERE job_id = ?", (jid,)).fetchone()
    role = (jrow["title"] if jrow else None) or "the role"
    provider = resolve_provider(force_refresh=True)
    available = provider != "none"
    stats = polish_explanations(store, jid, role, [resume_id], force=force) if available else {"polished": 0}
    expl = store.get_explanation_rows(jid, [resume_id]).get(resume_id, {}).get("explanation", {})
    return {
        "resume_id": resume_id,
        "job_id": jid,
        "llm_available": available,
        "provider": provider,
        "model": active_model_name(),
        "ollama_available": available,  # legacy key (older UI builds)
        "polished": bool(stats.get("polished")),
        "explanation_source": expl.get("explanation_source") or "local",
        "summary": expl.get("summary", ""),
        "local_summary": expl.get("local_summary") or expl.get("summary", ""),
    }


@router.get("/export/json")
def export_job_json(job_id: Optional[str] = Query(None)):
    store = get_store()
    filename = f"resumes_export_{job_id or 'all'}.json"
    return StreamingResponse(
        iter_job_export_json(store, job_id=job_id),
        media_type="application/json",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.post("/chat/ask")
def chat_ask(req: ChatRequest):
    if not req.question.strip():
        raise HTTPException(status_code=400, detail="Question cannot be empty.")
    store = get_store()
    return ask_resume_chatbot(
        session_id=req.session_id,
        question=req.question,
        job_id=req.job_id,
        store=store,
    )


@router.get("/chat/history/{session_id}")
def chat_history(session_id: str, limit: int = Query(30, ge=1, le=100)):
    store = get_store()
    return {"session_id": session_id, "history": store.get_chat_history(session_id, limit=limit)}


@router.post("/prep/analyze")
async def prep_analyze(
    jd_text: str = Form(...),
    target_role: str = Form(""),
    resume_text: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
):
    """Phase 7 Resume Prep endpoint: accepts either uploaded file or pasted text + target JD."""
    if not jd_text.strip():
        raise HTTPException(status_code=400, detail="Target job description is required.")

    if file is not None and file.filename:
        ext = Path(file.filename).suffix.lower()
        if ext not in settings.allowed_extensions:
            raise HTTPException(status_code=400, detail=f"Unsupported file format '{ext}'.")
        content = await file.read()
        if not content:
            raise HTTPException(status_code=400, detail="Uploaded file is empty.")

        with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
            tmp.write(content)
            tmp_path = tmp.name
        try:
            ingested = ingest_file(tmp_path)
            ingested.filename = file.filename
        finally:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    elif resume_text and resume_text.strip():
        clean = resume_text.strip()
        ingested = IngestedDocument(
            file_path="pasted_resume.txt",
            filename="pasted_resume.txt",
            file_type="pdf",
            content_hash=hashlib.sha256(clean.encode("utf-8")).hexdigest(),
            extraction_method="text",
            page_count=1,
            raw_text=clean,
            cleaned_text=clean,
        )
    else:
        raise HTTPException(status_code=400, detail="Provide either a resume file or resume_text.")

    return analyze_resume_for_prep(ingested=ingested, jd_text=jd_text, target_role=target_role)
