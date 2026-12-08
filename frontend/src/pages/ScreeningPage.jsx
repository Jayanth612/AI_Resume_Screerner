import { useEffect, useState } from "react";
import client from "../api/client";

export default function ScreeningPage({ onJobCreated, onNavigate }) {
  const [jobTitle, setJobTitle] = useState("");
  const [jdText, setJdText] = useState("");
  const [files, setFiles] = useState([]);
  const [allowMissingMustHave, setAllowMissingMustHave] = useState(0);
  const [useLlm, setUseLlm] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [uploadPct, setUploadPct] = useState(0);
  const [batchStatus, setBatchStatus] = useState(null);
  const [error, setError] = useState("");
  const [jdHistory, setJdHistory] = useState(() => {
    try {
      return JSON.parse(localStorage.getItem("jd_history") || "[]");
    } catch {
      return [];
    }
  });
  const [showHistory, setShowHistory] = useState(false);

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

  useEffect(() => {
    if (!batchStatus || batchStatus.status === "COMPLETED" || batchStatus.status === "FAILED") {
      return;
    }
    const timer = setInterval(async () => {
      try {
        const res = await client.get(`/batches/${batchStatus.batch_id}`);
        setBatchStatus(res.data);
      } catch (e) {
        console.error("Batch poll failed:", e);
      }
    }, 1500);
    return () => clearInterval(timer);
  }, [batchStatus]);

  const handleAnalyze = async (e) => {
    e.preventDefault();
    setError("");
    if (!jdText.trim() || files.length === 0) {
      setError("Please provide a job description and select at least one resume file.");
      return;
    }
    setSubmitting(true);
    setUploadPct(0);

    const fd = new FormData();
    fd.append("jd_text", jdText);
    fd.append("job_title", jobTitle);
    fd.append("allow_missing_must_have", String(allowMissingMustHave));
    fd.append("use_llm", String(useLlm));
    files.forEach((f) => fd.append("files", f));

    try {
      const res = await client.post("/analyze", fd, {
        onUploadProgress: (ev) => {
          if (ev.total) setUploadPct(Math.round((ev.loaded * 100) / ev.total));
        },
      });
      saveJdHistory(jdText, jobTitle);
      onJobCreated(res.data.job_id);
      setBatchStatus({
        batch_id: res.data.batch_id,
        job_id: res.data.job_id,
        total_files: files.length,
        processed_count: res.data.resumes.filter((r) => r.skipped_duplicate).length,
        skipped_count: res.data.resumes.filter((r) => r.skipped_duplicate).length,
        failed_count: res.data.resumes.filter((r) => r.status === "REJECTED" || r.status === "ERROR").length,
        status: res.data.resumes.some((r) => r.status === "PROCESSING") ? "RUNNING" : "COMPLETED",
        failures: res.data.resumes
          .filter((r) => r.status === "REJECTED" || r.status === "ERROR")
          .map((r) => ({ filename: r.filename, reason: r.reason })),
      });
      setFiles([]);
    } catch (err) {
      setError(err?.response?.data?.detail || "Failed to start screening batch.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="grid-2">
      <form className="card" onSubmit={handleAnalyze} style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <h1 style={{ fontSize: 18, fontWeight: 700 }}>New Screening Batch</h1>
          {jdHistory.length > 0 && (
            <button type="button" className="btn" onClick={() => setShowHistory(!showHistory)}>
              History ({jdHistory.length})
            </button>
          )}
        </div>

        {showHistory && (
          <div style={{ background: "var(--bg)", border: "1px solid var(--border)", borderRadius: 8, padding: 10, maxHeight: 180, overflowY: "auto" }}>
            {jdHistory.map((item) => (
              <div
                key={item.id}
                onClick={() => {
                  setJdText(item.text);
                  setJobTitle(item.title || "");
                  setShowHistory(false);
                }}
                style={{ padding: "6px 8px", borderRadius: 6, cursor: "pointer", fontSize: 12, borderBottom: "1px solid var(--border)" }}
              >
                <strong>{item.title}</strong>
                <div style={{ color: "var(--text-muted)", fontSize: 11 }}>{new Date(item.timestamp).toLocaleDateString()}</div>
              </div>
            ))}
          </div>
        )}

        <div>
          <label className="mono" style={{ fontSize: 11, color: "var(--text-muted)", display: "block", marginBottom: 6 }}>
            JOB TITLE (OPTIONAL)
          </label>
          <input
            className="input"
            value={jobTitle}
            onChange={(e) => setJobTitle(e.target.value)}
            placeholder="e.g. Senior Backend Python Engineer"
          />
        </div>

        <div>
          <label className="mono" style={{ fontSize: 11, color: "var(--text-muted)", display: "block", marginBottom: 6 }}>
            JOB DESCRIPTION *
          </label>
          <textarea
            className="textarea"
            rows={9}
            value={jdText}
            onChange={(e) => setJdText(e.target.value)}
            placeholder="Paste required & preferred qualifications, years of experience, degree..."
          />
        </div>

        <div className="grid-2">
          <div>
            <label className="mono" style={{ fontSize: 11, color: "var(--text-muted)", display: "block", marginBottom: 6 }}>
              ALLOWED MISSING MUST-HAVES
            </label>
            <input
              type="number"
              min={0}
              max={10}
              className="input"
              value={allowMissingMustHave}
              onChange={(e) => setAllowMissingMustHave(Number(e.target.value) || 0)}
            />
          </div>
          <div style={{ display: "flex", alignItems: "flex-end", paddingBottom: 8 }}>
            <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, cursor: "pointer" }}>
              <input type="checkbox" checked={useLlm} onChange={(e) => setUseLlm(e.target.checked)} />
              Use local Ollama for reasoning
            </label>
          </div>
        </div>

        <div>
          <label className="mono" style={{ fontSize: 11, color: "var(--text-muted)", display: "block", marginBottom: 6 }}>
            UPLOAD RESUMES (PDF, DOCX, JPG, PNG, WEBP, TIFF) *
          </label>
          <input
            type="file"
            multiple
            accept=".pdf,.docx,.jpg,.jpeg,.png,.webp,.tiff,.tif"
            onChange={(e) => setFiles(Array.from(e.target.files || []))}
            className="input"
          />
          {files.length > 0 && (
            <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 6 }}>
              {files.length} file(s) ready for chunked upload
            </div>
          )}
        </div>

        {error && (
          <div style={{ color: "#ef4444", fontSize: 13, background: "rgba(239,68,68,0.1)", padding: 10, borderRadius: 8 }}>
            {error}
          </div>
        )}

        <button className="btn btn-primary" type="submit" disabled={submitting}>
          {submitting ? `Uploading (${uploadPct}%)...` : "Run Screening Pipeline"}
        </button>
      </form>

      {/* Batch Progress & Ingestion Status */}
      <div className="card" style={{ display: "flex", flexDirection: "column", gap: 16 }}>
        <h2 style={{ fontSize: 18, fontWeight: 700 }}>Batch Progress & Pipeline Status</h2>
        {!batchStatus ? (
          <div style={{ color: "var(--text-muted)", fontSize: 13, padding: "24px 0" }}>
            Submit a job description and resume files to launch resumable ingestion, OCR, section parsing, and scoring. Duplicate files (by SHA-256 content hash) are automatically skipped.
          </div>
        ) : (
          <>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <span className="mono" style={{ fontSize: 12 }}>Batch: {batchStatus.batch_id}</span>
              <span className="pill" style={{ background: "var(--accent-soft)", color: "var(--accent)" }}>
                {batchStatus.status}
              </span>
            </div>

            <div className="grid-3">
              <div style={{ background: "var(--bg)", padding: 12, borderRadius: 8, border: "1px solid var(--border)" }}>
                <div className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>PROCESSED</div>
                <div className="mono" style={{ fontSize: 22, fontWeight: 700, color: "#22c55e" }}>
                  {batchStatus.processed_count} / {batchStatus.total_files}
                </div>
              </div>
              <div style={{ background: "var(--bg)", padding: 12, borderRadius: 8, border: "1px solid var(--border)" }}>
                <div className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>SKIPPED (CACHED)</div>
                <div className="mono" style={{ fontSize: 22, fontWeight: 700, color: "var(--accent)" }}>
                  {batchStatus.skipped_count}
                </div>
              </div>
              <div style={{ background: "var(--bg)", padding: 12, borderRadius: 8, border: "1px solid var(--border)" }}>
                <div className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>FAILED</div>
                <div className="mono" style={{ fontSize: 22, fontWeight: 700, color: "#ef4444" }}>
                  {batchStatus.failed_count}
                </div>
              </div>
            </div>

            {batchStatus.failures?.length > 0 && (
              <div>
                <div className="mono" style={{ fontSize: 11, color: "#ef4444", marginBottom: 6 }}>FAILURE LOG</div>
                <div style={{ maxHeight: 180, overflowY: "auto", background: "var(--bg)", border: "1px solid var(--border)", borderRadius: 8, padding: 10 }}>
                  {batchStatus.failures.map((f, i) => (
                    <div key={i} style={{ fontSize: 12, marginBottom: 6 }}>
                      <strong>{f.filename || f.resume_id}</strong>: <span style={{ color: "#ef4444" }}>{f.reason}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {batchStatus.status === "COMPLETED" && (
              <div style={{ display: "flex", gap: 10 }}>
                <button className="btn btn-primary" onClick={() => onNavigate("ranked")}>
                  View Ranked Candidates
                </button>
                <button className="btn" onClick={() => onNavigate("dashboard")}>
                  Open Dashboard
                </button>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
