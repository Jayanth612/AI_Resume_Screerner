import { useEffect, useRef } from "react";
import { pulseApply, subscribeFx } from "../hooks/useFxClock";

/** Empty-state "orbit" decoration: two rotating rings + pulsing core, driven by the shared low-rate clock. */
export default function EmptyOrbit() {
  const r1 = useRef(null), r2 = useRef(null), core = useRef(null);
  useEffect(() => {
    const pulse = pulseApply(2.4);
    return subscribeFx((t) => {
      if (r1.current) r1.current.style.transform = `rotate(${((t / 9) % 1) * 360}deg)`;
      if (r2.current) r2.current.style.transform = `rotate(${-((t / 6) % 1) * 360}deg)`;
      if (core.current) pulse(core.current, t);
    });
  }, []);
  return (
    <div className="empty-orbit" aria-hidden="true"><span ref={r1} /><span ref={r2} /><span ref={core} /></div>
  );
}