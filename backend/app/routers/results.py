"""Results, detailed traces, file serving, and deletion router backed by SQLite WAL."""

from __future__ import annotations

import mimetypes
import os
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.config import settings
from app.storage.sqlite_store import get_store

router = APIRouter()


@router.get("/resumes/results/{resume_id}")
def get_resume_results(resume_id: str):
    store = get_store()
    detail = store.get_candidate_detail(resume_id)
    if not detail:
        raise HTTPException(status_code=404, detail="Resume not found")
    return detail


@router.delete("/resumes/{resume_id}")
def delete_resume(resume_id: str):
    store = get_store()
    detail = store.get_candidate_detail(resume_id)
    if not detail:
        raise HTTPException(status_code=404, detail="Resume not found")

    fp = detail.get("file_path")
    store.delete_resume(resume_id)
    if fp and os.path.exists(fp):
        try:
            os.remove(fp)
        except OSError:
            pass
    return {"message": "Resume deleted successfully"}


@router.delete("/resumes")
def delete_all_resumes():
    store = get_store()
    store.delete_all_resumes()
    return {"message": "All resumes deleted successfully"}


@router.get("/resumes/file/{resume_id}")
def get_resume_file(resume_id: str):
    """Serve the original uploaded file (PDF, DOCX, or image) with accurate media type."""
    store = get_store()
    detail = store.get_candidate_detail(resume_id)
    file_path = detail.get("file_path") if detail else None

    if not file_path or not os.path.exists(file_path):
        # Fallback search in configured upload_dir
        if settings.upload_dir.exists():
            for p in settings.upload_dir.iterdir():
                if p.name.startswith(resume_id):
                    file_path = str(p)
                    break

    if not file_path or not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="Resume file not found")

    media_type, _ = mimetypes.guess_type(file_path)
    return FileResponse(
        file_path,
        media_type=media_type or "application/octet-stream",
        headers={"Content-Disposition": f"inline; filename={os.path.basename(file_path)}"},
    )
