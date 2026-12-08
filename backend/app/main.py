from fastapi import FastAPI
from app.database import engine, Base

from app.routers.upload import router as upload_router
from app.routers.status import router as status_router
from app.routers.results import router as results_router
from app.routers.jd import router as jd_router
from fastapi.middleware.cors import CORSMiddleware
import threading

Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="AI Resume Screening System",
    version="1.0"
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


@app.on_event("startup")
def prewarm_models():
    """
    Load spaCy and SentenceTransformer in a background thread at startup.
    This means the first upload request is fast instead of waiting 60-90s
    for models to load on demand.
    """
    def _load():
        try:
            from app.core.nlp_manager import NLPManager
            print("[Startup] Pre-warming NLP models...")
            NLPManager.prewarm()
            print("[Startup] Models ready.")
        except Exception as e:
            print(f"[Startup] Model pre-warm failed: {e}")

    threading.Thread(target=_load, daemon=True).start()
