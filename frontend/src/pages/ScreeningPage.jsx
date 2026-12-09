import { useCallback, useState } from "react";
import FileDropzone from "../components/FileDropzone";
import useBatchUpload from "../hooks/useBatchUpload";
import { formatBytes, formatDuration } from "../utils/format";
import ElapsedTime from "../components/ElapsedTime";
import JDPresetPicker from "../components/JDPresetPicker";
import EmptyOrbit from "../components/EmptyOrbit";
import { useFxClock, pulseApply } from "../hooks/useFxClock";

const LLM_MODES = [
  { id: "none", label: "Local only", hint: "Fast. Evidence-based explanations generated on this machine. No language model." },
  { id: "hybrid_top_n", label: "Hybrid · Top N", hint: "Local explanations for everyone; the local language model polishes only the top N candidates." },
  { id: "hybrid_all", label: "Hybrid · All", hint: "The local language model polishes every explanation. Slowest on large batches." },
];

const STAGES = ["Upload", "Parse & OCR", "Score & Rank", "Done"];
// Backend `stage` values: queued | hashing | ingesting | scoring | ranking | completed | failed
const SERVER_STAGE_TO_STEP = { queued: 1, hashing: 1, ingesting: 1, scoring: 2, ranking: 2, completed: 3, failed: 3 };
const STAGE_LABEL = {
  queued: "QUEUED",
  hashing: "CHECKING DUPLICATES",
  ingesting: "PARSING & OCR",
  scoring: "SCORING",
  ranking: "RANKING",
  completed: "COMPLETED",
  failed: "FAILED",
};

function Ring({ pct, size = 132 }) {
  const stroke = 9;
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  return (
    <div className="prog-ring" style={{ width: size, height: size }}>
      <svg width={size} height={size} style={{ transform: "rotate(-90deg)" }} aria-hidden="true">
        <defs>
          <linearGradient id="ringGrad" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stopColor="#22d3ee" />
            <stop offset="100%" stopColor="#a78bfa" />
          </linearGradient>
        </defs>
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--border)" strokeWidth={stroke} />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke="url(#ringGrad)"
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={c}
          strokeDashoffset={c - (Math.min(100, pct) / 100) * c}
          style={{ transition: "stroke-dashoffset 0.5s ease", filter: "drop-shadow(0 0 6px rgba(34,211,238,.7))" }}
        />
      </svg>
      <div className="prog-ring-label">
        <b className="mono">{Math.round(pct)}%</b>
        <span>complete</span>
      </div>
    </div>
  );
}

const stepPulse = pulseApply(1.6, true);
function StepDot({ active, children }) {
  const ref = useFxClock(active ? stepPulse : () => {});
  return <span className="step-dot" ref={ref}>{children}</span>;
}

export default function ScreeningPage({ onJobCreated, onNavigate }) {
  const [jobTitle, setJobTitle] = useState("");
  const [jdText, setJdText] = useState("");
  const [files, setFiles] = useState([]);
  const [allowMissingMustHave, setAllowMissingMustHave] = useState(0);
  const [llmMode, setLlmMode] = useState("none");
  const [llmTopN, setLlmTopN] = useState(10);
  const [formError, setFormError] = useState("");
  const [jdHistory, setJdHistory] = useState(() => {
    try {
      return JSON.parse(localStorage.getItem("jd_history") || "[]");
    } catch {
      return [];
    }
  });
  const [showHistory, setShowHistory] = useState(false);

  const { phase, upload, progress, error, startedAt, finishedAt, start, reset } = useBatchUpload({
    onJobCreated,
  });

  const busy = phase === "uploading" || phase === "processing";

  const saveJdHistory = (text, title) => {
    if (!text || text.trim().length < 15) return;
    const entry = {
      id: Date.now(),
      title: title || text.trim().split("\n")[0].slice(0, 50),
      text: text.trim(),
      timestamp: new Date().toISOString(),
    };
    const next = [entry, ...jdHistory.filter((j) => j.text !== entry.text)].slice(0, 10);
    setJdHistory(next);
    localStorage.setItem("jd_history", JSON.stringify(next));
  };


  const applyPreset = (preset) => {
    const typedTitle = jobTitle.trim() && jobTitle.trim() !== preset.title;
    const typedJd = jdText.trim() && jdText.trim() !== preset.description.trim();
    if ((typedTitle || typedJd) && !window.confirm(`Replace the current job title and description with the "${preset.title}" preset?`)) {
      return;
    }
    setJobTitle(preset.title);
    setJdText(preset.description.trim());
  };
  const handleAnalyze = async (e) => {
    e.preventDefault();
    setFormError("");
    if (!jdText.trim() || files.length === 0) {
      setFormError("Please provide a job description and select at least one resume file.");
      return;
    }
    saveJdHistory(jdText, jobTitle);
    const toSend = files;
    setFiles([]);
    await start({
      files: toSend,
      jdText,
      jobTitle,
      allowMissingMustHave,
      llm: { mode: llmMode, topN: Math.max(1, Number(llmTopN) || 1) },
    });
  };

  const newBatch = useCallback(() => {
    reset();
    setFormError("");
  }, [reset]);

  // ---- derived progress ----
  const total = progress?.total || upload.totalFiles || 0;
  const done = progress?.done || 0;
  const processPct = total ? (done / total) * 100 : 0;
  // Elapsed time is rendered by <ElapsedTime> (own 1s timer) so the tick does not re-render this page.
  const srvElapsed = progress?.elapsedSeconds;
  const rate = progress?.filesPerSec ?? (srvElapsed > 3 && done > 0 ? done / srvElapsed : null);
  const eta = progress?.etaSeconds ?? (rate && total > done ? (total - done) / rate : null);
  const stageIdx =
    phase === "done"
      ? 3
      : phase === "processing"
        ? (SERVER_STAGE_TO_STEP[progress?.stage] ?? (done >= total && total ? 2 : 1))
        : 0;
  const polish = progress?.aiPolish;
  const showRun = phase !== "idle";
  const failed = progress?.failed ?? 0;
  const mode = LLM_MODES.find((m) => m.id === llmMode);

  return (
    <div className="screen-grid">
      <form className="card glow-card" onSubmit={handleAnalyze} style={{ display: "flex", flexDirection: "column", gap: 16 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <div>
            <div className="eyebrow">Step 1 · Configure</div>
            <h1 style={{ fontSize: 22, fontWeight: 700 }}>New Screening Batch</h1>
          </div>
          {jdHistory.length > 0 && (
            <button type="button" className="btn" onClick={() => setShowHistory(!showHistory)} aria-expanded={showHistory}>
              History ({jdHistory.length})
            </button>
          )}
        </div>

        <JDPresetPicker disabled={busy} onPick={applyPreset} />
        {showHistory && (
          <div className="history-box">
            {jdHistory.map((item) => (
              <button
                type="button"
                key={item.id}
                className="history-item"
                onClick={() => {
                  setJdText(item.text);
                  setJobTitle(item.title || "");
                  setShowHistory(false);
                }}
              >
                <strong>{item.title}</strong>
                <span>{new Date(item.timestamp).toLocaleDateString()}</span>
              </button>
            ))}
          </div>
        )}

        <div>
          <label className="field-label" htmlFor="job-title">JOB TITLE (OPTIONAL)</label>
          <input
            id="job-title"
            className="input"
            value={jobTitle}
            onChange={(e) => setJobTitle(e.target.value)}
            placeholder="e.g. Senior Backend Python Engineer"
            disabled={busy}
          />
        </div>

        <div>
          <label className="field-label" htmlFor="jd-text">JOB DESCRIPTION *</label>
          <textarea
            id="jd-text"
            className="textarea"
            rows={8}
            value={jdText}
            onChange={(e) => setJdText(e.target.value)}
            placeholder="Paste required & preferred qualifications, years of experience, degree..."
            disabled={busy}
          />
        </div>

        <div className="grid-2" style={{ alignItems: "start" }}>
          <div>
            <label className="field-label" htmlFor="allow-missing">ALLOWED MISSING MUST-HAVES</label>
            <input
              id="allow-missing"
              type="number"
              min={0}
              max={10}
              className="input"
              value={allowMissingMustHave}
              onChange={(e) => setAllowMissingMustHave(Number(e.target.value) || 0)}
              disabled={busy}
            />
          </div>
          <div>
            <label className="field-label" htmlFor="llm-mode">EXPLANATION ENGINE</label>
            <div style={{ display: "flex", gap: 8 }}>
              <select
                id="llm-mode"
                className="select"
                value={llmMode}
                onChange={(e) => setLlmMode(e.target.value)}
                disabled={busy}
              >
                {LLM_MODES.map((m) => (
                  <option key={m.id} value={m.id}>{m.label}</option>
                ))}
              </select>
              {llmMode === "hybrid_top_n" && (
                <input
                  type="number"
                  min={1}
                  max={200}
                  className="input"
                  style={{ width: 84 }}
                  aria-label="Top N candidates polished by the local language model"
                  title="Top N candidates polished by the local language model"
                  value={llmTopN}
                  onChange={(e) => setLlmTopN(e.target.value)}
                  disabled={busy}
                />
              )}
            </div>
            <div className="hint">{mode.hint}</div>
          </div>
        </div>

        <div>
          <label className="field-label">UPLOAD RESUMES (PDF, DOCX, JPG, PNG, WEBP, TIFF) *</label>
          <FileDropzone files={files} setFiles={setFiles} disabled={busy} />
        </div>

        {(formError || error) && (
          <div className="alert alert-error" role="alert">{formError || error}</div>
        )}

        <button className="btn btn-primary btn-lg" type="submit" disabled={busy}>
          {phase === "uploading"
            ? `Uploading… ${upload.pct}%`
            : phase === "processing"
              ? "Processing…"
              : `Run Screening Pipeline${files.length ? ` · ${files.length.toLocaleString()} file${files.length > 1 ? "s" : ""}` : ""}`}
        </button>
      </form>

      {/* Batch Progress & Pipeline Status */}
      <div className="card glow-card" style={{ display: "flex", flexDirection: "column", gap: 18 }}>
        <div>
          <div className="eyebrow">Step 2 · Pipeline</div>
          <h2 style={{ fontSize: 22, fontWeight: 700 }}>Batch Progress & Pipeline Status</h2>
        </div>

        {!showRun ? (
          <div className="empty-hero">
            <EmptyOrbit />
            <p>
              Submit a job description and resume files to launch chunked ingestion, OCR, section parsing, and
              scoring. Large selections are uploaded in chunks and scored while the rest is still uploading.
              Duplicate files (by SHA-256 content hash) are automatically skipped.
            </p>
          </div>
        ) : (
          <>
            <ol className="stepper" aria-label="Pipeline stages">
              {STAGES.map((s, i) => (
                <li key={s} className={i < stageIdx ? "is-done" : i === stageIdx ? "is-active" : ""}>
                  <StepDot active={i === stageIdx}>{i < stageIdx ? "✓" : i + 1}</StepDot>
                  <span>{s}</span>
                </li>
              ))}
            </ol>

            <div className="prog-hero">
              <Ring pct={phase === "uploading" && !done ? upload.pct : processPct} />
              <div className="prog-meta">
                <div className="mono prog-status">
                  {phase === "uploading"
                    ? "UPLOADING"
                    : phase === "done"
                      ? progress?.status === "FAILED" ? "FAILED" : "COMPLETED"
                      : (progress?.stage || "PROCESSING").toString().toUpperCase()}
                </div>
                <div className="prog-line">
                  <span>Upload</span>
                  <div className="bar"><div className="bar-fill" style={{ width: `${upload.pct}%` }} /></div>
                  <span className="mono">{upload.pct}%</span>
                </div>
                <div className="prog-line">
                  <span>Screening</span>
                  <div className={`bar ${busy ? "is-live" : ""}`}><div className="bar-fill" style={{ width: `${processPct}%` }} /></div>
                  <span className="mono">{done.toLocaleString()}/{total.toLocaleString()}</span>
                </div>
                <div className="prog-facts mono">
                  <span>Sent {formatBytes(upload.sentBytes)} / {formatBytes(upload.totalBytes)}</span>
                  <span>Elapsed <ElapsedTime startedAt={startedAt} finishedAt={finishedAt} running={busy} /></span>
                  {busy && <span>ETA {formatDuration(eta)}</span>}
                  {rate ? <span>{rate.toFixed(1)} files/s</span> : null}
                </div>
                {progress?.currentFile && busy && (
                  <div className="prog-current mono" title={progress.currentFile}>▸ {progress.currentFile}</div>
                )}
              </div>
            </div>

            <div className="grid-3">
              <div className="stat-tile">
                <div className="mono stat-k">SCORED</div>
                <div className="mono stat-v" style={{ color: "#34d399" }}>{(progress?.scored ?? 0).toLocaleString()}</div>
              </div>
              <div className="stat-tile">
                <div className="mono stat-k">SKIPPED (CACHED)</div>
                <div className="mono stat-v" style={{ color: "var(--accent)" }}>{(progress?.cached ?? 0).toLocaleString()}</div>
              </div>
              <div className="stat-tile">
                <div className="mono stat-k">FAILED</div>
                <div className="mono stat-v" style={{ color: "#fb7185" }}>{failed.toLocaleString()}</div>
              </div>
            </div>

            {polish && (
              <div className="polish-status">
                <span className="mono polish-k">AI SUMMARY POLISH (LOCAL LLM)</span>
                <div className={`bar ${polish.status === "running" ? "is-live" : ""}`}>
                  <div className="bar-fill" style={{ width: `${polish.total ? Math.round((polish.done / polish.total) * 100) : 0}%` }} />
                </div>
                <span className="mono polish-v">
                  {polish.status === "skipped"
                    ? `skipped${(polish.reason === "llm_unavailable" || polish.reason === "ollama_unavailable") ? " · no local model available, local summaries kept" : polish.reason ? ` · ${polish.reason}` : ""}`
                    : `${(polish.status || "").toUpperCase()} · ${polish.done}/${polish.total} · ${polish.polished} polished${polish.fallback ? ` · ${polish.fallback} kept local` : ""}`}
                </span>
              </div>
            )}

            {progress?.failures?.length > 0 && (
              <div>
                <div className="mono" style={{ fontSize: 11, color: "#fb7185", marginBottom: 6, letterSpacing: 1 }}>FAILURE LOG</div>
                <div className="log-box">
                  {progress.failures.slice(0, 200).map((f, i) => (
                    <div key={i} style={{ fontSize: 12, marginBottom: 6 }}>
                      <strong>{f.filename || f.resume_id}</strong>: <span style={{ color: "#fb7185" }}>{f.reason}</span>
                    </div>
                  ))}
                  {progress.failures.length > 200 && (
                    <div className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                      …and {progress.failures.length - 200} more
                    </div>
                  )}
                </div>
              </div>
            )}

            {phase === "done" && (
              <div className="done-banner">
                <div>
                  <b>Screening {progress?.status === "FAILED" ? "finished with errors" : "complete"}</b>
                  <span> · <ElapsedTime startedAt={startedAt} finishedAt={finishedAt} running={false} /> for {total.toLocaleString()} file(s)</span>
                </div>
                <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
                  <button className="btn btn-primary" onClick={() => onNavigate("ranked")}>View Ranked Candidates</button>
                  <button className="btn" onClick={() => onNavigate("dashboard")}>Open Dashboard</button>
                  <button className="btn" onClick={newBatch}>New batch</button>
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
