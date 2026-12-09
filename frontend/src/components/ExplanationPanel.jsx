import { useState } from "react";
import client from "../api/client";
import { clampPct, getScoreColor } from "../utils/scoreColors";

// Renders the structured explanation from GET /api/resumes/results/{id} (see backend/BULK_PROCESSING_API.md).
// Every new field is optional, so the older explanation shape still renders.

function stripQuotes(s) {
  return String(s ?? "").trim().replace(/^[\s"\u0027\u201C\u201D\u2018\u2019\u00AB\u00BB]+/, "").replace(/[\s"\u0027\u201C\u201D\u2018\u2019\u00AB\u00BB]+$/, "");
}


const pretty = (k) => String(k).replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
const isEmpty = (v) =>
  v === null || v === undefined || v === "" || (Array.isArray(v) && v.length === 0) ||
  (typeof v === "object" && !Array.isArray(v) && Object.keys(v).length === 0);

function factValue(v) {
  if (v === null || v === undefined || v === "") return "—";
  if (Array.isArray(v)) return v.length ? v.map(factValue).join(", ") : "—";
  if (typeof v === "object") return Object.entries(v).filter(([, x]) => !isEmpty(x)).map(([k, x]) => `${pretty(k)}: ${factValue(x)}`).join(" · ") || "—";
  if (typeof v === "boolean") return v ? "Yes" : "No";
  return String(v);
}

export function SourceBadge({ source }) {
  if (!source) return null;
  const s = String(source).toLowerCase();
  if (s === "local" || s === "local_evidence" || s === "deterministic" || s === "deterministic_fallback")
    return <span className="source-badge local" title="Generated locally from resume evidence">● Local</span>;
  if (s === "hybrid" || s === "hybrid_ollama")
    return <span className="source-badge hybrid" title="Local evidence, polished by the local language model">◆ Hybrid · Local LLM</span>;
  if (s === "ollama") return <span className="source-badge hybrid">◆ Ollama</span>;
  return <span className="source-badge other">{source}</span>;
}

const yearsText = (v) => (v === null || v === undefined || v === "" ? null : `${Number(v).toFixed(1)} yrs`);

function Fact({ k, v }) {
  if (isEmpty(v)) return null;
  return (
    <div className="fact">
      <div className="fact-k">{k}</div>
      <div className="fact-v">{v}</div>
    </div>
  );
}

function FactsBlock({ facts }) {
  if (!facts) return null;
  if (Array.isArray(facts)) {
    return (
      <div className="fact-grid">
        {facts.map((f, i) => <Fact key={i} k={typeof f === "object" ? f.label || f.key || `Fact ${i + 1}` : `Fact ${i + 1}`} v={factValue(typeof f === "object" ? f.value ?? f.text : f)} />)}
      </div>
    );
  }
  if (typeof facts !== "object") return null;

  const known = new Set([
    "candidate_name", "total_experience_years", "relevant_experience_years", "current_title", "current_company", "roles",
    "companies", "avg_tenure_months", "seniority", "education", "highest_degree_level", "certifications",
    "skills_with_years", "achievements", "projects", "employment_gaps",
  ]);
  const current = [facts.current_title, facts.current_company].filter(Boolean).join(" @ ");
  const edu = (facts.education || []).map((e) =>
    typeof e === "string" ? e : [e.degree, e.field ? `in ${e.field}` : "", e.institution ? `— ${e.institution}` : "", e.year ? `(${e.year})` : ""].filter(Boolean).join(" ")
  );
  const others = Object.entries(facts).filter(([k, v]) => !known.has(k) && !isEmpty(v));

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div className="fact-grid">
        <Fact k="Total experience" v={yearsText(facts.total_experience_years)} />
        <Fact k="Relevant experience" v={yearsText(facts.relevant_experience_years)} />
        <Fact k="Current role" v={current} />
        <Fact k="Seniority" v={facts.seniority ? pretty(facts.seniority) : null} />
        <Fact k="Avg tenure" v={facts.avg_tenure_months != null ? `${Math.round(facts.avg_tenure_months)} months` : null} />
        <Fact k="Education" v={edu.length ? edu.join("; ") : null} />
        <Fact k="Certifications" v={factValue(facts.certifications) !== "—" ? factValue(facts.certifications) : null} />
        {others.map(([k, v]) => <Fact key={k} k={pretty(k)} v={factValue(v)} />)}
      </div>

      {facts.roles?.length > 0 && (
        <div>
          <div className="sub-k">ROLES</div>
          <div className="role-list">
            {facts.roles.map((r, i) => (
              <div key={i} className="role-row">
                <span className="role-title">{r.title || "Role"}{r.company ? <span className="role-co"> @ {r.company}</span> : null}</span>
                <span className="mono role-meta">
                  {r.dates || ""}
                  {r.duration_months ? `${r.dates ? " · " : ""}${Math.round(r.duration_months)} mo` : ""}
                  {r.is_current ? " · current" : ""}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {facts.skills_with_years?.length > 0 && (
        <div>
          <div className="sub-k">SKILLS (YEARS · EVIDENCE)</div>
          <div className="chip-wrap">
            {facts.skills_with_years.map((s, i) => (
              <span key={i} className={`skill-chip ${s.evidenced ? "ev" : ""}`} title={`${s.evidenced ? "Shown in work/projects" : "Listed only"}${s.recent ? " · recent" : ""}`}>
                {s.skill}
                {s.years ? <b className="mono">{Number(s.years).toFixed(1)}y</b> : null}
                {s.evidenced ? <i aria-hidden="true">✓</i> : null}
              </span>
            ))}
          </div>
        </div>
      )}

      {facts.achievements?.length > 0 && (
        <div>
          <div className="sub-k">QUANTIFIED ACHIEVEMENTS</div>
          <ul className="mini-list">
            {facts.achievements.map((a, i) => (
              <li key={i}>
                {a.metric ? <span className="pill metric">{a.metric}</span> : null} {a.text}
              </li>
            ))}
          </ul>
        </div>
      )}

      {(facts.projects?.length > 0 || facts.employment_gaps?.length > 0) && (
        <div className="fact-grid">
          <Fact k="Projects" v={facts.projects?.length ? facts.projects.join(", ") : null} />
          <Fact
            k="Employment gaps"
            v={facts.employment_gaps?.length
              ? facts.employment_gaps.map((g) => `${g.gap_months} mo (${g.start_date} → ${g.end_date})`).join(", ")
              : null}
          />
        </div>
      )}
    </div>
  );
}

function PolishButton({ detail, onPolished }) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(null); // {kind:'ok'|'info'|'err', text}
  const resumeId = detail?.resume_id;
  if (!resumeId) return null;

  const run = async () => {
    setBusy(true);
    setMsg(null);
    try {
      const qs = detail.job_id ? `?job_id=${encodeURIComponent(detail.job_id)}` : "";
      const res = await client.post(`/resumes/${encodeURIComponent(resumeId)}/explain/polish${qs}`);
      const d = res.data || {};
      if ((d.llm_available ?? d.ollama_available) === false) {
        setMsg({ kind: "info", text: "No local language model is available, so the local evidence-based summary is kept. Run backend/scripts/download_model.py (or start Ollama) to enable polishing." });
      } else if (d.polished) {
        setMsg({ kind: "ok", text: `Summary polished by ${d.provider === "ollama" ? "Ollama" : "the local model"}. Scores and decisions are unchanged.` });
      } else {
        setMsg({ kind: "info", text: "The model didn't return a usable rewrite, so the local summary is kept." });
      }
      onPolished?.(d);
    } catch (e) {
      const st = e?.response?.status;
      setMsg({
        kind: "err",
        text: st === 404
          ? "This candidate has no scored result to polish yet."
          : e?.response?.data?.detail || "Could not reach the polish service.",
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="polish-ctl">
      <button type="button" className="btn btn-polish" onClick={run} disabled={busy} title="Rewrite this candidate's summary with the local language model">
        {busy ? <><span className="spinner-small" /> Polishing…</> : "✦ AI polish"}
      </button>
      {msg && <div className={`polish-msg ${msg.kind}`} role="status">{msg.text}</div>}
    </div>
  );
}

export function ExplanationPanel({ detail, onPolished }) {
  const expl = detail?.explanation || {};
  const source = expl.explanation_source ?? detail?.explanation_source ?? expl.source;
  const strengths = expl.strengths ?? detail?.strengths ?? [];
  const gaps = expl.gaps ?? detail?.gaps ?? [];
  const facts = expl.facts ?? detail?.facts;
  const risks = expl.risk_flags ?? detail?.risk_flags ?? [];
  // Employment gaps are reported both in "gaps" and in "risk_flags"; show them once, in Risk flags (with severity).
  const riskText = (Array.isArray(risks) ? risks : []).map((r) => `${r?.flag ?? ""} ${r?.detail ?? ""} ${r?.impact ?? ""}`.toLowerCase());
  const visibleGaps = (Array.isArray(gaps) ? gaps : []).filter((g) => {
    if (!riskText.length) return true;
    const txt = (typeof g === "string" ? g : `${g?.gap ?? ""}`).toLowerCase();
    const isGapEntry = /gap/.test(txt) || /risk flag/.test(String(g?.impact ?? "").toLowerCase());
    if (!isGapEntry) return true;
    return !riskText.some((rt) => /gap/.test(rt) && (rt.includes(txt) || txt.split(/[(),]/).some((part) => part.trim().length > 6 && rt.includes(part.trim()))));
  });
  const summary = expl.summary ?? detail?.summary;
  const localSummary = expl.local_summary;
  const showLocal = localSummary && summary && localSummary.trim() !== summary.trim();
  const [view, setView] = useState("current");

  return (
    <div className="card" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
        <h2 style={{ fontSize: 17, fontWeight: 700 }}>Evidence-Grounded Reasoning</h2>
        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          <SourceBadge source={source} />
        </div>
      </div>

      {showLocal && (
        <div className="view-toggle" role="group" aria-label="Summary version" style={{ alignSelf: "flex-start" }}>
          <button className={view === "current" ? "on" : ""} aria-pressed={view === "current"} onClick={() => setView("current")}>Polished</button>
          <button className={view === "local" ? "on" : ""} aria-pressed={view === "local"} onClick={() => setView("local")}>Local original</button>
        </div>
      )}
      <div className="summary-block">{(showLocal && view === "local" ? localSummary : summary) || "No summary available."}</div>

      <PolishButton detail={detail} onPolished={onPolished} />

      {expl.differentiating_note && (
        <div style={{ fontSize: 12, color: "var(--accent)", background: "var(--accent-soft)", padding: 10, borderRadius: 10 }}>
          <strong>Differentiator:</strong> {expl.differentiating_note}
        </div>
      )}

      {facts && (
        <div>
          <div className="mono sec-k">KEY FACTS</div>
          <FactsBlock facts={facts} />
        </div>
      )}

      <div>
        <div className="mono sec-k" style={{ color: "#34d399" }}>EVIDENCED STRENGTHS</div>
        <div className="list-good">
          {strengths.length === 0 && <div style={{ color: "var(--text-muted)" }}>None recorded.</div>}
          {strengths.map((s, idx) => (
            <div key={idx}>
              {typeof s === "string" ? s : (
                <>
                  <strong>{s.claim}</strong>
                  <div style={{ color: "var(--text-muted)", marginTop: 2 }}>{s.evidence}</div>
                </>
              )}
            </div>
          ))}
        </div>
      </div>

      <div>
        <div className="mono sec-k" style={{ color: "#fb7185" }}>GAPS</div>
        <div className="list-bad">
          {visibleGaps.length === 0 && <div style={{ color: "var(--text-muted)" }}>None recorded.</div>}
          {visibleGaps.map((g, idx) => (
            <div key={idx}>
              {typeof g === "string" ? g : (
                <>
                  <strong>{g.gap}</strong>
                  <div style={{ color: "var(--text-muted)", marginTop: 2 }}>{g.impact}</div>
                </>
              )}
            </div>
          ))}
        </div>
      </div>

      {Array.isArray(risks) && risks.length > 0 && (
        <div>
          <div className="mono sec-k" style={{ color: "#fbbf24" }}>RISK FLAGS</div>
          <div className="risk-list">
            {risks.map((r, i) => {
              const sev = String(r.severity || "low").toLowerCase();
              return (
                <div key={i} className={`risk-item sev-${sev}`}>
                  <span className="risk-flag">{pretty(r.flag || "flag")}</span>
                  <span className={`sev sev-${sev}`}>{sev}</span>
                  {r.detail && <span className="risk-detail">{r.detail}</span>}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}

function evidenceList(ev) {
  if (!ev) return [];
  if (typeof ev === "string") return [{ text: ev }];
  if (Array.isArray(ev)) return ev.map((e) => (typeof e === "string" ? { text: e } : e)).filter((e) => e && e.text);
  if (typeof ev === "object" && ev.text) return [ev];
  return [];
}

export function RequirementsMatch({ detail }) {
  const reqs = detail?.explanation?.requirements_match ?? detail?.requirements_match;
  if (!Array.isArray(reqs) || reqs.length === 0) return null;
  const ms = detail?.explanation?.match_summary ?? detail?.match_summary;
  const count = (st) => reqs.filter((r) => r.status === st).length;
  const order = { must: 0, core: 1, nice: 2 };
  const sorted = [...reqs].sort((a, b) => (order[a.priority] ?? 3) - (order[b.priority] ?? 3));
  const prio = (p) => (p === "must" ? ["must", "must-have"] : p === "core" ? ["core", "core"] : ["nice", "nice-to-have"]);

  return (
    <div className="card">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, flexWrap: "wrap", marginBottom: 14 }}>
        <h2 style={{ fontSize: 17, fontWeight: 700 }}>Requirement-by-Requirement Match</h2>
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
          {ms?.coverage_pct != null && <span className="chip cov">coverage {Number(ms.coverage_pct).toFixed(1)}%</span>}
          <span className="chip met">✓ {count("met")} met</span>
          <span className="chip partial">◐ {count("partial")} partial</span>
          <span className="chip missing">✕ {count("missing")} missing</span>
        </div>
      </div>

      {ms && (
        <div className="match-summary">
          {ms.must_total != null && (
            <div className="ms-tile"><span className="ms-k">Must-have</span><b className="mono">{ms.must_met ?? 0}<small>/{ms.must_total}</small></b><span className="ms-s">{ms.must_partial ? `${ms.must_partial} partial · ` : ""}{ms.must_missing ?? 0} missing</span></div>
          )}
          {ms.core_total > 0 && (
            <div className="ms-tile"><span className="ms-k">Core</span><b className="mono">{ms.core_met ?? 0}<small>/{ms.core_total}</small></b></div>
          )}
          {ms.nice_total != null && (
            <div className="ms-tile"><span className="ms-k">Nice-to-have</span><b className="mono">{ms.nice_met ?? 0}<small>/{ms.nice_total}</small></b></div>
          )}
          {ms.semantic != null && (
            <div className="ms-tile"><span className="ms-k">Semantic matching</span><b className="mono" style={{ fontSize: 14 }}>{ms.semantic ? "On" : "Off"}</b></div>
          )}
        </div>
      )}

      <div className="req-list">
        {sorted.map((r, i) => {
          const st = r.status || "missing";
          const pct = r.score != null ? clampPct(r.score <= 1 ? r.score * 100 : r.score) : null;
          const evs = evidenceList(r.evidence);
          const [pc, pl] = prio(r.priority);
          return (
            <div key={r.id || i} className={`req-item st-${st}`}>
              <div className="req-head">
                <span className="req-name">{r.requirement}</span>
                {r.kind && <span className="mono req-kind">{r.kind}</span>}
                {r.priority && <span className={`chip ${pc}`}>{pl}</span>}
                <span className={`chip ${st}`}>{st === "met" ? "✓ met" : st === "partial" ? "◐ partial" : "✕ missing"}</span>
                {pct != null && (
                  <span className="mono" style={{ fontSize: 11, color: getScoreColor(pct), fontWeight: 700 }}>{pct.toFixed(0)}%</span>
                )}
              </div>
              {pct != null && (
                <div className="bar" aria-hidden="true">
                  <div style={{ width: `${pct}%`, height: "100%", borderRadius: 999, background: getScoreColor(pct), boxShadow: `0 0 8px ${getScoreColor(pct)}` }} />
                </div>
              )}
              {evs.map((e, j) => (
                <blockquote key={j} className="req-evidence">
                  “{stripQuotes(e.text)}”
                  {(e.section || e.source) && <cite className="mono"> — {[e.section, e.source && e.source !== e.section ? e.source : null].filter(Boolean).join(" · ")}</cite>}
                </blockquote>
              ))}
              {r.note && <div className="req-note">{r.note}</div>}
            </div>
          );
        })}
      </div>
    </div>
  );
}
