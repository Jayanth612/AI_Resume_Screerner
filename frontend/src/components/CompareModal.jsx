import { useEffect, useState } from "react";
import client from "../api/client";
import { DecisionBadge, ScoreBadge } from "./ScoreVisuals";
import { getScoreColor } from "../utils/scoreColors";

export default function CompareModal({ compareIds, onClose }) {
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    setLoading(true);
    Promise.all(
      compareIds.map((id) =>
        client.get(`/resumes/results/${id}`).then((r) => r.data).catch(() => null)
      )
    ).then((res) => {
      if (active) {
        setItems(res.filter(Boolean));
        setLoading(false);
      }
    });
    return () => {
      active = false;
    };
  }, [compareIds]);

  const metrics = items[0]?.breakdown?.map((b) => ({ key: b.feature, label: b.label })) || [];

  return (
    <div
      onClick={onClose}
      style={{
        position: "fixed",
        inset: 0,
        background: "rgba(0,0,0,0.7)",
        zIndex: 60,
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: 20,
      }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="card"
        style={{ width: "100%", maxWidth: 960, maxHeight: "90vh", overflowY: "auto" }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
          <h2 style={{ fontSize: 18 }}>Side-by-Side Candidate Comparison</h2>
          <button className="btn" onClick={onClose}>Close</button>
        </div>

        {loading ? (
          <div style={{ padding: 40, textAlign: "center", color: "var(--text-muted)" }}>Loading comparison...</div>
        ) : items.length === 0 ? (
          <div style={{ padding: 24, color: "var(--text-muted)" }}>Could not load selected candidates.</div>
        ) : (
          <div style={{ overflowX: "auto" }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Metric</th>
                  {items.map((c) => (
                    <th key={c.resume_id}>
                      <div>{c.candidate_name}</div>
                      <div className="mono" style={{ fontSize: 10 }}>{c.resume_id}</div>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td><strong>Final Score & Decision</strong></td>
                  {items.map((c) => (
                    <td key={c.resume_id}>
                      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                        <ScoreBadge score={c.final_score} />
                        <DecisionBadge decision={c.decision} />
                      </div>
                    </td>
                  ))}
                </tr>
                <tr>
                  <td><strong>Merged Experience</strong></td>
                  {items.map((c) => (
                    <td key={c.resume_id} className="mono">
                      {c.parsed_resume?.total_experience_years ?? 0} yrs
                    </td>
                  ))}
                </tr>
                {metrics.map((m) => {
                  const vals = items.map((c) => (c.sub_features?.[m.key] ?? 0) * 100);
                  const maxVal = Math.max(...vals);
                  return (
                    <tr key={m.key}>
                      <td>{m.label}</td>
                      {items.map((c, idx) => {
                        const v = vals[idx];
                        const isBest = v === maxVal && maxVal > 0;
                        return (
                          <td key={c.resume_id} className="mono" style={{ color: getScoreColor(v), fontWeight: isBest ? 700 : 500 }}>
                            {v.toFixed(1)}% {isBest ? "★" : ""}
                          </td>
                        );
                      })}
                    </tr>
                  );
                })}
                <tr>
                  <td><strong>Differentiating Note</strong></td>
                  {items.map((c) => (
                    <td key={c.resume_id} style={{ fontSize: 12, color: "var(--text-muted)" }}>
                      {c.explanation?.differentiating_note || "—"}
                    </td>
                  ))}
                </tr>
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
