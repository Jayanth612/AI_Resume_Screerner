# Setup Guide (Revamped v2.0)

## 1. System Dependencies

### Tesseract OCR
- **Windows**: Install from UB Mannheim Tesseract releases (`tesseract-ocr-w64-setup-*.exe`). Default path `C:\Program Files\Tesseract-OCR\tesseract.exe` is auto-detected, or set `TESSERACT_CMD` in `backend/.env`.
- **Linux (Ubuntu/Debian)**: `sudo apt-get install -y tesseract-ocr tesseract-ocr-eng`

### Poppler (for PDF rasterization and `pdftotext -layout` fallback)
- **Windows**: Download Poppler for Windows and add `Library\bin` to `PATH`, or set `POPPLER_PATH=C:\path\to\poppler\Library\bin` in `backend/.env`.
- **Linux (Ubuntu/Debian)**: `sudo apt-get install -y poppler-utils`

### Local LLM via Ollama (for Reasoning & RAG Chat)
- Install Ollama from https://ollama.com and pull the configured model:
  ```bash
  ollama pull llama3.2:3b
  ```
- If Ollama is not running, the app automatically falls back to deterministic evidence-grounded explanations and citations without failing.

## 2. Backend Setup
```bash
cd backend
pip install -r requirements.txt
python -m spacy download en_core_web_sm
```
Start the FastAPI server:
```bash
uvicorn app.main:app --reload --port 8000
```

## 3. Frontend Setup
```bash
cd frontend
npm install
npm run dev
```
Optionally set `VITE_API_BASE_URL` (defaults to `http://localhost:8000/api`).

## 4. Configuration (`backend/app/config.py`)
All tunable values live in `backend/app/config.py` and can be overridden via `backend/.env`:
- `TESSERACT_CMD`, `POPPLER_PATH`
- `SQLITE_DB_PATH`, `APP_CONFIG_VERSION`
- `OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `OLLAMA_TEMPERATURE`
- `SHORTLIST_THRESHOLD`, `REVIEW_THRESHOLD`, `NEAR_TIE_DELTA`
- `BATCH_CHUNK_SIZE`, `INGESTION_WORKERS`, `ENABLE_LANGUAGE_TOOL`
- Scoring weights (`ScoringWeights`) and per-job overrides via `POST /api/analyze` (`weights_json`).

## 5. Unit Tests
Run pure-logic tests without starting the full server:
```bash
python -m unittest backend/tests/test_date_and_parsing.py backend/tests/test_scoring_and_tiebreaker.py backend/tests/test_storage_chat_prep.py -v
```
