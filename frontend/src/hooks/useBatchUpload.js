import { useCallback, useEffect, useRef, useState } from "react";
import client from "../api/client";
import { fetchProgress, mergeProgress, TERMINAL, polishPending } from "../api/batches";

// Files per /analyze request. Smaller requests keep memory low, give real upload progress,
// and let the backend start working on the first chunk while the rest is still uploading.
export const CHUNK_SIZE = 50;
const POLL_MS = 1500;

/**
 * Handles chunked upload + progress polling for a screening run.
 * phase: idle | uploading | processing | done | error
 */
export default function useBatchUpload({ onJobCreated }) {
  const [phase, setPhase] = useState("idle");
  const [upload, setUpload] = useState({ pct: 0, sentFiles: 0, totalFiles: 0, sentBytes: 0, totalBytes: 0 });
  const [progress, setProgress] = useState(null);
  const [error, setError] = useState("");
  const [startedAt, setStartedAt] = useState(null);
  const [finishedAt, setFinishedAt] = useState(null);
  const chunksRef = useRef([]);
  const jobIdRef = useRef(null);
  const cancelRef = useRef(false);

  const reset = useCallback(() => {
    cancelRef.current = true;
    chunksRef.current = [];
      jobIdRef.current = null;
    setPhase("idle");
    setProgress(null);
    setError("");
    setUpload({ pct: 0, sentFiles: 0, totalFiles: 0, sentBytes: 0, totalBytes: 0 });
  }, []);

  // Poll while uploading/processing
  useEffect(() => {
    if (phase !== "uploading" && phase !== "processing" && phase !== "done") return undefined;
    let stop = false;
    let polishTicks = 0;
    const tick = async () => {
      if (stop || chunksRef.current.length === 0) return;
      try {
        const p = await fetchProgress(chunksRef.current, jobIdRef.current);
        if (stop) return;
        setProgress(p);
        // Keep polling a little after completion while the hybrid Ollama summary pass is queued/running.
        if (phase === "done" && (!polishPending(p) || ++polishTicks > 120)) stop = true;
        if (phase === "processing" && TERMINAL.has(p.status)) {
          setFinishedAt(Date.now());
          setPhase("done");
        }
      } catch (e) {
        console.error("Batch poll failed:", e);
      }
    };
    tick();
    const t = setInterval(tick, POLL_MS);
    return () => {
      stop = true;
      clearInterval(t);
    };
  }, [phase]);

  const start = useCallback(
    async ({ files, jdText, jobTitle, allowMissingMustHave, llm }) => {
      setError("");
      cancelRef.current = false;
      chunksRef.current = [];
      jobIdRef.current = null;
      const totalBytes = files.reduce((s, f) => s + f.size, 0);
      setUpload({ pct: 0, sentFiles: 0, totalFiles: files.length, sentBytes: 0, totalBytes });
      setProgress(mergeProgress([], {}));
      setStartedAt(Date.now());
      setFinishedAt(null);
      setPhase("uploading");

      let sentBytes = 0;
      let sentFiles = 0;
      let firstJob = null;
      try {
        for (let i = 0; i < files.length; i += CHUNK_SIZE) {
          if (cancelRef.current) return;
          const slice = files.slice(i, i + CHUNK_SIZE);
          const sliceBytes = slice.reduce((s, f) => s + f.size, 0);
          const fd = new FormData();
          fd.append("jd_text", jdText);
          fd.append("job_title", jobTitle);
          fd.append("allow_missing_must_have", String(allowMissingMustHave));
          // `use_llm` is what the current API reads (true for any hybrid mode). llm_mode is one of
          // none | hybrid_top_n | hybrid_all; llm_top_n only matters for hybrid_top_n. Older
          // backends ignore the extra fields.
          fd.append("use_llm", String(llm.mode !== "none"));
          fd.append("llm_mode", llm.mode);
          fd.append("llm_top_n", String(llm.topN));
          slice.forEach((f) => fd.append("files", f));

          const res = await client.post("/analyze", fd, {
            onUploadProgress: (ev) => {
              const frac = ev.total ? ev.loaded / ev.total : 0;
              const bytes = sentBytes + frac * sliceBytes;
              setUpload({
                pct: totalBytes ? Math.min(100, Math.round((bytes * 100) / totalBytes)) : 100,
                sentFiles: sentFiles + Math.round(frac * slice.length),
                totalFiles: files.length,
                sentBytes: bytes,
                totalBytes,
              });
            },
          });
          sentBytes += sliceBytes;
          sentFiles += slice.length;

          const rs = res.data.resumes || [];
          const bad = rs.filter((r) => r.status === "REJECTED" || r.status === "ERROR");
          chunksRef.current = [
            ...chunksRef.current,
            {
              batchId: res.data.batch_id,
              jobId: res.data.job_id,
              fileCount: slice.length,
              hasWork: rs.some((r) => r.status === "PROCESSING"),
              preCached: rs.filter((r) => r.skipped_duplicate).length,
              preFailed: bad.length,
              preFailures: bad.map((r) => ({ filename: r.filename, reason: r.reason })),
            },
          ];
          if (!jobIdRef.current) jobIdRef.current = res.data.job_id;
          if (!firstJob) {
            firstJob = res.data.job_id;
            onJobCreated?.(firstJob);
          }
          setProgress(mergeProgress(chunksRef.current, {}));
        }
        setUpload((u) => ({ ...u, pct: 100, sentFiles: files.length, sentBytes: totalBytes }));
        setPhase("processing");
      } catch (err) {
        setError(err?.response?.data?.detail || err?.message || "Failed to start screening batch.");
        setPhase(chunksRef.current.length ? "processing" : "error");
      }
    },
    [onJobCreated]
  );

  return { phase, upload, progress, error, startedAt, finishedAt, start, reset, setError };
}


