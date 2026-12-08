"""Status & paginated candidate listing router backed by SQLite WAL."""

from __future__ import annotations

from typing import Optional
from fastapi import APIRouter, HTTPException, Query

from app.storage.sqlite_store import get_store

router = APIRouter()


@router.get("/resumes")
def get_all_resumes(
    job_id: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    decision: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    sort_by: str = Query("rank"),
):
    """Paginated resume list (never loads entire 100k table into memory)."""
    store = get_store()
    data = store.list_candidates_paginated(
        job_id=job_id,
        page=page,
        page_size=page_size,
        decision=decision,
        search=search,
        sort_by=sort_by,
    )
    return {
        "resumes": data["items"],
        "total": data["total"],
        "page": data["page"],
        "page_size": data["page_size"],
        "total_pages": data["total_pages"],
    }


@router.get("/resumes/status/{resume_id}")
def get_resume_status(resume_id: str):
    store = get_store()
    detail = store.get_candidate_detail(resume_id)
    if not detail:
        raise HTTPException(status_code=404, detail="Resume not found")

    return {
        "resume_id": detail["resume_id"],
        "job_id": detail["job_id"],
        "jd_hash": detail["job_id"],
        "candidate_name": detail["candidate_name"],
        "filename": detail["filename"],
        "status": detail["status"],
        "final_score": detail["final_score"],
        "percentile": detail["percentile"],
        "decision": detail["decision"],
        "passed_hard_filters": detail["passed_hard_filters"],
        "knockout_reasons": detail["knockout_reasons"],
        "extraction": detail["extraction"],
        "tie_break": detail["tie_break"],
        "error_message": detail["error_message"],
        "extracted_text": detail["extracted_text"],
    }
