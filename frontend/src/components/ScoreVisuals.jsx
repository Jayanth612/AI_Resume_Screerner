import { clampPct, formatPct, getScoreBg, getScoreColor } from "../utils/scoreColors";

export function ScoreLegend({ compact = false }) {
  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        gap: 10,
        fontSize: 11,
        color: "var(--text-muted)",
      }}
    >
      {!compact && <span className="mono">SCORE SCALE:</span>}
      <span className="mono">0%</span>
      <div
        style={{
          width: compact ? 90 : 140,
          height: 8,
          borderRadius: 999,
          background: "linear-gradient(90deg, rgb(239,68,68) 0%, rgb(245,158,11) 50%, rgb(34,197,94) 100%)",
        }}
        title="0% (Red) -> 50% (Amber) -> 100% (Green)"
      />
      <span className="mono">100%</span>
    </div>
  );
}

export function ScoreBadge({ score }) {
  if (score === null || score === undefined) {
    return <span className="mono" style={{ color: "var(--text-muted)" }}>—</span>;
  }
  const color = getScoreColor(score);
  const bg = getScoreBg(score, 0.14);
  return (
    <span
      className="pill"
      style={{
        color,
        background: bg,
        border: `1px solid ${color}`,
      }}
    >
      {formatPct(score)}
    </span>
  );
}

export function ScoreRing({ score, size = 104, label = "Score" }) {
  const pct = clampPct(score ?? 0);
  const color = getScoreColor(pct);
  const stroke = 8;
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const dash = c - (pct / 100) * c;

  return (
    <div style={{ position: "relative", width: size, height: size, display: "inline-flex", alignItems: "center", justifyContent: "center" }}>
      <svg width={size} height={size} style={{ transform: "rotate(-90deg)" }}>
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke="var(--border)"
          strokeWidth={stroke}
        />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke={color}
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={c}
          strokeDashoffset={dash}
          style={{ transition: "stroke-dashoffset 0.5s ease" }}
        />
      </svg>
      <div style={{ position: "absolute", textAlign: "center" }}>
        <div className="mono" style={{ fontSize: size * 0.19, fontWeight: 700, color }}>
          {pct.toFixed(1)}%
        </div>
        <div style={{ fontSize: 10, color: "var(--text-muted)", textTransform: "uppercase" }}>
          {label}
        </div>
      </div>
    </div>
  );
}

export function ScoreBar({ label, score, weight }) {
  const pct = clampPct(score);
  const color = getScoreColor(pct);
  return (
    <div style={{ marginBottom: 12 }}>
      <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, marginBottom: 4 }}>
        <span style={{ color: "var(--text)" }}>
          {label}
          {weight !== undefined && (
            <span className="mono" style={{ color: "var(--text-muted)", fontSize: 10, marginLeft: 6 }}>
              (w={Math.round(weight * 100)}%)
            </span>
          )}
        </span>
        <span className="mono" style={{ fontWeight: 700, color }}>
          {pct.toFixed(1)}%
        </span>
      </div>
      <div style={{ height: 8, background: "var(--border)", borderRadius: 999, overflow: "hidden" }}>
        <div
          style={{
            width: `${pct}%`,
            height: "100%",
            background: color,
            borderRadius: 999,
            transition: "width 0.4s ease",
          }}
        />
      </div>
    </div>
  );
}

export function DecisionBadge({ decision }) {
  const map = {
    SHORTLISTED: { color: "#22c55e", bg: "rgba(34,197,94,0.14)", label: "Shortlisted" },
    REVIEW: { color: "#f59e0b", bg: "rgba(245,158,11,0.14)", label: "Review" },
    REJECTED: { color: "#ef4444", bg: "rgba(239,68,68,0.14)", label: "Rejected" },
    FILTERED_OUT: { color: "#f43f5e", bg: "rgba(244,63,94,0.16)", label: "Filtered Out" },
    PROCESSING: { color: "#4f8ef7", bg: "rgba(79,142,247,0.14)", label: "Processing" },
    ERROR: { color: "#ef4444", bg: "rgba(239,68,68,0.14)", label: "Error" },
  };
  const cfg = map[decision || ""] || { color: "var(--text-muted)", bg: "var(--bg)", label: decision || "Pending" };
  return (
    <span
      className="pill"
      style={{
        color: cfg.color,
        background: cfg.bg,
        border: `1px solid ${cfg.color}`,
      }}
    >
      {cfg.label}
    </span>
  );
}
