import { useState } from "react";

export default function PipelineTraceTimeline({ trace }) {
  const [expandedIdx, setExpandedIdx] = useState(null);
  const stages = trace?.stages || [];

  if (!stages.length) {
    return (
      <div style={{ color: "var(--text-muted)", fontSize: 13 }}>
        No pipeline trace recorded for this candidate yet.
      </div>
    );
  }

  const statusColor = (status) => {
    if (status === "failed") return "#ef4444";
    if (status === "warning") return "#f59e0b";
    return "#22c55e";
  };

  return (
    <div style={{ position: "relative", paddingLeft: 24 }}>
      <div
        style={{
          position: "absolute",
          left: 8,
          top: 8,
          bottom: 8,
          width: 2,
          background: "var(--border)",
        }}
      />
      {stages.map((st, idx) => {
        const col = statusColor(st.status);
        const isOpen = expandedIdx === idx;
        return (
          <div key={st.stage} style={{ position: "relative", marginBottom: 14 }}>
            <div
              style={{
                position: "absolute",
                left: -21,
                top: 6,
                width: 12,
                height: 12,
                borderRadius: "50%",
                background: col,
                border: "2px solid var(--card)",
              }}
            />
            <div
              onClick={() => setExpandedIdx(isOpen ? null : idx)}
              style={{
                background: "var(--bg)",
                border: "1px solid var(--border)",
                borderRadius: 8,
                padding: "10px 14px",
                cursor: "pointer",
              }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                <div>
                  <span className="mono" style={{ fontSize: 11, color: col, fontWeight: 700, marginRight: 8 }}>
                    0{idx + 1}
                  </span>
                  <strong style={{ fontSize: 13 }}>{st.stage}</strong>
                </div>
                <span className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                  {isOpen ? "Hide details ▲" : "Inspect ▼"}
                </span>
              </div>
              <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4, lineHeight: 1.5 }}>
                {st.summary}
              </div>
              {isOpen && (
                <pre
                  className="mono"
                  style={{
                    marginTop: 10,
                    padding: 10,
                    borderRadius: 6,
                    background: "var(--card)",
                    border: "1px solid var(--border)",
                    fontSize: 11,
                    overflowX: "auto",
                    maxHeight: 240,
                    whiteSpace: "pre-wrap",
                  }}
                >
                  {JSON.stringify(st.details, null, 2)}
                </pre>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}
