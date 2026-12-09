// Progress adapter for screening runs.
//
// The uploader splits a large selection into several POST /api/analyze calls (chunks). Each call
// returns its own batch_id but the same job_id (same JD).
//
// Primary source: GET /api/jobs/{job_id}/progress  -> one request returns every batch of the job.
//   We keep only the batches created by THIS run (their batch_ids), so older uploads of the same JD
//   don't distort the numbers.
// Fallback (job endpoint missing / no job id yet): GET /api/batches/{batch_id} per batch.
//
// Chunks rejected before a batch row exists (unsupported type, duplicates already cached) are counted
// client-side from the /analyze responses (preCached / preFailed).
//
// Normalized shape returned to the UI:
//   { total, scored, cached, failed, done, status, failures[], stage, etaSeconds, currentFile,
//     filesPerSec, ingested, elapsedSeconds, aiPolish: null | {mode, status, total, done, polished, fallback, reason} }
import client from "./client";

export const TERMINAL = new Set(["COMPLETED", "FAILED"]);
const STAGE_ORDER = ["queued", "hashing", "ingesting", "scoring", "ranking", "completed", "failed"];
const POLISH_TERMINAL = new Set(["completed", "skipped", "failed"]);

export function polishPending(p) {
  const s = p?.aiPolish?.status;
  return !!s && !POLISH_TERMINAL.has(s);
}

function mergePolish(list) {
  const items = list.filter(Boolean);
  if (!items.length) return null;
  const acc = { mode: null, status: null, total: 0, done: 0, polished: 0, fallback: 0, reason: null };
  const statuses = new Set();
  items.forEach((l) => {
    acc.mode = l.mode ?? acc.mode;
    acc.total += l.total || 0;
    acc.done += l.done || 0;
    acc.polished += l.polished || 0;
    acc.fallback += l.fallback || 0;
    acc.reason = l.reason ?? acc.reason;
    statuses.add(l.status);
  });
  if (statuses.has("running")) acc.status = "running";
  else if (statuses.has("queued")) acc.status = "queued";
  else if (statuses.has("failed")) acc.status = "failed";
  else if (statuses.has("completed")) acc.status = "completed";
  else acc.status = [...statuses][0] || null;
  return acc;
}

/** Merge server batch rows with the client-side counters gathered while uploading. */
export function mergeProgress(chunks, serverRows) {
  let total = 0, scored = 0, cached = 0, failed = 0;
  const failures = [];
  const polish = [];
  const runningStages = [];
  let anyRow = false, allTerminal = true, failedBatch = false;
  let fps = 0, eta = null, currentFile = null, ingested = 0, elapsed = null;

  chunks.forEach((c) => {
    total += c.fileCount;
    cached += c.preCached;
    failed += c.preFailed;
    failures.push(...c.preFailures);
    if (!(c.batchId && c.hasWork)) return; // nothing queued on the server for this chunk
    const row = serverRows[c.batchId];
    if (!row) {
      allTerminal = false; // not visible on the server yet
      return;
    }
    anyRow = true;
    scored += row.processed_count || 0;
    cached += row.skipped_count || 0;
    failed += row.failed_count || 0;
    (row.failures || []).forEach((f) => failures.push(f));
    if (row.llm_polish) polish.push(row.llm_polish);
    ingested += row.ingested_count || 0;
    if (row.elapsed_seconds != null) elapsed = Math.max(elapsed ?? 0, row.elapsed_seconds);
    if (row.status === "FAILED") failedBatch = true;
    if (!TERMINAL.has(row.status)) {
      allTerminal = false;
      runningStages.push(row.stage || "queued");
      fps += row.files_per_sec || 0;
      if (row.current_file) currentFile = row.current_file;
      if (row.eta_seconds != null) eta = Math.max(eta ?? 0, row.eta_seconds);
    }
  });

  const done = Math.min(total, scored + cached + failed);
  const status = allTerminal ? (failedBatch ? "FAILED" : "COMPLETED") : "RUNNING";
  let stage;
  if (status !== "RUNNING") stage = status.toLowerCase();
  else if (runningStages.length) {
    stage = runningStages.reduce((a, b) => (STAGE_ORDER.indexOf(b) < STAGE_ORDER.indexOf(a) ? b : a));
  } else stage = "queued";

  return {
    total,
    scored,
    cached,
    failed,
    done,
    status,
    failures,
    stage,
    etaSeconds: status === "RUNNING" ? eta : 0,
    currentFile,
    filesPerSec: fps > 0 ? fps : null,
    ingested: anyRow ? ingested : null,
    elapsedSeconds: elapsed,
    aiPolish: mergePolish(polish),
  };
}

export async function fetchProgress(chunks, jobId) {
  const wanted = new Set(chunks.filter((c) => c.batchId && c.hasWork).map((c) => c.batchId));
  const rows = {};
  if (jobId) {
    try {
      const res = await client.get(`/jobs/${encodeURIComponent(jobId)}/progress`);
      (res.data?.batches || []).forEach((b) => {
        if (wanted.has(b.batch_id)) rows[b.batch_id] = b;
      });
      return mergeProgress(chunks, rows);
    } catch {
      // 404 (no batch rows yet) or older backend without the job endpoint -> per-batch fallback
    }
  }
  await Promise.all(
    [...wanted].map((id) =>
      client
        .get(`/batches/${encodeURIComponent(id)}`)
        .then((r) => {
          rows[id] = r.data;
        })
        .catch(() => {})
    )
  );
  return mergeProgress(chunks, rows);
}
