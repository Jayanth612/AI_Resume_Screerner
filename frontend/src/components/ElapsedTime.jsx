import { useEffect, useState } from "react";
import { formatDuration } from "../utils/format";

/** Self-ticking elapsed-time label. Keeps the 1-second tick out of the parent page's render. */
export default function ElapsedTime({ startedAt, finishedAt, running }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running) return undefined;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [running]);
  if (!startedAt) return <>—</>;
  const end = finishedAt ?? now;
  return <>{formatDuration((Math.max(end, startedAt) - startedAt) / 1000)}</>;
}
