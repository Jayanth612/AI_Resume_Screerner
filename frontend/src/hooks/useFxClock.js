import { useEffect, useRef } from "react";

/**
 * Shared low-rate "effects clock" (~15 fps) for decorative motion.
 *
 * Any running CSS animation makes Chrome redraw the whole viewport on every display refresh (144 Hz on many laptops),
 * which saturates integrated GPUs. These decorations move slowly, so updating them ~15x/s looks the same and costs ~10x less.
 * The clock stops when the tab is hidden, or when "Reduce effects" / the OS reduced-motion setting is on.
 */
const TICK_MS = 66;
const subs = new Set();
const t0 = typeof performance !== "undefined" ? performance.now() : 0;
let timer = 0;

export const fxReduced = () =>
  document.documentElement.classList.contains("reduce-fx") ||
  (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false);

function loop() {
  timer = 0;
  if (document.hidden || !subs.size) return;
  if (!fxReduced()) {
    const t = (performance.now() - t0) / 1000;
    subs.forEach((fn) => fn(t));
  }
  timer = window.setTimeout(loop, TICK_MS);
}

function wake() { if (!timer && subs.size && !document.hidden) loop(); }
if (typeof document !== "undefined") document.addEventListener("visibilitychange", wake);

export function subscribeFx(fn) {
  subs.add(fn);
  wake();
  return () => { subs.delete(fn); };
}

/** Calls apply(el, tSeconds) on the ref'd element at the shared low rate. */
export function useFxClock(apply) {
  const ref = useRef(null);
  const fn = useRef(apply);
  useEffect(() => { fn.current = apply; });
  useEffect(() => subscribeFx((t) => { if (ref.current) fn.current(ref.current, t); }), []);
  return ref;
}

/** Pulsing glow: sets --pulse (0..1) on the element; CSS reads it for the ::after opacity. */
export const pulseApply = (period, linear = false) => (el, t) => {
  const u = (t / period) % 1;
  const v = linear ? (u < 0.5 ? u * 2 : 2 - u * 2) : (1 - Math.cos(u * 2 * Math.PI)) / 2;
  el.style.setProperty("--pulse", v.toFixed(3));
};