import { clampPct, formatPct, getScoreBg, getScoreColor } from "../utils/scoreColors";

export function ScoreLegend({ compact = false }) {
  return (
    <div className="score-legend">
      {!compact && <span className="mono">SCORE SCALE:</span>}
      <span className="mono">0%</span>
      <div
        className="score-legend-bar"
        style={{ width: compact ? 90 : 140 }}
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
        boxShadow: `0 0 12px ${getScoreBg(score, 0.28)}`,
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
    <div
      role="img"
      aria-label={`${label}: ${pct.toFixed(1)} percent`}
      style={{ position: "relative", width: size, height: size, display: "inline-flex", alignItems: "center", justifyContent: "center", flexShrink: 0 }}
    >
      <svg width={size} height={size} style={{ transform: "rotate(-90deg)" }} aria-hidden="true">
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--border)" strokeWidth={stroke} />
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
          style={{ transition: "stroke-dashoffset 0.8s cubic-bezier(.2,.8,.2,1)", filter: `drop-shadow(0 0 6px ${color})` }}
        />
      </svg>
      <div style={{ position: "absolute", textAlign: "center" }}>
        <div className="mono" style={{ fontSize: size * 0.19, fontWeight: 700, color }}>
          {pct.toFixed(1)}%
        </div>
        <div style={{ fontSize: 10, color: "var(--text-muted)", textTransform: "uppercase", letterSpacing: 1 }}>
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
    <div style={{ marginBottom: 14 }}>
      <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, marginBottom: 5 }}>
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
      <div className="bar" role="progressbar" aria-valuenow={Math.round(pct)} aria-valuemin={0} aria-valuemax={100} aria-label={label}>
        <div
          style={{
            width: `${pct}%`,
            height: "100%",
            background: `linear-gradient(90deg, ${getScoreBg(pct, 0.6)}, ${color})`, // getScoreColor() returns rgb(...), so a hex-alpha suffix ("${color}99") made the whole declaration invalid
            boxShadow: `0 0 10px ${color}`,
            borderRadius: 999,
            transition: "width 0.7s cubic-bezier(.2,.8,.2,1)",
          }}
        />
      </div>
    </div>
  );
}

export function DecisionBadge({ decision }) {
  const map = {
    SHORTLISTED: { color: "#34d399", bg: "rgba(52,211,153,0.14)", label: "Shortlisted" },
    REVIEW: { color: "#fbbf24", bg: "rgba(251,191,36,0.14)", label: "Review" },
    REJECTED: { color: "#f87171", bg: "rgba(248,113,113,0.14)", label: "Rejected" },
    FILTERED_OUT: { color: "#fb7185", bg: "rgba(251,113,133,0.16)", label: "Filtered Out" },
    PROCESSING: { color: "#22d3ee", bg: "rgba(34,211,238,0.14)", label: "Processing" },
    ERROR: { color: "#f87171", bg: "rgba(248,113,113,0.14)", label: "Error" },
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
      <span className="pill-dot" style={{ background: cfg.color, boxShadow: `0 0 8px ${cfg.color}` }} />
      {cfg.label}
    </span>
  );
}
