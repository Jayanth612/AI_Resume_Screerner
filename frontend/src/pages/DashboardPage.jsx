import { useEffect, useState } from "react";
import client from "../api/client";
import { ScoreLegend } from "../components/ScoreVisuals";
import { getScoreColor } from "../utils/scoreColors";

export default function DashboardPage({ activeJobId, jobs, onSelectJob, onNavigate }) {
  const [stats, setStats] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    const qs = activeJobId ? `?job_id=${encodeURIComponent(activeJobId)}` : "";
    client
      .get(`/dashboard/stats${qs}`)
      .then((res) => {
        if (active) setStats(res.data);
      })
      .catch((err) => {
        if (active) setError(err?.response?.data?.detail || "Failed to load dashboard stats.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [activeJobId]);

  const bandMidScore = (range) => {
    const num = parseInt(range.split("-")[0], 10);
    return Number.isNaN(num) ? 50 : num + 5;
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 20 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12 }}>
        <div>
          <h1 style={{ fontSize: 22, fontWeight: 700 }}>Screening Analytics Dashboard</h1>
          <p style={{ fontSize: 13, color: "var(--text-muted)", marginTop: 4 }}>
            Streaming metrics over SQLite WAL store — funnel, score distribution, top skills, and OCR telemetry.
          </p>
        </div>
        <div style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
          <ScoreLegend />
          <select
            className="select"
            style={{ width: 240 }}
            value={activeJobId || ""}
            onChange={(e) => onSelectJob(e.target.value || null)}
          >
            <option value="">All Jobs Combined</option>
            {jobs.map((j) => (
              <option key={j.job_id} value={j.job_id}>
                {(j.title || j.job_id).slice(0, 32)} ({j.candidate_count})
              </option>
            ))}
          </select>
        </div>
      </div>

      {loading ? (
        <div className="card" style={{ textAlign: "center", padding: 48, color: "var(--text-muted)" }}>
          Loading dashboard metrics...
        </div>
      ) : error ? (
        <div className="card" style={{ borderColor: "#ef4444", color: "#ef4444" }}>{error}</div>
      ) : !stats || stats.funnel.uploaded === 0 ? (
        <div className="card" style={{ textAlign: "center", padding: 48 }}>
          <div style={{ fontSize: 16, fontWeight: 600, marginBottom: 8 }}>No analyzed resumes yet</div>
          <p style={{ color: "var(--text-muted)", fontSize: 13, marginBottom: 16 }}>
            Upload a batch of resumes (PDF, DOCX, or scanned images) with a job description to see analytics.
          </p>
          <button className="btn btn-primary" onClick={() => onNavigate("screening")}>
            Go to Screening
          </button>
        </div>
      ) : (
        <>
          {/* KPI Funnel Cards */}
          <div className="grid-4">
            {[
              { label: "Uploaded", val: stats.funnel.uploaded, sub: `${stats.funnel.errors} failed / invalid`, color: "var(--accent)" },
              { label: "Parsed", val: stats.funnel.parsed, sub: `${stats.funnel.pending} in queue`, color: "#38bdf8" },
              { label: "Passed Filters", val: stats.funnel.passed_filters, sub: "Cleared knockout rules", color: "#f59e0b" },
              { label: "Shortlisted", val: stats.funnel.shortlisted, sub: `Avg Score ${stats.average_score.toFixed(2)}%`, color: getScoreColor(stats.average_score) },
            ].map((kpi) => (
              <div key={kpi.label} className="card">
                <div className="mono" style={{ fontSize: 11, color: "var(--text-muted)", textTransform: "uppercase" }}>
                  {kpi.label}
                </div>
                <div className="mono" style={{ fontSize: 30, fontWeight: 700, color: kpi.color, margin: "6px 0" }}>
                  {kpi.val}
                </div>
                <div style={{ fontSize: 12, color: "var(--text-muted)" }}>{kpi.sub}</div>
              </div>
            ))}
          </div>

          <div className="grid-2">
            {/* Score Distribution */}
            <div className="card">
              <h2 style={{ fontSize: 15, fontWeight: 700, marginBottom: 16 }}>Score Distribution (%)</h2>
              {(() => {
                const maxC = Math.max(1, ...stats.score_distribution.map((b) => b.count));
                return stats.score_distribution.map((bucket) => {
                  const pctWidth = (bucket.count / maxC) * 100;
                  const barColor = getScoreColor(bandMidScore(bucket.range));
                  return (
                    <div key={bucket.range} style={{ marginBottom: 12 }}>
                      <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, marginBottom: 4 }}>
                        <span className="mono">{bucket.range}%</span>
                        <span className="mono" style={{ fontWeight: 700 }}>{bucket.count}</span>
                      </div>
                      <div style={{ height: 8, background: "var(--border)", borderRadius: 999, overflow: "hidden" }}>
                        <div style={{ width: `${pctWidth}%`, height: "100%", background: barColor, borderRadius: 999 }} />
                      </div>
                    </div>
                  );
                });
              })()}
            </div>

            {/* Funnel Breakdown & Extraction Quality */}
            <div style={{ display: "flex", flexDirection: "column", gap: 20 }}>
              <div className="card">
                <h2 style={{ fontSize: 15, fontWeight: 700, marginBottom: 14 }}>Screening Funnel</h2>
                {[
                  { label: "Uploaded", val: stats.funnel.uploaded, color: "var(--accent)" },
                  { label: "Parsed Successfully", val: stats.funnel.parsed, color: "#38bdf8" },
                  { label: "Passed Hard Filters", val: stats.funnel.passed_filters, color: "#f59e0b" },
                  { label: "Shortlisted", val: stats.funnel.shortlisted, color: "#22c55e" },
                ].map((step) => {
                  const pct = stats.funnel.uploaded ? (step.val / stats.funnel.uploaded) * 100 : 0;
                  return (
                    <div key={step.label} style={{ marginBottom: 10 }}>
                      <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, marginBottom: 4 }}>
                        <span>{step.label}</span>
                        <span className="mono">{step.val} ({pct.toFixed(0)}%)</span>
                      </div>
                      <div style={{ height: 8, background: "var(--border)", borderRadius: 999 }}>
                        <div style={{ width: `${pct}%`, height: "100%", background: step.color, borderRadius: 999 }} />
                      </div>
                    </div>
                  );
                })}
              </div>

              <div className="card">
                <h2 style={{ fontSize: 15, fontWeight: 700, marginBottom: 12 }}>Extraction Quality Summary</h2>
                {stats.extraction_summary.length === 0 ? (
                  <div style={{ fontSize: 12, color: "var(--text-muted)" }}>No extraction telemetry yet.</div>
                ) : (
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Method</th>
                        <th>Count</th>
                        <th>Mean OCR Conf.</th>
                      </tr>
                    </thead>
                    <tbody>
                      {stats.extraction_summary.map((e) => (
                        <tr key={e.method}>
                          <td className="mono" style={{ textTransform: "uppercase" }}>{e.method}</td>
                          <td className="mono">{e.count}</td>
                          <td className="mono">
                            {e.avg_ocr_confidence !== null ? `${e.avg_ocr_confidence}%` : "N/A (digital)"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            </div>
          </div>

          {/* Top Skills */}
          <div className="card">
            <h2 style={{ fontSize: 15, fontWeight: 700, marginBottom: 14 }}>Top Normalized Skills Across Pool</h2>
            {stats.top_skills.length === 0 ? (
              <div style={{ fontSize: 13, color: "var(--text-muted)" }}>No skills extracted yet.</div>
            ) : (
              <div style={{ display: "flex", flexWrap: "wrap", gap: 10 }}>
                {stats.top_skills.map((s) => (
                  <div
                    key={s.skill}
                    style={{
                      background: "var(--bg)",
                      border: "1px solid var(--border)",
                      borderRadius: 8,
                      padding: "8px 12px",
                      display: "flex",
                      alignItems: "center",
                      gap: 8,
                    }}
                  >
                    <span style={{ fontSize: 13, fontWeight: 600 }}>{s.skill}</span>
                    <span className="pill" style={{ background: "var(--accent-soft)", color: "var(--accent)" }}>
                      {s.count}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
