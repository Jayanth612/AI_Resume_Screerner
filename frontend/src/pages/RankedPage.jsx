import { useEffect, useState } from "react";
import client, { API_BASE_URL } from "../api/client";
import CompareModal from "../components/CompareModal";
import { DecisionBadge, ScoreBadge, ScoreLegend } from "../components/ScoreVisuals";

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

  const loadList = async () => {
    setLoading(true);
    try {
      const params = new URLSearchParams({
        page: String(page),
        page_size: "25",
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

        <select className="select" style={{ width: 175 }} value={sortBy} onChange={(e) => setSortBy(e.target.value)}>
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

      {/* Paginated Candidate Table */}
      <div className="card" style={{ padding: 0, overflowX: "auto" }}>
        {loading ? (
          <div style={{ padding: 40, textAlign: "center", color: "var(--text-muted)" }}>Loading candidates...</div>
        ) : data.resumes.length === 0 ? (
          <div style={{ padding: 40, textAlign: "center", color: "var(--text-muted)" }}>
            No candidates match these filters.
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

      {/* Pagination */}
      {data.total_pages > 1 && (
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <span className="mono" style={{ fontSize: 12, color: "var(--text-muted)" }}>
            Page {data.page} of {data.total_pages} ({data.total} total)
          </span>
          <div style={{ display: "flex", gap: 8 }}>
            <button className="btn" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>Previous</button>
            <button className="btn" disabled={page >= data.total_pages} onClick={() => setPage((p) => p + 1)}>Next</button>
          </div>
        </div>
      )}

      {showCompare && (
        <CompareModal compareIds={compareIds} onClose={() => setShowCompare(false)} />
      )}
    </div>
  );
}
