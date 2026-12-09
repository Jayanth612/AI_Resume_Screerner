"""FastAPI application entry point (preserved framework and /api prefix)."""

from __future__ import annotations

import threading
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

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

# Local SQLite / personal MySQL: auto-create ORM tables on first run (no-op for the shared DB)
try:
    from app.database import ensure_schema
    ensure_schema()
except Exception as exc:  # never block startup on the optional ORM DB
    logger.warning("ORM schema init skipped: %s", exc)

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

# Compress JSON / JS / CSS responses (the frontend bundle is ~700 KB uncompressed).
app.add_middleware(GZipMiddleware, minimum_size=1024)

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


@app.on_event("shutdown")
def _shutdown_workers():
    """Stop the persistent ingest process pool cleanly."""
    try:
        from app.workers.ingest_task import reset_process_pool

        reset_process_pool()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Serve the built frontend (frontend/dist) from the same port.
# /api/*, /docs, /redoc and /openapi.json are registered first, so they always win.
# ---------------------------------------------------------------------------
import os
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

_BACKEND_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIST = Path(os.getenv("FRONTEND_DIST", str(_BACKEND_DIR.parent / "frontend" / "dist"))).resolve()
_INDEX_HTML = FRONTEND_DIST / "index.html"

class _ImmutableStaticFiles(StaticFiles):
    """Vite emits content-hashed filenames under /assets, so they can be cached for a year."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


_NO_CACHE = {"Cache-Control": "no-cache"}  # index.html must always be revalidated so new builds are picked up

if _INDEX_HTML.is_file():
    if (FRONTEND_DIST / "assets").is_dir():
        app.mount("/assets", _ImmutableStaticFiles(directory=str(FRONTEND_DIST / "assets")), name="frontend-assets")

    @app.get("/", include_in_schema=False)
    def _frontend_index():
        return FileResponse(str(_INDEX_HTML), headers=_NO_CACHE)

    @app.get("/{full_path:path}", include_in_schema=False)
    def _frontend_spa(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = (FRONTEND_DIST / full_path).resolve()
        if candidate.is_file() and FRONTEND_DIST in candidate.parents:
            return FileResponse(str(candidate))
        return FileResponse(str(_INDEX_HTML), headers=_NO_CACHE)  # SPA fallback for client-side routes

    logger.info("Serving frontend from %s", FRONTEND_DIST)
else:
    logger.warning(
        "Frontend build not found at %s (run `npm run build` in frontend/ or set FRONTEND_DIST). "
        "API is still available under /api.",
        FRONTEND_DIST,
    )


def run() -> None:
    """Start the server programmatically: HOST (default 0.0.0.0), PORT (8000), RELOAD (false), LOG_LEVEL (info)."""
    import uvicorn

    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8000"))
    reload = os.getenv("RELOAD", "false").strip().lower() in ("1", "true", "yes", "on")
    logger.info("Starting server on http://%s:%d (reload=%s)", "localhost" if host in ("0.0.0.0", "::") else host, port, reload)
    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        reload=reload,
        reload_dirs=[str(_BACKEND_DIR / "app")] if reload else None,
        log_level=os.getenv("LOG_LEVEL", "info").lower(),
    )


if __name__ == "__main__":
    run()