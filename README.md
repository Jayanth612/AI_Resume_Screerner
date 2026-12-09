# AI Resume Screener

Screens and ranks resumes against a job description — fast, explainable and fully local. Upload hundreds or thousands of resumes (PDF, DOCX, scanned images), paste or pick a job description, and get a ranked list where every candidate has a score, a decision (shortlisted / review / rejected / filtered out) and an evidence-based explanation. Nothing leaves the machine: OCR, NLP, embeddings and the optional language model all run locally.

| | |
|---|---|
| Backend setup, `.env`, database, local model | [backend/README.md](backend/README.md) |
| Frontend setup and build | [frontend/README.md](frontend/README.md) |
| Bulk upload API | [backend/BULK_PROCESSING_API.md](backend/BULK_PROCESSING_API.md) |
| Project report and IEEE paper | [documentation/](documentation/) |

## What it does

* Reads text PDFs, DOCX and scanned/image resumes (OCR when a page has no text).
* Analyses the job description into must-have and preferred requirements, experience and education needs.
* Scores each resume on required-skill coverage, preferred skills, skill *evidence* (used in a role/project vs merely listed), relevant recent experience, semantic similarity, education, achievements, writing quality and ATS completeness.
* Applies hard filters (a missing must-have means "filtered out"), then thresholds: score ≥ 65 shortlisted, 45-65 review, below 45 rejected (configurable).
* Explains every decision from evidence found in the resume — quotes, employers, years, matched and missing requirements.
* Ranks candidates with transparent tie-breaking, compares candidates side by side, exports results, and shows a per-stage processing trace.
* Chatbot over the screened candidates ("who has Redis experience?", "why was X rejected?") with cited candidates.
* Resume Prep: what-if analysis showing how a resume would score if a gap were fixed.
* Optional small local LLM (llama.cpp, Qwen2.5-1.5B) polishes the wording of the top candidates' summaries without changing facts, scores or decisions.

## How it works

```mermaid
flowchart LR
  U[Upload resumes + job description] --> I[Ingestion<br/>PyMuPDF / pdfplumber / pdftotext,<br/>Tesseract OCR for scans]
  I --> P[Parsing<br/>sections, entities, dates,<br/>skills taxonomy - spaCy]
  JD[JD analyzer<br/>requirements, weights] --> S
  P --> E[Embeddings<br/>MiniLM sentence vectors]
  E --> S[Scoring + hard filters]
  P --> S
  S --> D[Decision<br/>SHORTLIST / REVIEW / REJECT / FILTERED]
  D --> X[Local evidence explainer]
  X --> R[Ranking + tie-breaks]
  R --> DB[(SQLite store)]
  R -. optional, background .-> L[Local LLM polish<br/>llama.cpp or Ollama]
  L --> DB
  DB --> API[FastAPI /api]
  API --> UI[React UI]
  DB --> C[Chatbot<br/>SQL + RAG answers]
  C --> API
```

1. **Upload** — the UI sends files in chunks of 50; the API returns a batch id immediately and processes in the background. Progress (stage, files/second, ETA) is polled live.
2. **Extraction / OCR** — a persistent process pool extracts text in parallel; pages without a text layer go through Tesseract.
3. **Parsing** — sections (experience, education, skills ...), employers, titles, dates, degrees and skills are extracted and normalised.
4. **Embeddings** — resume and requirement sentences are embedded with `all-MiniLM-L6-v2` for semantic matching.
5. **Scoring and filters** — weighted sub-scores combine into a 0-100 score; hard filters and the `SHORTLIST_THRESHOLD` / `REVIEW_THRESHOLD` decide the status.
6. **Local evidence explanations** — deterministic, generated for every resume with no LLM, so large batches stay fast.
7. **Optional LLM polish** — with `LLM_MODE=hybrid_top_n` only the top N ranked candidates are polished after the batch finishes, in the background; results are never blocked on it. Polish is validated against the evidence and falls back to the local text.
8. **Ranking and chat** — candidates are ranked per job; the chatbot answers from SQL and retrieved resume passages and cites them.

## Tech stack

| Layer | Used |
|---|---|
| API | Python, FastAPI, Uvicorn, Pydantic |
| Extraction / OCR | PyMuPDF, pdfplumber, Poppler (pdftotext, pdf2image), Tesseract, OpenCV, python-docx |
| NLP | spaCy (`en_core_web_sm`), sentence-transformers (`all-MiniLM-L6-v2`), scikit-learn, NumPy |
| Local LLM (optional) | llama-cpp-python + Qwen2.5-1.5B-Instruct Q4_K_M (CPU), or Ollama |
| Storage | SQLite (WAL, FTS5 search) for results; SQLAlchemy with SQLite or MySQL for the app DB |
| Frontend | React 19, Vite, Axios, jsPDF |

## Folder layout

```
backend/        FastAPI service, pipeline, scoring, explainers, chatbot, tests   (backend/README.md)
frontend/       React + Vite UI; the built dist/ is served by the backend       (frontend/README.md)
documentation/  project report and IEEE paper drafts, plus the script that builds the IEEE .docx
  FINAL_PROJECT_DOCUMENTATION.md   full project report
  ieee/          IEEE_PAPER_DRAFT.md, IEEE_PAPER_DRAFT.docx, IEEE_PAPER_DRAFT_IEEE.docx
  scripts/       generate_ieee_docx.py  (builds ieee/IEEE_PAPER_DRAFT_IEEE.docx from ieee/IEEE_PAPER_DRAFT.md)
  requirements-docs.txt   extra pip packages for the doc scripts (python-docx; already in backend requirements)
Dataset/        sample resumes for testing (git-ignored)
README.md       this file
```

## Quick start

```powershell
# 1. backend
cd backend
python -m venv venv; venv\Scripts\activate
pip install -r requirements.txt
python -m spacy download en_core_web_sm
copy .env.example .env                 # set TESSERACT_CMD / POPPLER_PATH on Windows
# optional local model
pip install -r requirements-llm.txt; python scripts\download_model.py

# 2. frontend
cd ..\frontend; npm install; npm run build

# 3. run
cd ..\backend; python main.py          # open http://localhost:8000
```

Prerequisites (Python 3.12+, Node 18+, Poppler, Tesseract) and all settings are explained in the [backend](backend/README.md) and [frontend](frontend/README.md) READMEs.

## Privacy

Resumes, scores and explanations stay in the local SQLite file and the folders under `backend/`. The only network access is the one-time download of the NLP/LLM models. The shared team database is never touched unless you explicitly set `DB_MODE=shared`.
