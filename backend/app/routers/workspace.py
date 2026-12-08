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
        "embedding_model": settings.embedding_model,
        "allowed_extensions": sorted(settings.allowed_extensions),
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
    return info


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
