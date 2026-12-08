/**
 * Smooth continuous percentage score gradient:
 *   0%   -> Red   (#ef4444 / hsl(0, 84%, 58%))
 *   50%  -> Amber (#f59e0b / hsl(38, 92%, 50%))
 *   100% -> Green (#22c55e / hsl(142, 71%, 45%))
 */
export function clampPct(score) {
  const n = Number(score);
  if (Number.isNaN(n)) return 0;
  return Math.max(0, Math.min(100, n));
}

function lerp(a, b, t) {
  return Math.round(a + (b - a) * t);
}

export function getScoreColor(score) {
  const pct = clampPct(score);
  const red = [239, 68, 68];
  const amber = [245, 158, 11];
  const green = [34, 197, 94];

  let rgb;
  if (pct <= 50) {
    const t = pct / 50;
    rgb = [lerp(red[0], amber[0], t), lerp(red[1], amber[1], t), lerp(red[2], amber[2], t)];
  } else {
    const t = (pct - 50) / 50;
    rgb = [lerp(amber[0], green[0], t), lerp(amber[1], green[1], t), lerp(amber[2], green[2], t)];
  }
  return `rgb(${rgb[0]}, ${rgb[1]}, ${rgb[2]})`;
}

export function getScoreBg(score, alpha = 0.14) {
  const pct = clampPct(score);
  const red = [239, 68, 68];
  const amber = [245, 158, 11];
  const green = [34, 197, 94];
  let rgb;
  if (pct <= 50) {
    const t = pct / 50;
    rgb = [lerp(red[0], amber[0], t), lerp(red[1], amber[1], t), lerp(red[2], amber[2], t)];
  } else {
    const t = (pct - 50) / 50;
    rgb = [lerp(amber[0], green[0], t), lerp(amber[1], green[1], t), lerp(amber[2], green[2], t)];
  }
  return `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, ${alpha})`;
}

export function formatPct(score) {
  if (score === null || score === undefined || Number.isNaN(Number(score))) return "—";
  return `${Number(score).toFixed(2)}%`;
}
