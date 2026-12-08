"""FastAPI application entry point (preserved framework and /api prefix)."""

from __future__ import annotations

import threading
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.logging_config import configure_logging, get_logger
from app.routers.jd import router as jd_router
from app.routers.results import router as results_router
from app.routers.status import router as status_router
from app.routers.upload import router as upload_router
from app.routers.workspace import router as workspace_router
from app.storage.sqlite_store import get_store

configure_logging()
logger = get_logger(__name__)

# Ensure SQLite WAL schema is initialized on startup
get_store()

app = FastAPI(
    title="AI Resume Screening System",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(upload_router, prefix="/api")
app.include_router(status_router, prefix="/api")
app.include_router(results_router, prefix="/api")
app.include_router(jd_router, prefix="/api")
app.include_router(workspace_router, prefix="/api")


@app.on_event("startup")
def prewarm_models():
    """Pre-warm optional local NLP/embedding models in background without blocking startup."""
    def _load():
        try:
            from app.core.nlp_manager import NLPManager
            logger.info("Pre-warming local NLP models in background...")
            NLPManager.prewarm()
            logger.info("Local NLP model pre-warm finished.")
        except Exception as exc:
            logger.warning("Model pre-warm failed: %s", exc)

    threading.Thread(target=_load, daemon=True).start()
