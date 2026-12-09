import { useEffect, useRef, useState } from "react";
import client, { API_BASE_URL } from "../api/client";
import CompareModal from "../components/CompareModal";
import { DecisionBadge, ScoreBadge, ScoreLegend, ScoreRing } from "../components/ScoreVisuals";

const PAGE_SIZE = 10;

/** Page numbers with ellipses, e.g. 1 … 4 5 6 … 20 */
function pageWindow(current, total) {
  if (total <= 7) return Array.from({ length: total }, (_, i) => i + 1);
  const set = new Set([1, total, current - 1, current, current + 1]);
  if (current <= 3) [2, 3, 4].forEach((n) => set.add(n));
  if (current >= total - 2) [total - 3, total - 2, total - 1].forEach((n) => set.add(n));
  const nums = [...set].filter((n) => n >= 1 && n <= total).sort((a, b) => a - b);
  const out = [];
  nums.forEach((n, i) => {
    if (i > 0 && n - nums[i - 1] > 1) out.push("…");
    out.push(n);
  });
  return out;
}

export default function RankedPage({ activeJobId, jobs, onSelectJob, onOpenCandidate }) {
  const [data, setData] = useState({ resumes: [], total: 0, page: 1, total_pages: 1 });
  const [page, setPage] = useState(1);
  const [decision, setDecision] = useState("all");
  const [search, setSearch] = useState("");
  const [sortBy, setSortBy] = useState("rank");
  const [loading, setLoading] = useState(true);
  const [topNCount, setTopNCount] = useState(1);
  const [topNResult, setTopNResult] = useState(null);
  const [compareIds, setCompareIds] = useState([]);
  const [showCompare, setShowCompare] = useState(false);
  const [view, setView] = useState(() => localStorage.getItem("ranked_view") || "table");
  const tableScrollRef = useRef(null);
  const pagerRef = useRef(null);

  // Keep the table (not the page) as the scroll area: size it to the space left below it in the viewport.
  useEffect(() => {
    const fit = () => {
      const el = tableScrollRef.current;
      if (!el) return;
      const top = el.getBoundingClientRect().top + window.scrollY;
      const pagerH = pagerRef.current ? pagerRef.current.getBoundingClientRect().height + 16 : 0;
      const parent = el.closest(".page-container") || el.parentElement;
      const bottomPad = parent ? parseFloat(getComputedStyle(parent).paddingBottom) || 0 : 0;
      const avail = window.innerHeight - top - pagerH - bottomPad - 2;
      el.style.maxHeight = `${Math.max(170, Math.floor(avail))}px`;
    };
    fit();
    window.addEventListener("resize", fit);
    return () => { window.removeEventListener("resize", fit); };
  }, [view, loading, topNResult, data.total_pages]);

  // New page / filter -> back to the top of the table
  useEffect(() => {
    if (tableScrollRef.current) tableScrollRef.current.scrollTop = 0;
  }, [page, decision, sortBy, activeJobId, view]);

  const changeView = (v) => {
    setView(v);
    localStorage.setItem("ranked_view", v);
  };

  const loadList = async () => {
    setLoading(true);
    try {
      const params = new URLSearchParams({
        page: String(page),
        page_size: String(PAGE_SIZE),
        sort_by: sortBy,
      });
      if (activeJobId) params.set("job_id", activeJobId);
      if (decision !== "all") params.set("decision", decision);
      if (search.trim()) params.set("search", search.trim());

      const res = await client.get(`/resumes?${params.toString()}`);
      setData(res.data);
    } catch (e) {
      console.error("Failed to fetch ranked list", e);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadList();
  }, [activeJobId, page, decision, sortBy]);

  useEffect(() => {
    if (!activeJobId) {
      setTopNResult(null);
      return;
    }
    client
      .get(`/jobs/${encodeURIComponent(activeJobId)}/top-n?n=${topNCount}`)
      .then((res) => setTopNResult(res.data))
      .catch(() => setTopNResult(null));
  }, [activeJobId, topNCount, data.total]);

  const toggleCompare = (rid) => {
    setCompareIds((prev) =>
      prev.includes(rid) ? prev.filter((x) => x !== rid) : prev.length < 3 ? [...prev, rid] : prev
    );
  };

  const handleDelete = async (rid) => {
    await client.delete(`/resumes/${rid}`);
    loadList();
  };

  const handleClearAll = async () => {
    await client.delete("/resumes");
    setCompareIds([]);
    loadList();
  };

  const exportCsv = () => {
    const headers = ["Rank", "Resume ID", "Candidate", "Score %", "Percentile", "Decision", "Experience Yrs", "Extraction", "Tie Break"];
    const rows = data.resumes.map((r) => [
      r.rank ?? "",
      r.resume_id,
      `"${(r.candidate_name || "").replace(/"/g, '""')}"`,
      r.final_score ?? "",
      r.percentile ?? "",
      r.decision ?? r.status,
      r.experience_years ?? "",
      r.extraction_method ?? "",
      `"${(r.tie_break?.reason || "").replace(/"/g, '""')}"`,
    ]);
    const csv = [headers.join(","), ...rows.map((x) => x.join(","))].join("\n");
    const blob = new Blob([csv], { type: "text/csv" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `ranked_candidates_${activeJobId || "all"}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const jsonExportUrl = `${API_BASE_URL}/export/json${activeJobId ? `?job_id=${encodeURIComponent(activeJobId)}` : ""}`;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 12 }}>
        <div>
          <h1 style={{ fontSize: 22, fontWeight: 700 }}>Ranked Candidates</h1>
          <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
            Strict deterministic ranking with tie-break cascade, hard-filter separation, and paginated SQLite reads.
          </div>
        </div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <ScoreLegend compact />
          <div className="view-toggle" role="group" aria-label="Result layout">
            <button className={view === "table" ? "on" : ""} aria-pressed={view === "table"} onClick={() => changeView("table")}>Table</button>
            <button className={view === "cards" ? "on" : ""} aria-pressed={view === "cards"} onClick={() => changeView("cards")}>Cards</button>
          </div>
          {compareIds.length >= 2 && (
            <button className="btn btn-primary" onClick={() => setShowCompare(true)}>
              Compare ({compareIds.length})
            </button>
          )}
          <button className="btn" onClick={exportCsv} disabled={data.resumes.length === 0}>Export CSV</button>
          <a className="btn" href={jsonExportUrl} style={{ textDecoration: "none" }}>Export JSON</a>
          <button className="btn btn-danger" onClick={handleClearAll} disabled={data.total === 0}>Clear All</button>
        </div>
      </div>

      {/* Top-N Winner Banner */}
      {topNResult && topNResult.selected?.length > 0 && (
        <div
          className="card"
          style={{
            borderColor: "rgba(34,197,94,0.45)",
            background: "rgba(34,197,94,0.06)",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 12,
          }}
        >
          <div>
            <div className="mono" style={{ fontSize: 11, color: "#22c55e", fontWeight: 700 }}>
              TOP {topNCount} SELECTION (MARGIN: +{topNResult.winning_margin.toFixed(2)}%)
            </div>
            <div style={{ fontSize: 14, fontWeight: 600, marginTop: 4 }}>
              {topNResult.selected.map((s, idx) => (
                <span key={s.resume_id} style={{ marginRight: 14 }}>
                  #{idx + 1}{" "}
                  <button
                    onClick={() => onOpenCandidate(s.resume_id)}
                    style={{ background: "none", border: "none", color: "var(--accent)", fontWeight: 700, cursor: "pointer", textDecoration: "underline" }}
                  >
                    {s.candidate_name || s.resume_id}
                  </button>{" "}
                  ({Number(s.final_score).toFixed(2)}%)
                </span>
              ))}
            </div>
            <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>{topNResult.winning_reason}</div>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <span className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>Pick Top N:</span>
            <select
              className="select"
              style={{ width: 78 }}
              value={topNCount}
              onChange={(e) => setTopNCount(Number(e.target.value))}
            >
              {[1, 3, 5, 10].map((n) => (
                <option key={n} value={n}>N={n}</option>
              ))}
            </select>
          </div>
        </div>
      )}

      {/* Filter & Search Bar */}
      <div className="card" style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" }}>
        <select
          className="select"
          style={{ width: 210 }}
          value={activeJobId || ""}
          onChange={(e) => {
            setPage(1);
            onSelectJob(e.target.value || null);
          }}
        >
          <option value="">All Jobs</option>
          {jobs.map((j) => (
            <option key={j.job_id} value={j.job_id}>
              {(j.title || j.job_id).slice(0, 28)} ({j.candidate_count})
            </option>
          ))}
        </select>

        <select
          className="select"
          style={{ width: 165 }}
          value={decision}
          onChange={(e) => {
            setPage(1);
            setDecision(e.target.value);
          }}
        >
          <option value="all">All Decisions</option>
          <option value="SHORTLISTED">Shortlisted</option>
          <option value="REVIEW">Review</option>
          <option value="REJECTED">Rejected</option>
          <option value="FILTERED_OUT">Filtered Out (Knockout)</option>
          <option value="error">Errors</option>
        </select>

        <select className="select" style={{ width: 175 }} value={sortBy} onChange={(e) => { setPage(1); setSortBy(e.target.value); }}>
          <option value="rank">Sort: Strict Rank</option>
          <option value="score_desc">Sort: Score High-Low</option>
          <option value="score_asc">Sort: Score Low-High</option>
          <option value="recent">Sort: Most Recent</option>
        </select>

        <div style={{ display: "flex", gap: 6, flex: 1, minWidth: 200 }}>
          <input
            className="input"
            placeholder="Search candidate name, ID, filename..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                setPage(1);
                loadList();
              }
            }}
          />
          <button className="btn" onClick={() => { setPage(1); loadList(); }}>Search</button>
        </div>
      </div>

      {/* Paginated Candidate Table (scrolls inside itself; sticky header) */}
      <div className="card ranked-table-card" ref={tableScrollRef}>
        {loading ? (
          <div style={{ padding: 40, textAlign: "center", color: "var(--text-muted)" }}>Loading candidates...</div>
        ) : data.resumes.length === 0 ? (
          <div style={{ padding: 40, textAlign: "center", color: "var(--text-muted)" }}>
            No candidates match these filters.
          </div>
        ) : view === "cards" ? (
          <div className="cand-grid" style={{ padding: 16 }}>
            {data.resumes.map((r) => (
              <div key={r.resume_id} className="card cand-card">
                <div className="cand-top">
                  <ScoreRing score={r.final_score ?? 0} size={72} label="Match" />
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div className="cand-rank">{r.rank ? `RANK #${r.rank}` : "UNRANKED"}</div>
                    <button className="cand-name" onClick={() => onOpenCandidate(r.resume_id)}>
                      {r.candidate_name || "Unknown"}
                    </button>
                    <div className="mono" style={{ fontSize: 10, color: "var(--text-muted)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {r.resume_id} {r.filename ? `• ${r.filename}` : ""}
                    </div>
                  </div>
                </div>
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
                  <DecisionBadge decision={r.decision || r.status} />
                  {r.tie_break?.near_tie && (
                    <span className="pill" style={{ background: "rgba(245,158,11,0.16)", color: "#fbbf24" }}>Near Tie</span>
                  )}
                  <span className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                    {r.experience_years ? `${r.experience_years}y exp` : ""}
                    {r.percentile !== null && r.percentile !== undefined ? ` • ${r.percentile.toFixed(1)}th pct` : ""}
                  </span>
                </div>
                {r.knockout_reasons?.length > 0 && (
                  <div style={{ fontSize: 11, color: "#fb7185" }}>{r.knockout_reasons[0]}</div>
                )}
                <div style={{ display: "flex", gap: 8, alignItems: "center", justifyContent: "space-between" }}>
                  <label style={{ display: "flex", gap: 6, alignItems: "center", fontSize: 12, color: "var(--text-muted)" }}>
                    <input
                      type="checkbox"
                      checked={compareIds.includes(r.resume_id)}
                      onChange={() => toggleCompare(r.resume_id)}
                      disabled={!compareIds.includes(r.resume_id) && compareIds.length >= 3}
                    />
                    Compare
                  </label>
                  <div style={{ display: "flex", gap: 6 }}>
                    <button className="btn" style={{ padding: "5px 9px", fontSize: 11 }} onClick={() => onOpenCandidate(r.resume_id)}>Inspect</button>
                    <button className="btn btn-danger" style={{ padding: "5px 9px", fontSize: 11 }} onClick={() => handleDelete(r.resume_id)}>Del</button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <table className="data-table">
            <thead>
              <tr>
                <th>Cmp</th>
                <th>Rank</th>
                <th>Candidate</th>
                <th>Score %</th>
                <th>Percentile</th>
                <th>Decision / Filter</th>
                <th>Exp</th>
                <th>Extraction</th>
                <th>Tie-Break / Notes</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {data.resumes.map((r) => (
                <tr key={r.resume_id}>
                  <td>
                    <input
                      type="checkbox"
                      checked={compareIds.includes(r.resume_id)}
                      onChange={() => toggleCompare(r.resume_id)}
                      disabled={!compareIds.includes(r.resume_id) && compareIds.length >= 3}
                    />
                  </td>
                  <td className="mono" style={{ fontWeight: 700 }}>
                    {r.rank ? `#${r.rank}` : "—"}
                  </td>
                  <td>
                    <button
                      onClick={() => onOpenCandidate(r.resume_id)}
                      style={{ background: "none", border: "none", color: "var(--text)", fontWeight: 700, cursor: "pointer", textAlign: "left", padding: 0 }}
                    >
                      {r.candidate_name || "Unknown"}
                    </button>
                    <div className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                      {r.resume_id} {r.filename ? `• ${r.filename}` : ""}
                    </div>
                  </td>
                  <td>
                    <ScoreBadge score={r.final_score} />
                  </td>
                  <td className="mono" style={{ fontSize: 12 }}>
                    {r.percentile !== null && r.percentile !== undefined ? `${r.percentile.toFixed(1)}th` : "—"}
                  </td>
                  <td>
                    <DecisionBadge decision={r.decision || r.status} />
                    {r.knockout_reasons?.length > 0 && (
                      <div style={{ fontSize: 11, color: "#f43f5e", marginTop: 4 }}>
                        {r.knockout_reasons[0]}
                      </div>
                    )}
                  </td>
                  <td className="mono" style={{ fontSize: 12 }}>
                    {r.experience_years ? `${r.experience_years}y` : "—"}
                  </td>
                  <td className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                    {(r.extraction_method || "—").toUpperCase()}
                    {r.mean_ocr_confidence !== null && r.mean_ocr_confidence !== undefined
                      ? ` (${r.mean_ocr_confidence}%)`
                      : ""}
                  </td>
                  <td style={{ fontSize: 11, maxWidth: 230 }}>
                    {r.tie_break?.near_tie && (
                      <span className="pill" style={{ background: "rgba(245,158,11,0.16)", color: "#f59e0b", marginBottom: 4 }}>
                        Near Tie
                      </span>
                    )}
                    <div style={{ color: "var(--text-muted)" }}>{r.tie_break?.reason || "—"}</div>
                  </td>
                  <td>
                    <div style={{ display: "flex", gap: 6 }}>
                      <button className="btn" style={{ padding: "5px 9px", fontSize: 11 }} onClick={() => onOpenCandidate(r.resume_id)}>
                        Inspect
                      </button>
                      <button className="btn btn-danger" style={{ padding: "5px 9px", fontSize: 11 }} onClick={() => handleDelete(r.resume_id)}>
                        Del
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {/* Pagination: always shown so "showing X-Y of N" is visible */}
      <div className="ranked-pager" ref={pagerRef}>
        <span className="mono" style={{ fontSize: 12, color: "var(--text-muted)" }}>
          {data.total > 0
            ? `Showing ${(data.page - 1) * PAGE_SIZE + 1}–${Math.min(data.page * PAGE_SIZE, data.total)} of ${data.total}`
            : "Showing 0 of 0"}
          {compareIds.length > 0 && ` · ${compareIds.length} selected for compare`}
        </span>
        {data.total_pages > 1 && (
          <nav className="pager-btns" aria-label="Pagination">
            <button className="btn" disabled={page <= 1 || loading} onClick={() => setPage((p) => Math.max(1, p - 1))}>Previous</button>
            {pageWindow(data.page, data.total_pages).map((n, i) =>
              n === "…" ? (
                <span key={`e${i}`} className="pager-ellipsis mono">…</span>
              ) : (
                <button
                  key={n}
                  className={`btn pager-num ${n === data.page ? "is-current" : ""}`}
                  aria-current={n === data.page ? "page" : undefined}
                  disabled={loading}
                  onClick={() => setPage(n)}
                >
                  {n}
                </button>
              )
            )}
            <button className="btn" disabled={page >= data.total_pages || loading} onClick={() => setPage((p) => p + 1)}>Next</button>
          </nav>
        )}
      </div>

      {showCompare && (
        <CompareModal compareIds={compareIds} onClose={() => setShowCompare(false)} />
      )}
    </div>
  );
}

