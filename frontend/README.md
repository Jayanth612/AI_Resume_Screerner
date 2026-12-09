# Frontend — AI Resume Screener

React 19 + Vite single-page app. In production the backend serves the built `dist/` folder, so you only run one process (`python main.py`).

> Application overview: [../README.md](../README.md) · Backend setup: [../backend/README.md](../backend/README.md)

## Requirements

* Node.js 18 or newer (tested with Node 24, npm 11)

## Install and run

```powershell
cd frontend
npm install
```

### Development (hot reload)

```powershell
# terminal 1 - backend
cd backend; python main.py            # API on http://localhost:8000
# terminal 2 - frontend
cd frontend; npm run dev              # http://localhost:5173
```

In dev mode the app talks to `http://localhost:8000/api`. To point it somewhere else, set `VITE_API_BASE_URL` (for example in `frontend/.env.local`):

```
VITE_API_BASE_URL=http://192.168.1.20:8000/api
```

### Production build (served by the backend)

```powershell
npm run build                         # creates frontend/dist
cd ..\backend; python main.py         # http://localhost:8000 serves dist at / and the API at /api
```

The built app uses the same origin (`/api`), so no configuration is needed. If you change any frontend file, run `npm run build` again and hard-refresh the browser (Ctrl+Shift+R). The backend looks for `../frontend/dist`; override with `FRONTEND_DIST`.

Other scripts: `npm run lint`, `npm run preview`.

## Structure

```
src/
  App.jsx, main.jsx         shell, header navigation, theme and "Effects" toggle
  pages/
    DashboardPage.jsx       totals, decision split, score distribution
    ScreeningPage.jsx       job description + resume upload, live progress, AI polish status
    RankedPage.jsx          ranked candidate table (10 rows per page)
    CandidateDetailPage.jsx score breakdown, evidence, explanation, trace
    ChatbotPage.jsx         ask questions about the screened candidates
    ResumePrepPage.jsx      resume improvement / what-if analysis
  components/               ExplanationPanel (incl. "AI polish"), JDPresetPicker (built-in presets),
                            FileDropzone, CompareModal, score visuals, pipeline trace, AmbientBackground ...
  hooks/
    useBatchUpload.js       chunked uploads (50 files per request) + progress polling
    useFxClock.js           shared animation clock for the background effects
  api/                      axios client, batch progress helpers
  assets/                   pre-rendered background orb sprites (orb-a/b/c.png)
  constants/jdPresets.js    built-in realistic job-description presets
  utils/                    formatting, score colours
```

## Behaviour worth knowing

* **Effects: full / reduced** — the header button turns off blur and all animations (useful on slow or integrated GPUs). It also follows the OS "reduce motion" setting and is remembered between visits.
* **Ranked table** — the page does not scroll; the table scrolls inside itself with a sticky header, shows 10 rows per page with Previous/Next and page numbers, and keeps compare selections across pages. Changing a filter, search, sort or job returns to page 1.
* **Uploads** — large batches are sent in chunks of 50 and processed in the background; the screening page polls `/api/batches/{id}` for stage, files/second, ETA and the optional AI-polish pass.
* **AI polish** — optional; works when the backend has a local model (see backend README). Without a model the local evidence summary is shown.

## Troubleshooting

* **Blank page or old UI at `http://localhost:8000`** — run `npm run build`, restart the backend, hard-refresh.
* **Network errors in dev** — make sure the backend is running on port 8000 or set `VITE_API_BASE_URL`.
* **Laggy animations** — click "Effects: full" to switch to reduced.
