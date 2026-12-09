"""Resumable chunked batch runner tuned for system CPU/RAM specs with parallel worker threads."""

from __future__ import annotations

import os
import threading
import time
from concurrent.futures import Future, ProcessPoolExecutor, ThreadPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from typing import Any, Dict, List, Optional, Tuple
import numpy as np

from app.config import SYSTEM_SPECS, settings
from app.core.logging_config import get_logger
from app.features.jd_analyzer import JobRequirements
from app.ingestion.detector import compute_file_hash
from app.ingestion.pipeline import ingest_file
from app.parsing.entity_extractor import parse_resume_document
from app.parsing.schemas import ParsedResume
from app.reasoning.fallback_explainer import build_evidence_payload
from app.reasoning.evidence_explainer import (
    build_evidence_units,
    get_requirement_embeddings,
    requirement_texts_needing_embeddings,
    semantic_unit_indices,
    explain_with_evidence,
)
from app.reasoning.llm_provider import is_llm_available, llm_concurrency, resolve_provider
from app.reasoning.ollama_client import (
    apply_polish,
    explain_with_ollama_or_fallback,
    is_ollama_available,
    polish_summary,
)
from app.workers import progress
from app.workers.ingest_task import get_process_pool, ingest_and_parse, reset_process_pool
from app.reasoning.trace_builder import build_pipeline_trace
from app.scoring.engine import score_resume
from app.scoring.tiebreaker import rank_candidates
from app.storage.sqlite_store import SQLiteStore, get_store

logger = get_logger(__name__)


def _ingest_and_parse_task(args: Tuple[str, str, List[str]]) -> Dict[str, Any]:
    """Ingest and parse a single resume (GIL-friendly via PyMuPDF C / Tesseract subprocess)."""
    resume_id, file_path, extra_skills = args
    try:
        ingested = ingest_file(file_path)
        parsed = parse_resume_document(ingested, resume_id=resume_id, extra_skills=extra_skills)
        return {"ok": True, "resume_id": resume_id, "file_path": file_path, "parsed": parsed}
    except Exception as exc:
        logger.exception("Ingest/parse failed for %s: %s", os.path.basename(file_path), exc)
        return {
            "ok": False,
            "resume_id": resume_id,
            "file_path": file_path,
            "filename": os.path.basename(file_path),
            "error": str(exc),
        }


def build_resume_chunks(parsed: ParsedResume) -> List[Dict[str, Any]]:
    """Split parsed resume sections into overlapping word chunks for FTS5 + RAG."""
    chunks: List[Dict[str, Any]] = []
    size = settings.chunk_word_size
    overlap = settings.chunk_word_overlap
    step = max(20, size - overlap)

    idx_counter = 0
    for sec in parsed.section_order:
        txt = parsed.sections.get(sec, "").strip()
        if not txt:
            continue
        words = txt.split()
        if len(words) <= size:
            chunks.append(
                {
                    "chunk_id": f"{parsed.resume_id}_c{idx_counter}",
                    "section": sec,
                    "chunk_index": idx_counter,
                    "chunk_text": txt,
                    "embedding": None,
                }
            )
            idx_counter += 1
            continue

        for start in range(0, len(words), step):
            seg = " ".join(words[start : start + size])
            if not seg.strip():
                continue
            chunks.append(
                {
                    "chunk_id": f"{parsed.resume_id}_c{idx_counter}",
                    "section": sec,
                    "chunk_index": idx_counter,
                    "chunk_text": seg,
                    "embedding": None,
                }
            )
            idx_counter += 1
            if start + size >= len(words):
                break
    return chunks


def _embed_texts_batched(texts: List[str]) -> Optional[List[np.ndarray]]:
    """Compute local SentenceTransformer embeddings in one batched call."""
    if not texts:
        return []
    try:
        from app.core.nlp_manager import NLPManager
        model = NLPManager.get_sentence_transformer()
        vecs = model.encode(texts, batch_size=settings.embedding_batch_size, show_progress_bar=False)
        return [np.asarray(v, dtype=np.float32) for v in vecs]
    except Exception as exc:
        logger.debug("Batch embeddings skipped (%s); TF-IDF / FTS5 remains active.", exc)
        return None


# One background thread for chunk embeddings so concurrent batches don't stack model calls.
_BG_EMBED_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bg-embed")

VALID_LLM_MODES = ("none", "hybrid_top_n", "hybrid_all", "legacy_all")


def resolve_llm_mode(llm_mode: Optional[str], use_llm: Optional[bool]) -> str:
    """Explicit valid llm_mode wins; else legacy use_llm=True -> LLM_MODE_FOR_USE_LLM, False -> 'none';
    else the LLM_MODE default."""
    if llm_mode:
        m = llm_mode.strip().lower()
        if m in VALID_LLM_MODES:
            return m
    if use_llm is True:
        m = (settings.llm_mode_for_use_llm or "hybrid_top_n").strip().lower()
        return m if m in VALID_LLM_MODES else "hybrid_top_n"
    if use_llm is False:
        return "none"
    m = (settings.llm_mode or "none").strip().lower()
    return m if m in VALID_LLM_MODES else "none"


def _background_embed_chunks(db: SQLiteStore, chunk_pairs: List[Tuple[str, str]]) -> None:
    """Populate chunk vectors asynchronously without delaying batch completion."""
    if not chunk_pairs:
        return
    try:
        step = 2000  # bounded memory per encode call
        total = 0
        for i in range(0, len(chunk_pairs), step):
            part = chunk_pairs[i : i + step]
            vecs = _embed_texts_batched([txt[: settings.semantic_max_chars] for _, txt in part])
            if vecs:
                updates = [(cid, np.round(vec, 5).tolist()) for (cid, _), vec in zip(part, vecs)]
                db.update_chunk_embeddings(updates)
                total += len(updates)
        logger.info("Background chunk embedding complete for %d chunks.", total)
    except Exception as exc:
        logger.debug("Background chunk embedding skipped: %s", exc)


def _merge_local_into_legacy(legacy: Any, local: Any) -> Any:
    """legacy_all: keep the old full-LLM explanation but attach the structured local fields."""
    legacy.requirements_match = local.requirements_match
    legacy.match_summary = local.match_summary
    legacy.facts = local.facts
    legacy.risk_flags = local.risk_flags
    legacy.local_summary = local.summary
    legacy.explanation_source = "hybrid" if legacy.source not in ("deterministic_fallback", "local_evidence") else "local"
    return legacy


# In-flight guard so a resume is never polished twice concurrently.
_POLISH_INFLIGHT: set = set()
_POLISH_LOCK = threading.Lock()


def polish_explanations(
    db: SQLiteStore,
    job_id: str,
    role: str,
    resume_ids: List[str],
    batch_id: Optional[str] = None,
    force: bool = False,
) -> Dict[str, int]:
    """Hybrid post-pass: the local LLM (llama.cpp in-process, or Ollama) rewrites only the summary of
    already-stored local explanations. Scores/decisions are never touched. Returns counts."""
    stats = {"total": len(resume_ids), "done": 0, "polished": 0, "fallback": 0}
    if not resume_ids:
        return stats
    if not is_llm_available(force_refresh=True):
        if batch_id:
            progress.update_llm(batch_id, status="skipped", reason="llm_unavailable", **stats)
        stats["fallback"] = len(resume_ids)
        return stats
    provider = resolve_provider()
    if batch_id:
        progress.update_llm(batch_id, provider=provider)
    rows = db.get_explanation_rows(job_id, resume_ids)

    def _one(rid: str) -> Optional[bool]:
        with _POLISH_LOCK:
            if rid in _POLISH_INFLIGHT:
                return None
            _POLISH_INFLIGHT.add(rid)
        try:
            row = rows.get(rid)
            if not row:
                return None
            expl = row["explanation"] or {}
            if expl.get("explanation_source") == "hybrid" and not force:
                return True
            if force and expl.get("local_summary"):
                expl = dict(expl, summary=expl["local_summary"])
            polished = polish_summary(expl, role, row["final_score"], row["decision"])
            db.update_explanation(rid, job_id, apply_polish(expl, polished, provider))
            return polished is not None
        finally:
            with _POLISH_LOCK:
                _POLISH_INFLIGHT.discard(rid)

    with ThreadPoolExecutor(max_workers=max(1, llm_concurrency())) as pool:
        for ok in pool.map(_one, resume_ids):
            stats["done"] += 1
            if ok:
                stats["polished"] += 1
            elif ok is False:
                stats["fallback"] += 1
            if batch_id:
                progress.update_llm(batch_id, status="running", **stats)
    if batch_id:
        progress.update_llm(batch_id, status="completed", **stats)
    return stats


def _run_polish_pass(db: SQLiteStore, jd: JobRequirements, mode: str, top_n: int, batch_id: str, batch_ids: List[str]) -> None:
    try:
        if mode == "hybrid_all":
            targets = list(batch_ids)
        else:
            top = db.get_top_ranked_resume_ids(jd.jd_hash, top_n)
            targets = top  # top-N of the whole job (ranking changes as batches arrive)
        progress.update_llm(batch_id, mode=mode, status="running", total=len(targets), done=0, polished=0, fallback=0)
        polish_explanations(db, jd.jd_hash, jd.title or "the role", targets, batch_id=batch_id)
    except Exception as exc:
        logger.warning("Hybrid polish pass failed (local explanations kept): %s", exc)
        progress.update_llm(batch_id, status="failed", reason=str(exc))


def process_batch_resumable(
    batch_id: str,
    items: List[Tuple[str, str, str]],  # (resume_id, file_path, original_filename)
    jd: JobRequirements,
    allow_llm_explain: bool = True,
    store: Optional[SQLiteStore] = None,
    llm_mode: Optional[str] = None,
    llm_top_n: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Process a batch fast while producing the same parse/score/decision per resume:
      1. Hash every file and dedupe against the DB in ONE query (same skip semantics as before)
      2. Submit ALL ingest+parse jobs at once to a persistent process pool (threads if
         INGEST_PROCESS_WORKERS=0), so OCR/parsing of chunk k+1 overlaps scoring of chunk k
      3. Consume results in input order in chunks of BATCH_CHUNK_SIZE (keeps percentiles/ranking identical)
      4. ONE batched embedding call for JD + sections per chunk (+ one for explainer evidence units)
      5. Scoring + local evidence explanation in worker threads; one SQLite transaction per chunk
      6. Ranking/tiebreaks once at the end; optional Ollama summary polish as a background post-pass
    """
    t0 = time.perf_counter()
    db = store or get_store()
    db.upsert_job(
        job_id=jd.jd_hash,
        title=jd.title,
        jd_text=jd.jd_text,
        requirements_dict=jd.model_dump(),
        weights_dict=jd.weight_overrides,
        allow_missing_must_have=jd.allow_missing_must_have,
    )

    # allow_llm_explain is the legacy boolean (use_llm); llm_mode, when valid, takes precedence.
    mode = resolve_llm_mode(llm_mode, allow_llm_explain)
    top_n = int(llm_top_n) if llm_top_n else settings.llm_top_n

    total = len(items)
    processed_count = 0
    skipped_count = 0
    failed_count = 0
    failures: List[Dict[str, str]] = []

    db.create_or_update_batch(batch_id=batch_id, job_id=jd.jd_hash, total_files=total, status="RUNNING")
    progress.start(batch_id, total)
    progress.update(batch_id, stage="hashing")

    legacy_llm = mode == "legacy_all" and is_ollama_available()
    extra_skills = jd.must_have_skills + jd.preferred_skills
    jd_embedding: Optional[np.ndarray] = None
    bg_chunk_pairs: List[Tuple[str, str]] = []
    batch_resume_ids: List[str] = []

    # Requirement embeddings for the explainer: computed once per JD and cached
    req_embs: Optional[np.ndarray] = None
    if settings.explainer_semantic and requirement_texts_needing_embeddings(jd):
        req_embs = get_requirement_embeddings(jd, encoder=_embed_texts_batched)

    workers = settings.ingest_process_workers
    logger.info(
        "Batch %s starting: %d files | ingest_process_workers=%d ingest_threads=%d score=%d llm_mode=%s | specs=%s",
        batch_id, total, workers, settings.ingestion_workers, settings.scoring_workers, mode, SYSTEM_SPECS,
    )

    # 1. Hash + one-shot dedupe
    hashes: Dict[str, str] = {}
    hash_failed: Dict[str, str] = {}
    for resume_id, file_path, _ in items:
        try:
            hashes[resume_id] = compute_file_hash(file_path)
        except Exception as exc:
            hash_failed[resume_id] = str(exc)
    existing = db.find_existing_processed_many(jd.jd_hash, list(hashes.values()), settings.config_version)

    # 2. Submit all ingest jobs (input order)
    progress.update(batch_id, stage="ingesting")
    pool = get_process_pool(workers) if workers > 0 else None
    own_executor: Optional[Any] = None
    if pool is None:
        n = max(1, settings.ingestion_workers)
        own_executor = (
            ProcessPoolExecutor(max_workers=n) if settings.use_multiprocess_ingestion else ThreadPoolExecutor(max_workers=n)
        )
    futures: Dict[str, Future] = {}
    for resume_id, file_path, _ in items:
        if resume_id in hash_failed or hashes[resume_id] in existing:
            continue
        args = (resume_id, file_path, extra_skills)
        try:
            futures[resume_id] = (pool or own_executor).submit(ingest_and_parse, args)
        except Exception as exc:  # broken/shut-down pool -> run in-thread later
            logger.warning("Ingest submit failed (%s); will run in-thread.", exc)
            if pool is not None:
                reset_process_pool()
                pool = None
                own_executor = own_executor or ThreadPoolExecutor(max_workers=max(1, settings.ingestion_workers))
            futures[resume_id] = own_executor.submit(ingest_and_parse, args)

    def _result(rid: str, fp: str) -> Dict[str, Any]:
        try:
            return futures[rid].result()
        except BrokenProcessPool as exc:
            logger.warning("Process pool broke (%s); re-running %s in-thread.", exc, rid)
            reset_process_pool()
            return ingest_and_parse((rid, fp, extra_skills))
        except Exception as exc:
            logger.exception("Ingest worker crashed for %s: %s", os.path.basename(fp), exc)
            return {"ok": False, "resume_id": rid, "file_path": fp, "error": str(exc)}

    counts = {"processed": 0}
    finisher = ThreadPoolExecutor(max_workers=1, thread_name_prefix="finish-" + batch_id)
    pending: Optional[Future] = None

    def _finish_chunk(ok_records, chunk_section_embs, rec_units, rec_sem, rec_unit_embs, jd_emb_now,
                      skipped_now, failed_now, failures_now) -> None:
        def _score_and_explain(idx_arg: int) -> Dict[str, Any]:
            parsed_obj, chks, fp = ok_records[idx_arg]
            sec_embs = chunk_section_embs[idx_arg] or None
            scoring_res = score_resume(
                parsed_obj,
                jd,
                jd_embedding=jd_emb_now,
                use_transformer=(jd_emb_now is not None),
                precomputed_section_embeddings=sec_embs,
            )
            ev = build_evidence_payload(parsed_obj, jd, scoring_res)
            local = explain_with_evidence(
                parsed_obj, jd, scoring_res, evidence_payload=ev,
                unit_embeddings=rec_unit_embs[idx_arg], req_embeddings=req_embs,
                units=rec_units[idx_arg], sem_idx=rec_sem[idx_arg],
            )
            if legacy_llm:
                expl = _merge_local_into_legacy(explain_with_ollama_or_fallback(ev, allow_llm=True), local)
            else:
                expl = local
            trace = build_pipeline_trace(parsed_obj, jd, scoring_res)
            return {
                "resume_id": parsed_obj.resume_id,
                "parsed_dict": parsed_obj.model_dump(),
                "scoring_dict": scoring_res.model_dump(),
                "explanation_dict": expl.model_dump(),
                "trace_dict": trace.model_dump(),
                "chunks": chks,
                "file_path": fp,
            }

        n_score = min(len(ok_records), settings.scoring_workers)
        if len(ok_records) > 1:
            with ThreadPoolExecutor(max_workers=n_score) as spool:
                db_records = list(spool.map(_score_and_explain, range(len(ok_records))))
        else:
            db_records = [_score_and_explain(0)]

        db.save_processed_resumes_batch(jd.jd_hash, db_records)
        counts["processed"] += len(db_records)
        batch_resume_ids.extend(r["resume_id"] for r in db_records)
        progress.update(batch_id, completed=counts["processed"] + skipped_now + failed_now, stage="ingesting")
        db.create_or_update_batch(
            batch_id=batch_id, job_id=jd.jd_hash, total_files=total,
            processed_count=counts["processed"], skipped_count=skipped_now, failed_count=failed_now,
            status="RUNNING", failures=failures_now,
        )

    written_hashes: set = set()
    chunk_size = max(1, settings.batch_chunk_size)
    try:
        for start in range(0, total, chunk_size):
            chunk = items[start : start + chunk_size]
            ok_records: List[Tuple[ParsedResume, List[Dict[str, Any]], str]] = []
            ok_hashes: List[str] = []

            for resume_id, file_path, orig_name in chunk:
                if resume_id in hash_failed:
                    failed_count += 1
                    failures.append({"resume_id": resume_id, "filename": orig_name, "reason": hash_failed[resume_id]})
                    db.save_candidate_error(resume_id, jd.jd_hash, "", orig_name, file_path, hash_failed[resume_id])
                    continue
                c_hash = hashes[resume_id]
                if c_hash in existing:
                    skipped_count += 1
                    continue
                outcome = _result(resume_id, file_path)
                progress.update(batch_id, inc_ingested=True, current_file=orig_name)
                if c_hash in written_hashes:  # duplicate of a file processed in an earlier chunk of this batch
                    skipped_count += 1
                    continue
                if not outcome["ok"]:
                    failed_count += 1
                    err = outcome["error"]
                    failures.append({"resume_id": resume_id, "filename": orig_name, "reason": err})
                    db.save_candidate_error(resume_id, jd.jd_hash, c_hash, orig_name, file_path, err)
                    continue
                parsed_obj: ParsedResume = outcome["parsed"]
                parsed_obj.filename = orig_name or parsed_obj.filename
                ok_records.append((parsed_obj, build_resume_chunks(parsed_obj), file_path))
                ok_hashes.append(c_hash)

            if ok_records:
                progress.update(batch_id, stage="scoring")
                # 3. ONE batched encode for JD + sections (identical inputs to the previous pipeline)
                max_c = settings.semantic_max_chars
                encode_texts: List[str] = []
                jd_included = jd_embedding is None
                if jd_included:
                    encode_texts.append(jd.jd_text[:max_c])
                section_index: List[Tuple[int, str]] = []
                for rec_idx, (parsed_obj, _, _) in enumerate(ok_records):
                    for sec in ("experience", "projects", "summary", "skills"):
                        txt = parsed_obj.sections.get(sec, "").strip()
                        if txt:
                            section_index.append((rec_idx, sec))
                            encode_texts.append(txt[:max_c])

                chunk_section_embs: List[Dict[str, np.ndarray]] = [{} for _ in ok_records]
                if encode_texts:
                    vecs = _embed_texts_batched(encode_texts)
                    if vecs is not None:
                        offset = 0
                        if jd_included:
                            jd_embedding = vecs[0]
                            offset = 1
                        for v_idx, (rec_idx, sec) in enumerate(section_index):
                            chunk_section_embs[rec_idx][sec] = vecs[offset + v_idx]

                # Explainer evidence units: separate encode call so scoring embeddings stay bit-identical
                rec_units = [build_evidence_units(p) for p, _, _ in ok_records]
                rec_sem = [semantic_unit_indices(u, jd=jd) if req_embs is not None else [] for u in rec_units]
                rec_unit_embs: List[Optional[np.ndarray]] = [None] * len(ok_records)
                if req_embs is not None:
                    unit_texts: List[str] = []
                    owners: List[int] = []
                    for r_i, (u, s) in enumerate(zip(rec_units, rec_sem)):
                        for k in s:
                            unit_texts.append(u[k]["text"][:max_c])
                            owners.append(r_i)
                    if unit_texts:
                        uvecs = _embed_texts_batched(unit_texts)
                        if uvecs is not None:
                            per: List[List[np.ndarray]] = [[] for _ in ok_records]
                            for o, v in zip(owners, uvecs):
                                per[o].append(v)
                            rec_unit_embs = [np.vstack(x) if x else None for x in per]

                if settings.embed_chunks_mode == "sync":
                    all_chk_texts = [c["chunk_text"][:max_c] for _, chks, _ in ok_records for c in chks]
                    chk_vecs = _embed_texts_batched(all_chk_texts)
                    if chk_vecs is not None:
                        cur = 0
                        for _, chks, _ in ok_records:
                            for c in chks:
                                c["embedding"] = np.round(chk_vecs[cur], 5).tolist()
                                cur += 1
                elif settings.embed_chunks_mode == "background":
                    for _, chks, _ in ok_records:
                        for c in chks:
                            bg_chunk_pairs.append((c["chunk_id"], c["chunk_text"]))

                # Hand off scoring + explanation + DB write to the (FIFO, single-thread) finisher so the
                # next chunk's embeddings overlap with this chunk's Python work. Write order is unchanged.
                written_hashes.update(ok_hashes)  # earlier copy is guaranteed to be written first (FIFO)
                if pending is not None:
                    pending.result()  # surface errors early; keeps at most one chunk in flight
                pending = finisher.submit(
                    _finish_chunk, ok_records, chunk_section_embs, rec_units, rec_sem, rec_unit_embs,
                    jd_embedding, skipped_count, failed_count, list(failures),
                )
            else:
                if pending is not None:
                    pending.result()
                    pending = None
                progress.update(batch_id, completed=counts["processed"] + skipped_count + failed_count, stage="ingesting")
                db.create_or_update_batch(
                    batch_id=batch_id, job_id=jd.jd_hash, total_files=total,
                    processed_count=counts["processed"], skipped_count=skipped_count, failed_count=failed_count,
                    status="RUNNING", failures=failures,
                )
        if pending is not None:
            pending.result()
    except Exception:
        for f in futures.values():
            f.cancel()
        progress.update(batch_id, stage="failed")
        raise
    finally:
        finisher.shutdown(wait=True)
        if own_executor is not None:
            own_executor.shutdown(wait=False, cancel_futures=True)
    processed_count = counts["processed"]

    progress.update(batch_id, stage="ranking", current_file=None)
    all_rows = db.get_all_scoring_rows_for_ranking(jd.jd_hash)
    ranked = rank_candidates(all_rows)
    db.save_tiebreaks_for_job(jd.jd_hash, ranked)

    db.create_or_update_batch(
        batch_id=batch_id,
        job_id=jd.jd_hash,
        total_files=total,
        processed_count=processed_count,
        skipped_count=skipped_count,
        failed_count=failed_count,
        status="COMPLETED",
        failures=failures,
        finished=True,
    )
    progress.update(batch_id, stage="completed", completed=total)

    elapsed = time.perf_counter() - t0
    logger.info(
        "Batch %s completed in %.2fs | processed=%d skipped=%d failed=%d",
        batch_id, elapsed, processed_count, skipped_count, failed_count,
    )

    if mode in ("hybrid_top_n", "hybrid_all") and processed_count:
        progress.update_llm(batch_id, mode=mode, status="queued")
        threading.Thread(
            target=_run_polish_pass,
            args=(db, jd, mode, top_n, batch_id, batch_resume_ids),
            daemon=True,
        ).start()

    if bg_chunk_pairs and settings.embed_chunks_mode == "background":
        _BG_EMBED_EXECUTOR.submit(_background_embed_chunks, db, bg_chunk_pairs)

    return db.get_batch_status(batch_id) or {}