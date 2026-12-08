import { useEffect, useState } from "react";
import { jsPDF } from "jspdf";
import client, { API_BASE_URL } from "../api/client";
import PipelineTraceTimeline from "../components/PipelineTraceTimeline";
import { DecisionBadge, ScoreBar, ScoreLegend, ScoreRing } from "../components/ScoreVisuals";

export default function CandidateDetailPage({ resumeId, onBack }) {
  const [detail, setDetail] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [viewMode, setViewMode] = useState("parsed"); // parsed | raw

  useEffect(() => {
    if (!resumeId) {
      setLoading(false);
      return;
    }
    let active = true;
    setLoading(true);
    setError("");
    client
      .get(`/resumes/results/${encodeURIComponent(resumeId)}`)
      .then((res) => {
        if (active) setDetail(res.data);
      })
      .catch((err) => {
        if (active) setError(err?.response?.data?.detail || "Failed to load candidate detail.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [resumeId]);

  const downloadPdf = () => {
    if (!detail) return;
    const doc = new jsPDF();
    doc.setFontSize(18);
    doc.text(`Candidate Report: ${detail.candidate_name}`, 16, 20);
    doc.setFontSize(11);
    doc.text(`ID: ${detail.resume_id} | Score: ${(detail.final_score ?? 0).toFixed(2)}% | Decision: ${detail.decision}`, 16, 30);
    let y = 42;
    (detail.breakdown || []).forEach((b) => {
      doc.text(`${b.label}: ${(b.raw_value * 100).toFixed(1)}% (w=${Math.round(b.weight * 100)}%)`, 16, y);
      y += 7;
    });
    y += 5;
    doc.text("Summary:", 16, y);
    y += 7;
    const sumLines = doc.splitTextToSize(detail.explanation?.summary || "", 175);
    doc.text(sumLines, 16, y);
    doc.save(`Candidate_${detail.resume_id}.pdf`);
  };

  if (!resumeId) {
    return (
      <div className="card" style={{ textAlign: "center", padding: 48 }}>
        <p style={{ color: "var(--text-muted)", marginBottom: 14 }}>
          Select a candidate from Ranked Candidates to inspect their score breakdown, pipeline trace, and original file.
        </p>
        <button className="btn btn-primary" onClick={onBack}>Browse Ranked Candidates</button>
      </div>
    );
  }

  if (loading) {
    return <div className="card" style={{ padding: 48, textAlign: "center", color: "var(--text-muted)" }}>Loading candidate profile...</div>;
  }

  if (error || !detail) {
    return <div className="card" style={{ color: "#ef4444" }}>{error || "Candidate not found."}</div>;
  }

  const parsed = detail.parsed_resume || {};
  const expl = detail.explanation || {};
  const relations = detail.relations || {};
  const fileUrl = `${API_BASE_URL}/resumes/file/${encodeURIComponent(detail.resume_id)}`;
  const isImage = /\.(jpg|jpeg|png|webp|tiff?)$/i.test(detail.filename || "");

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 20 }}>
      {/* Top Header */}
      <div className="card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 16 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 18, flexWrap: "wrap" }}>
          <ScoreRing score={detail.final_score ?? 0} size={96} label="Match" />
          <div>
            <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
              <h1 style={{ fontSize: 22, fontWeight: 700 }}>{detail.candidate_name}</h1>
              <DecisionBadge decision={detail.decision || detail.status} />
              {detail.tie_break?.near_tie && (
                <span className="pill" style={{ background: "rgba(245,158,11,0.15)", color: "#f59e0b" }}>
                  Near Tie
                </span>
              )}
            </div>
            <div className="mono" style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
              {detail.resume_id} • Rank #{detail.tie_break?.rank ?? "—"} • {detail.percentile?.toFixed(1) ?? "—"}th percentile •{" "}
              {(detail.extraction?.extraction_method || "text").toUpperCase()}
              {detail.extraction?.mean_ocr_confidence != null ? ` (OCR ${detail.extraction.mean_ocr_confidence}%)` : ""}
            </div>
            {detail.tie_break?.reason && (
              <div style={{ fontSize: 12, color: "#f59e0b", marginTop: 6 }}>
                Tie-break note: {detail.tie_break.reason}
              </div>
            )}
          </div>
        </div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <ScoreLegend compact />
          <button className="btn" onClick={downloadPdf}>Download PDF Report</button>
          <button className="btn" onClick={onBack}>Back to List</button>
        </div>
      </div>

      {/* Breakdown + Evidence Strengths/Gaps */}
      <div className="grid-2">
        <div className="card">
          <h2 style={{ fontSize: 16, fontWeight: 700, marginBottom: 14 }}>Weighted Feature Breakdown</h2>
          {(detail.breakdown || []).map((b) => (
            <ScoreBar key={b.feature} label={b.label} score={b.raw_value * 100} weight={b.weight} />
          ))}

          {detail.knockout_reasons?.length > 0 && (
            <div style={{ marginTop: 14, padding: 12, borderRadius: 8, background: "rgba(244,63,94,0.12)", border: "1px solid rgba(244,63,94,0.4)" }}>
              <div className="mono" style={{ fontSize: 11, color: "#f43f5e", fontWeight: 700, marginBottom: 4 }}>
                HARD KNOCKOUT FILTERS TRIGGERED
              </div>
              {detail.knockout_reasons.map((kr, idx) => (
                <div key={idx} style={{ fontSize: 12 }}>• {kr}</div>
              ))}
            </div>
          )}
        </div>

        <div className="card" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <h2 style={{ fontSize: 16, fontWeight: 700 }}>Evidence-Grounded Reasoning</h2>
            <span className="pill" style={{ background: "var(--accent-soft)", color: "var(--accent)" }}>
              {expl.source || "deterministic"}
            </span>
          </div>
          <p style={{ fontSize: 13, lineHeight: 1.6 }}>{expl.summary}</p>
          {expl.differentiating_note && (
            <div style={{ fontSize: 12, color: "var(--accent)", background: "var(--accent-soft)", padding: 10, borderRadius: 8 }}>
              <strong>Differentiator:</strong> {expl.differentiating_note}
            </div>
          )}

          <div>
            <div className="mono" style={{ fontSize: 11, color: "#22c55e", fontWeight: 700, marginBottom: 6 }}>
              EVIDENCED STRENGTHS
            </div>
            {(expl.strengths || []).map((s, idx) => (
              <div key={idx} style={{ fontSize: 12, marginBottom: 8, paddingLeft: 10, borderLeft: "2px solid #22c55e" }}>
                <strong>{s.claim}</strong>
                <div style={{ color: "var(--text-muted)", marginTop: 2 }}>{s.evidence}</div>
              </div>
            ))}
          </div>

          <div>
            <div className="mono" style={{ fontSize: 11, color: "#ef4444", fontWeight: 700, marginBottom: 6 }}>
              GAPS & RISKS
            </div>
            {(expl.gaps || []).map((g, idx) => (
              <div key={idx} style={{ fontSize: 12, marginBottom: 8, paddingLeft: 10, borderLeft: "2px solid #ef4444" }}>
                <strong>{g.gap}</strong>
                <div style={{ color: "var(--text-muted)", marginTop: 2 }}>{g.impact}</div>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Stage-by-Stage Pipeline Trace Timeline */}
      <div className="card">
        <h2 style={{ fontSize: 16, fontWeight: 700, marginBottom: 14 }}>Stage-by-Stage Pipeline Trace</h2>
        <PipelineTraceTimeline trace={detail.trace} />
      </div>

      {/* Side-by-Side Original File vs Parsed Structure */}
      <div className="grid-2">
        <div className="card" style={{ display: "flex", flexDirection: "column", height: 560 }}>
          <h2 style={{ fontSize: 16, fontWeight: 700, marginBottom: 10 }}>Original Resume ({detail.filename || "File"})</h2>
          <div style={{ flex: 1, border: "1px solid var(--border)", borderRadius: 8, overflow: "hidden", background: "var(--bg)" }}>
            {isImage ? (
              <img src={fileUrl} alt="Original resume" style={{ width: "100%", height: "100%", objectFit: "contain" }} />
            ) : (
              <iframe src={fileUrl} title="Original resume" style={{ width: "100%", height: "100%", border: "none" }} />
            )}
          </div>
        </div>

        <div className="card" style={{ display: "flex", flexDirection: "column", height: 560 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
            <h2 style={{ fontSize: 16, fontWeight: 700 }}>Structured Parsed View</h2>
            <div style={{ display: "flex", gap: 6 }}>
              <button className={`btn ${viewMode === "parsed" ? "btn-primary" : ""}`} style={{ padding: "5px 10px", fontSize: 11 }} onClick={() => setViewMode("parsed")}>
                Entities
              </button>
              <button className={`btn ${viewMode === "raw" ? "btn-primary" : ""}`} style={{ padding: "5px 10px", fontSize: 11 }} onClick={() => setViewMode("raw")}>
                Cleaned Text
              </button>
            </div>
          </div>

          <div style={{ flex: 1, overflowY: "auto", paddingRight: 6 }}>
            {viewMode === "raw" ? (
              <pre style={{ whiteSpace: "pre-wrap", fontSize: 12, lineHeight: 1.55 }}>{detail.extracted_text}</pre>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 12, fontSize: 12 }}>
                <div>
                  <strong className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>CONTACT & PROFILES</strong>
                  <div style={{ marginTop: 4 }}>
                    Emails: {(parsed.contact?.emails || []).join(", ") || "—"} | Phones: {(parsed.contact?.phones || []).join(", ") || "—"}
                  </div>
                  {relations.cooccurrence_profiles?.length > 0 && (
                    <div style={{ marginTop: 4, color: "var(--accent)" }}>
                      Inferred Profiles: {relations.cooccurrence_profiles.join(", ")}
                    </div>
                  )}
                </div>

                <div>
                  <strong className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                    NORMALIZED SKILLS ({(parsed.skills_normalized || []).length})
                  </strong>
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 6 }}>
                    {(parsed.skills_normalized || []).map((sk) => (
                      <span key={sk} className="pill" style={{ background: "var(--bg)", border: "1px solid var(--border)" }}>
                        {sk}
                      </span>
                    ))}
                  </div>
                </div>

                <div>
                  <strong className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                    EXPERIENCE ({parsed.total_experience_years ?? 0} MERGED YRS)
                  </strong>
                  {(parsed.experience || []).map((exp, idx) => (
                    <div key={idx} style={{ background: "var(--bg)", padding: 10, borderRadius: 8, marginTop: 6, border: "1px solid var(--border)" }}>
                      <strong>{exp.title || "Role"}</strong> {exp.company ? `@ ${exp.company}` : ""}{" "}
                      <span className="mono" style={{ color: "var(--text-muted)", fontSize: 11 }}>
                        ({exp.date_raw || "dates N/A"})
                      </span>
                      <ul style={{ marginTop: 6, paddingLeft: 18 }}>
                        {(exp.bullets || []).slice(0, 4).map((b, bi) => <li key={bi}>{b}</li>)}
                      </ul>
                    </div>
                  ))}
                </div>

                <div>
                  <strong className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>EDUCATION</strong>
                  {(parsed.education || []).map((edu, idx) => (
                    <div key={idx} style={{ marginTop: 4 }}>
                      {edu.degree} {edu.field ? `in ${edu.field}` : ""} — {edu.institution || "Institution N/A"} ({edu.year || "—"})
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
