import { useState } from "react";
import client from "../api/client";
import { DecisionBadge, ScoreBar, ScoreLegend, ScoreRing } from "../components/ScoreVisuals";

export default function ResumePrepPage() {
  const [targetRole, setTargetRole] = useState("");
  const [jdText, setJdText] = useState("");
  const [inputMode, setInputMode] = useState("file"); // file | text
  const [file, setFile] = useState(null);
  const [resumeText, setResumeText] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState(null);

  const handleAnalyze = async (e) => {
    e.preventDefault();
    setError("");
    if (!jdText.trim()) {
      setError("Please enter a target job description.");
      return;
    }
    if (inputMode === "file" && !file) {
      setError("Please upload your resume file or switch to Paste Text.");
      return;
    }
    if (inputMode === "text" && !resumeText.trim()) {
      setError("Please paste your resume text.");
      return;
    }

    setLoading(true);
    const fd = new FormData();
    fd.append("jd_text", jdText);
    fd.append("target_role", targetRole);
    if (inputMode === "file" && file) {
      fd.append("file", file);
    } else {
      fd.append("resume_text", resumeText);
    }

    try {
      const res = await client.post("/prep/analyze", fd);
      setResult(res.data);
    } catch (err) {
      setError(err?.response?.data?.detail || "Resume Prep analysis failed.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 20 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12 }}>
        <div>
          <h1 style={{ fontSize: 22, fontWeight: 700 }}>Resume Preparation & Score Simulator</h1>
          <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
            Uses the exact screening engine to diagnose gaps, rewrite weak bullets, and simulate real counterfactual score gains.
          </div>
        </div>
        <ScoreLegend compact />
      </div>

      <div className="grid-2">
        <form className="card" onSubmit={handleAnalyze} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <h2 style={{ fontSize: 16, fontWeight: 700 }}>Your Resume & Target Job</h2>
          <input
            className="input"
            value={targetRole}
            onChange={(e) => setTargetRole(e.target.value)}
            placeholder="Target Role (e.g. ML Engineer)"
          />
          <textarea
            className="textarea"
            rows={6}
            value={jdText}
            onChange={(e) => setJdText(e.target.value)}
            placeholder="Paste the target job description..."
          />

          <div style={{ display: "flex", gap: 8 }}>
            <button type="button" className={`btn ${inputMode === "file" ? "btn-primary" : ""}`} onClick={() => setInputMode("file")}>
              Upload File
            </button>
            <button type="button" className={`btn ${inputMode === "text" ? "btn-primary" : ""}`} onClick={() => setInputMode("text")}>
              Paste Resume Text
            </button>
          </div>

          {inputMode === "file" ? (
            <input
              type="file"
              accept=".pdf,.docx,.jpg,.jpeg,.png,.webp,.tiff,.tif"
              className="input"
              onChange={(e) => setFile(e.target.files?.[0] || null)}
            />
          ) : (
            <textarea
              className="textarea"
              rows={8}
              value={resumeText}
              onChange={(e) => setResumeText(e.target.value)}
              placeholder="Paste your resume text here..."
            />
          )}

          {error && <div style={{ color: "#ef4444", fontSize: 12 }}>{error}</div>}
          <button className="btn btn-primary" type="submit" disabled={loading}>
            {loading ? "Simulating..." : "Analyze & Simulate Improvements"}
          </button>
        </form>

        {/* Results Panel */}
        <div className="card" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          {!result ? (
            <div style={{ color: "var(--text-muted)", textAlign: "center", marginTop: 80, fontSize: 13 }}>
              Submit your resume and target job description to get your real score breakdown, missing keywords, bullet rewrites, and simulated score gains.
            </div>
          ) : (
            <>
              <div style={{ display: "flex", alignItems: "center", gap: 16, flexWrap: "wrap" }}>
                <ScoreRing score={result.final_score} size={92} label="Current" />
                <div>
                  <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <h2 style={{ fontSize: 18, fontWeight: 700 }}>{result.parsed_summary?.candidate_name || "Your Resume"}</h2>
                    <DecisionBadge decision={result.decision} />
                  </div>
                  <div className="mono" style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
                    {result.parsed_summary?.experience_years ?? 0} merged yrs • {result.parsed_summary?.skills_count ?? 0} skills • {result.parsed_summary?.achievements_count ?? 0} metrics
                  </div>
                  {result.knockout_reasons?.length > 0 && (
                    <div style={{ fontSize: 12, color: "#f43f5e", marginTop: 4 }}>
                      Knockout: {result.knockout_reasons.join("; ")}
                    </div>
                  )}
                </div>
              </div>

              <div>
                {(result.breakdown || []).map((b) => (
                  <ScoreBar key={b.feature} label={b.label} score={b.raw_value * 100} weight={b.weight} />
                ))}
              </div>
            </>
          )}
        </div>
      </div>

      {result && (
        <>
          {/* What Would Raise Your Score (Real Engine Simulations) */}
          <div className="card">
            <h2 style={{ fontSize: 16, fontWeight: 700, marginBottom: 12 }}>
              What Would Raise Your Score (Engine-Simulated Gains)
            </h2>
            {result.what_raises_your_score?.length === 0 ? (
              <div style={{ fontSize: 13, color: "var(--text-muted)" }}>Your profile is already well aligned with the target requirements.</div>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                {result.what_raises_your_score.map((item, idx) => (
                  <div
                    key={idx}
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: 12,
                      padding: 12,
                      borderRadius: 8,
                      background: "var(--bg)",
                      border: "1px solid var(--border)",
                      flexWrap: "wrap",
                    }}
                  >
                    <div>
                      <span className="pill" style={{ background: "var(--accent-soft)", color: "var(--accent)", marginRight: 8 }}>
                        {item.category}
                      </span>
                      <span style={{ fontSize: 13 }}>{item.action}</span>
                    </div>
                    <div className="mono" style={{ fontWeight: 700, color: "#22c55e" }}>
                      +{item.estimated_gain_pct.toFixed(2)}% → {item.projected_score_pct.toFixed(2)}%
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="grid-2">
            {/* Missing Keywords */}
            <div className="card">
              <h2 style={{ fontSize: 16, fontWeight: 700, marginBottom: 12 }}>Missing Keywords & Skills</h2>
              <div style={{ marginBottom: 12 }}>
                <div className="mono" style={{ fontSize: 11, color: "#ef4444", marginBottom: 6 }}>MUST-HAVE MISSING</div>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                  {(result.missing_keywords?.must_have || []).length === 0 ? (
                    <span style={{ fontSize: 12, color: "#22c55e" }}>None missing</span>
                  ) : (
                    result.missing_keywords.must_have.map((s) => (
                      <span key={s} className="pill" style={{ border: "1px solid #ef4444", color: "#ef4444" }}>{s}</span>
                    ))
                  )}
                </div>
              </div>
              <div>
                <div className="mono" style={{ fontSize: 11, color: "#f59e0b", marginBottom: 6 }}>PREFERRED MISSING</div>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                  {(result.missing_keywords?.preferred || []).length === 0 ? (
                    <span style={{ fontSize: 12, color: "#22c55e" }}>None missing</span>
                  ) : (
                    result.missing_keywords.preferred.map((s) => (
                      <span key={s} className="pill" style={{ border: "1px solid #f59e0b", color: "#f59e0b" }}>{s}</span>
                    ))
                  )}
                </div>
              </div>
            </div>

            {/* Section-by-Section + Grammar/ATS Issues */}
            <div className="card">
              <h2 style={{ fontSize: 16, fontWeight: 700, marginBottom: 12 }}>Section Suggestions & ATS Health</h2>
              {Object.entries(result.section_suggestions || {}).map(([sec, tips]) => (
                <div key={sec} style={{ marginBottom: 10 }}>
                  <div className="mono" style={{ fontSize: 11, color: "var(--accent)", textTransform: "uppercase" }}>{sec}</div>
                  {tips.map((t, i) => <div key={i} style={{ fontSize: 12, marginTop: 2 }}>• {t}</div>)}
                </div>
              ))}
              {(result.grammar_and_ats_issues?.writing_issues || []).concat(result.grammar_and_ats_issues?.ats_missing || []).map((iss, i) => (
                <div key={i} style={{ fontSize: 12, color: "#f59e0b", marginTop: 4 }}>⚠ {iss}</div>
              ))}
            </div>
          </div>

          {/* Weak Bullet Rewrites */}
          {result.weak_bullet_rewrites?.length > 0 && (
            <div className="card">
              <h2 style={{ fontSize: 16, fontWeight: 700, marginBottom: 12 }}>Weak Bullet Rewrites (Action + Task + Metric)</h2>
              <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                {result.weak_bullet_rewrites.map((b, idx) => (
                  <div key={idx} style={{ background: "var(--bg)", border: "1px solid var(--border)", borderRadius: 8, padding: 12 }}>
                    <div className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>{b.context} • Issue: {b.why_weak}</div>
                    <div style={{ fontSize: 12, color: "#ef4444", marginTop: 6 }}>Before: {b.original}</div>
                    <div style={{ fontSize: 13, color: "#22c55e", marginTop: 4, fontWeight: 600 }}>After: {b.suggested_rewrite}</div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
