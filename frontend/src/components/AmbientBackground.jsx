import { useEffect, useRef } from "react";
import { subscribeFx } from "../hooks/useFxClock";

/**
 * Animated background (grid + 3 glow orbs + vignette).
 *
 * Why JS-driven at ~15 fps instead of CSS keyframes: on a real GPU any running CSS/compositor animation makes Chrome
 * redraw the WHOLE viewport on EVERY display refresh (144 Hz here), which saturated the integrated GPU. The motion is
 * extremely slow (orbs drift ~5 px/s, grid ~1.4 px/s), so updating the transforms ~15x/s is visually identical but
 * costs ~10x less GPU. Updates pause when the tab is hidden and stop entirely when effects are reduced.
 */
const smooth = (p) => p * p * (3 - 2 * p); // ~ CSS ease-in-out
const ORBS = [
  { cls: "fx-orb-a", period: 28, dx: 120, dy: 80, scale: 1.15, reverse: false },
  { cls: "fx-orb-b", period: 34, dx: -140, dy: 60, scale: 0.9, reverse: false },
  { cls: "fx-orb-c", period: 40, dx: 120, dy: 80, scale: 1.15, reverse: true },
];
const GRID_PERIOD = 40;
const GRID_STEP = 56;

export default function AmbientBackground() {
  const grid = useRef(null);
  const orbs = useRef([]);

  useEffect(() => subscribeFx((t) => {
    const g = ((t / GRID_PERIOD) % 1) * GRID_STEP;
    if (grid.current) grid.current.style.transform = `translate3d(${g.toFixed(2)}px, ${g.toFixed(2)}px, 0)`;
    ORBS.forEach((o, i) => {
      const el = orbs.current[i];
      if (!el) return;
      const u = (t / o.period) % 2;
      let p = u <= 1 ? u : 2 - u;
      if (o.reverse) p = 1 - p;
      const e = smooth(p);
      el.style.transform = `translate3d(${(o.dx * e).toFixed(2)}px, ${(o.dy * e).toFixed(2)}px, 0) scale(${(1 + (o.scale - 1) * e).toFixed(4)})`;
    });
  }), []);

  return (
    <div className="fx-bg" aria-hidden="true">
      <div className="fx-grid" ref={grid} />
      {ORBS.map((o, i) => (
        <div key={o.cls} className={`fx-orb ${o.cls}`} ref={(el) => { orbs.current[i] = el; }} />
      ))}
      <div className="fx-vignette" />
    </div>
  );
}
