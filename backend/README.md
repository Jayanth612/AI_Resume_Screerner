# Backend — AI Resume Screener

FastAPI service that ingests resumes (PDF / DOCX / scanned images), parses and scores them against a job description, explains every decision with evidence, ranks candidates, and serves the built React UI from `/`.

> Overview of the whole application: [../README.md](../README.md) · Frontend setup: [../frontend/README.md](../frontend/README.md) · Bulk-upload API: [BULK_PROCESSING_API.md](BULK_PROCESSING_API.md)

---

## 1. Prerequisites

| Tool | Version | Notes |
|---|---|---|
| Python | 3.12+ (tested on 3.13) | |
| Poppler | any recent | needed to rasterise scanned PDFs for OCR |
| Tesseract OCR | 5.x | OCR for scanned resumes |
| Node.js | 18+ (tested on 24) | only to build the UI, see the frontend README |
| Docker | optional | only for the optional own-MySQL database |

**Windows paths used on this machine** (both installed per-user, no admin needed):

```
TESSERACT_CMD=C:\Users\<you>\AppData\Local\Programs\Tesseract-OCR\tesseract.exe
POPPLER_PATH=C:\Users\<you>\AppData\Local\Programs\poppler\poppler-26.09.0\Library\bin
```

They are `%LOCALAPPDATA%\Programs\Tesseract-OCR` and `%LOCALAPPDATA%\Programs\poppler\poppler-26.09.0\Library\bin`. Put them in `backend/.env` (see section 6). If both are on `PATH` the variables can stay empty.
On Linux/macOS: `apt install tesseract-ocr poppler-utils` / `brew install tesseract poppler`.

## 2. Install

```powershell
cd backend
python -m venv venv
venv\Scripts\activate                      # Linux/macOS: source venv/bin/activate
pip install -r requirements.txt
python -m spacy download en_core_web_sm    # spaCy English model (SPACY_MODEL in .env)
copy .env.example .env                     # then edit .env (section 6)
```

The sentence-embedding model (`all-MiniLM-L6-v2`) downloads automatically on first use and is cached by Hugging Face.

## 3. Local language model (optional, no Ollama needed)

Scores, decisions and the evidence-based explanations are produced **without any LLM** (`app/reasoning/evidence_explainer.py`). A small local model can optionally *polish* the wording of the summary and answer chatbot questions. It never sees the raw resume, never changes a score or decision, and every polished text is validated (numbers and vocabulary must come from the evidence; the decision, main gaps and a quoted evidence line are always kept). If the model is missing, slow or returns something unusable, the local text is kept.

### Option A — in-process llama.cpp (recommended; default)

```powershell
pip install -r requirements-llm.txt            # prebuilt CPU wheel, no compiler needed
python scripts\download_model.py               # Qwen2.5-1.5B-Instruct Q4_K_M, ~1.1 GB -> backend\models\
```

* **Why Qwen2.5-1.5B-Instruct (Q4_K_M)?** Official Qwen GGUF, strong instruction-following and JSON output for its size, ~1.1 GB, runs on CPU only.
* **Higher quality:** `python scripts\download_model.py --model 3b` (Qwen2.5-3B-Instruct Q4_K_M, ~2.1 GB, roughly 2x slower), then set `LLM_MODEL_PATH=models/qwen2.5-3b-instruct-q4_k_m.gguf`.
* The model is loaded lazily on first use (a few seconds), kept in memory as a singleton, and used one generation at a time. Output is grammar-constrained JSON, bounded by `LLM_MAX_TOKENS`, with a wall-clock limit `LLM_TIMEOUT_SECONDS`. No "thinking" output.
* `llama-cpp-python` is pinned to **0.3.19** on purpose: the 0.3.38 prebuilt wheel crashes at load (illegal instruction) on Intel CPUs without AVX-512 such as the i5-10500H.
* Needs roughly 1.5-2 GB free RAM while loaded.

### Option B — Ollama (optional)

Install Ollama from <https://ollama.com>, then `ollama pull llama3.2:3b` (or set `OLLAMA_MODEL`). Leave the GGUF out or set `LLM_PROVIDER=ollama`. Ollama is called with `think:false`, JSON format and a timeout.

### Provider selection

`LLM_PROVIDER=auto` (default): llama.cpp if the GGUF file exists and `llama_cpp` imports, else Ollama if reachable, else none. Force with `llamacpp`, `ollama` or `none`.
`GET /api/config` reports `llm_provider`, `llm_model`, `llm_available` and a detailed `llm` block.

### LLM modes (what gets polished)

| `LLM_MODE` | Behaviour |
|---|---|
| `none` (default) | Local explanations only. Batch speed is unchanged. |
| `hybrid_top_n` | After the batch is ranked, a background thread polishes the job's top `LLM_TOP_N` candidates. Results are available immediately. |
| `hybrid_all` | Polishes every candidate (slow on large batches: roughly 10-20 s each on CPU). |

The UI sends the mode per upload; the old `use_llm=true` flag maps to `LLM_MODE_FOR_USE_LLM` (default `hybrid_top_n`). A single candidate can be polished on demand with `POST /api/resumes/{id}/explain/polish` (the "AI polish" button on the candidate page).

## 4. Database

| `DB_MODE` | Meaning |
|---|---|
| `sqlite` (default when no credentials are set) | Local file `data/local.db`. No server. |
| `mydb` | Your own MySQL in Docker, from `MYDB_*` variables. |
| `shared` | The shared/teammate MySQL via `DATABASE_URL` — original behaviour, untouched. |
| empty / `auto` | `DATABASE_URL` set → shared, otherwise SQLite. |

Resume results, scores, explanations, chat history and search chunks live in an SQLite store at `data/resume_screener.db` (`SQLITE_DB_PATH`) in every mode.

Optional own MySQL (separate container, volume and port **3317**; never touches the shared DB):

```powershell
# set MYDB_USER / MYDB_PASSWORD / MYDB_ROOT_PASSWORD in .env first
docker compose -f docker-compose.mydb.yml up -d
venv\Scripts\python init_db.py
# in .env: DB_MODE=mydb
```

## 5. Run

```powershell
cd ..\frontend; npm install; npm run build; cd ..\backend     # once (see frontend README)
python main.py                                                # http://localhost:8000
```

`python main.py` starts uvicorn and serves the built `frontend/dist` at `/` (SPA fallback) and the API at `/api`. Interactive API docs: `/docs`. Launcher variables: `HOST` (0.0.0.0), `PORT` (8000), `RELOAD` (false), `LOG_LEVEL`, `FRONTEND_DIST` (`../frontend/dist`).

## 6. Key `.env` settings

| Variable | Default | Purpose |
|---|---|---|
| `TESSERACT_CMD`, `POPPLER_PATH` | empty | OCR binaries (Windows paths above) |
| `DB_MODE` | `sqlite` | see section 4 |
| `SHORTLIST_THRESHOLD` | 65 | score ≥ this → SHORTLISTED |
| `REVIEW_THRESHOLD` | 45 | score ≥ this → REVIEW, below → REJECTED (a missing hard must-have → FILTERED_OUT) |
| `INGEST_PROCESS_WORKERS` | min(physical cores−1, 4) | persistent process pool for extraction/OCR/parsing; `0` = threads |
| `BATCH_CHUNK_SIZE` | 50 | resumes per scoring/DB chunk |
| `BATCH_CONCURRENCY` | 2 | uploads processed at once |
| `OCR_PAGE_WORKERS`, `OCR_OMP_THREADS`, `OCR_DPI` | 2 / 1 / 300 | OCR parallelism and quality |
| `EMBEDDING_BATCH_SIZE` | 16 | sentence-embedding batch size |
| `LLM_MODE`, `LLM_TOP_N` | `none`, 20 | what gets polished |
| `LLM_PROVIDER` | `auto` | `auto` / `llamacpp` / `ollama` / `none` |
| `LLM_MODEL_PATH` | `models/qwen2.5-1.5b-instruct-q4_k_m.gguf` | GGUF file (relative to `backend/`) |
| `LLM_CTX`, `LLM_THREADS`, `LLM_MAX_TOKENS`, `LLM_TIMEOUT_SECONDS` | 3072 / 0 (=cores−1) / 200 / 90 | llama.cpp limits |
| `OLLAMA_BASE_URL`, `OLLAMA_MODEL` | `http://127.0.0.1:11434`, `llama3.2:3b` | only for the Ollama provider |

Everything is listed in `.env.example`. Never commit `.env`.

## 7. Tests

```powershell
venv\Scripts\python -m pytest tests -q
```

Tests are hermetic: the LLM is mocked and `LLM_PROVIDER=none` is forced in `tests/conftest.py`.

## 8. Layout

```
backend/
  main.py                  launcher (python main.py)
  app/
    main.py                FastAPI app, static UI, startup warm-up
    config.py              all settings (env driven)
    routers/               upload, results, status, jd, workspace (dashboard, jobs, chat, config, polish)
    ingestion/             PDF/DOCX/image text extraction, OCR, cleaning
    parsing/               sections, entities, dates, skill taxonomy
    features/              JD analyzer, feature extraction, writing quality
    scoring/               weighted scoring, hard filters, tie-breaking, decision
    reasoning/             evidence_explainer (local), llm_provider (llama.cpp/Ollama), ollama_client (polish)
    chat/                  intent router, SQL answers, RAG answers
    workers/               batch runner, process-pool ingest task, live progress
    storage/               SQLite store, JSON export
  scripts/download_model.py
  models/                  GGUF files (git-ignored)
  tests/
```

## 9. Troubleshooting

* **`AI polish` does nothing / "no local language model"** — run `pip install -r requirements-llm.txt` and `python scripts\download_model.py`, restart, check `GET /api/config` → `llm`.
* **Windows error `0xc000001d` when the model loads** — you installed a newer `llama-cpp-python` wheel built with instructions your CPU lacks. Reinstall the pinned one: `pip install --force-reinstall --no-deps --only-binary=:all: --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu llama-cpp-python==0.3.19`.
* **Polish is slow** — expect ~10-20 s per candidate on a 6-core laptop CPU. Lower `LLM_TOP_N`, use `LLM_MODE=none`, or keep the 1.5B model.
* **Low RAM** (8 GB machines) — close other apps; the embedding model, spaCy and the LLM together need a few GB. Lower `INGEST_PROCESS_WORKERS`.
* **Scanned PDF returns no text** — check `TESSERACT_CMD` / `POPPLER_PATH`; run `tesseract --version`.
* **Blank page at `/`** — build the UI (`npm run build` in `frontend/`) or set `FRONTEND_DIST`.
* **`file.pdf: <error>`** — the log (`logs/` and console) holds the full traceback for the failing file.
* **Port 8000 busy** — `set PORT=8001` then `python main.py`.
