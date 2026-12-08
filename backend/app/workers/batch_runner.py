"""Resumable chunked batch runner tuned for system CPU/RAM specs with parallel worker threads."""

from __future__ import annotations

import os
import threading
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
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
from app.reasoning.ollama_client import explain_with_ollama_or_fallback, is_ollama_available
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


def _background_embed_chunks(db: SQLiteStore, chunk_pairs: List[Tuple[str, str]]) -> None:
    """Populate chunk vectors asynchronously without delaying batch completion."""
    if not chunk_pairs:
        return
    try:
        vecs = _embed_texts_batched([txt[:settings.semantic_max_chars] for _, txt in chunk_pairs])
        if vecs:
            updates = [
                (cid, np.round(vec, 5).tolist())
                for (cid, _), vec in zip(chunk_pairs, vecs)
            ]
            db.update_chunk_embeddings(updates)
            logger.info("Background chunk embedding complete for %d chunks.", len(updates))
    except Exception as exc:
        logger.debug("Background chunk embedding skipped: %s", exc)


def process_batch_resumable(
    batch_id: str,
    items: List[Tuple[str, str, str]],  # (resume_id, file_path, original_filename)
    jd: JobRequirements,
    allow_llm_explain: bool = True,
    store: Optional[SQLiteStore] = None,
) -> Dict[str, Any]:
    """
    Process a batch in resumable chunks using system-tuned worker threads:
      1. Skip items already processed by (content_hash, job_id, config_version)
      2. Parallel worker threads (or processes if configured) for ingestion + section parsing
      3. ONE batched SentenceTransformer call for JD + all section texts in the chunk
      4. Parallel worker threads for scoring, evidence reasoning (with cached Ollama probe), and trace
      5. Single SQLite WAL transaction per chunk + background chunk embedding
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

    total = len(items)
    processed_count = 0
    skipped_count = 0
    failed_count = 0
    failures: List[Dict[str, str]] = []

    db.create_or_update_batch(
        batch_id=batch_id,
        job_id=jd.jd_hash,
        total_files=total,
        status="RUNNING",
    )

    # Probe Ollama once up front so 100 resumes never block on dead localhost TCP timeouts
    llm_enabled = allow_llm_explain and is_ollama_available()
    extra_skills = jd.must_have_skills + jd.preferred_skills
    jd_embedding: Optional[np.ndarray] = None
    bg_chunk_pairs: List[Tuple[str, str]] = []

    logger.info(
        "Batch %s starting: %d files | workers(ingest=%d, score=%d, mp=%s) | specs=%s",
        batch_id,
        total,
        settings.ingestion_workers,
        settings.scoring_workers,
        settings.use_multiprocess_ingestion,
        SYSTEM_SPECS,
    )

    chunk_size = max(1, settings.batch_chunk_size)
    for start in range(0, total, chunk_size):
        chunk = items[start : start + chunk_size]
        to_run: List[Tuple[str, str, List[str]]] = []
        hash_map: Dict[str, Tuple[str, str]] = {}

        for resume_id, file_path, orig_name in chunk:
            try:
                c_hash = compute_file_hash(file_path)
            except Exception as exc:
                failed_count += 1
                failures.append({"resume_id": resume_id, "filename": orig_name, "reason": str(exc)})
                db.save_candidate_error(resume_id, jd.jd_hash, "", orig_name, file_path, str(exc))
                continue

            existing_id = db.find_existing_processed(jd.jd_hash, c_hash, settings.config_version)
            if existing_id:
                skipped_count += 1
                continue

            hash_map[resume_id] = (c_hash, orig_name)
            to_run.append((resume_id, file_path, extra_skills))

        if to_run:
            # 1. Parallel Ingestion & Parsing (ThreadPool avoids Windows spawn overhead on 6.3GB RAM)
            n_ingest = min(len(to_run), settings.ingestion_workers)
            if len(to_run) > 1 and settings.use_multiprocess_ingestion:
                try:
                    with ProcessPoolExecutor(max_workers=n_ingest) as pool:
                        parsed_outcomes = list(pool.map(_ingest_and_parse_task, to_run))
                except Exception as exc:
                    logger.warning("ProcessPool fallback to ThreadPool (%s)", exc)
                    with ThreadPoolExecutor(max_workers=n_ingest) as pool:
                        parsed_outcomes = list(pool.map(_ingest_and_parse_task, to_run))
            elif len(to_run) > 1:
                with ThreadPoolExecutor(max_workers=n_ingest) as pool:
                    parsed_outcomes = list(pool.map(_ingest_and_parse_task, to_run))
            else:
                parsed_outcomes = [_ingest_and_parse_task(to_run[0])]

            ok_records: List[Tuple[ParsedResume, List[Dict[str, Any]], str]] = []
            for outcome in parsed_outcomes:
                rid = outcome["resume_id"]
                fp = outcome["file_path"]
                c_hash, orig_name = hash_map[rid]
                if not outcome["ok"]:
                    failed_count += 1
                    err = outcome["error"]
                    failures.append({"resume_id": rid, "filename": orig_name, "reason": err})
                    db.save_candidate_error(rid, jd.jd_hash, c_hash, orig_name, fp, err)
                    continue

                parsed_obj: ParsedResume = outcome["parsed"]
                parsed_obj.filename = orig_name or parsed_obj.filename
                chks = build_resume_chunks(parsed_obj)
                ok_records.append((parsed_obj, chks, fp))

            if ok_records:
                # 2. ONE batched SentenceTransformer encode for JD + all resume sections in this chunk
                max_c = settings.semantic_max_chars
                encode_texts: List[str] = []
                if jd_embedding is None:
                    encode_texts.append(jd.jd_text[:max_c])
                    jd_included = True
                else:
                    jd_included = False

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

                # Optional synchronous chunk embeddings if explicitly configured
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

                # 3. Parallel worker threads for scoring + reasoning + trace
                def _score_and_explain(idx_arg: int) -> Dict[str, Any]:
                    parsed_obj, chks, fp = ok_records[idx_arg]
                    sec_embs = chunk_section_embs[idx_arg] or None
                    scoring_res = score_resume(
                        parsed_obj,
                        jd,
                        jd_embedding=jd_embedding,
                        use_transformer=(jd_embedding is not None),
                        precomputed_section_embeddings=sec_embs,
                    )
                    ev = build_evidence_payload(parsed_obj, jd, scoring_res)
                    expl = explain_with_ollama_or_fallback(ev, allow_llm=llm_enabled)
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
                    with ThreadPoolExecutor(max_workers=n_score) as pool:
                        db_records = list(pool.map(_score_and_explain, range(len(ok_records))))
                else:
                    db_records = [_score_and_explain(0)]

                # 4. Single SQLite WAL transaction for the entire chunk
                db.save_processed_resumes_batch(jd.jd_hash, db_records)
                processed_count += len(db_records)

        db.create_or_update_batch(
            batch_id=batch_id,
            job_id=jd.jd_hash,
            total_files=total,
            processed_count=processed_count,
            skipped_count=skipped_count,
            failed_count=failed_count,
            status="RUNNING",
            failures=failures,
        )

    # Recompute deterministic ranking & tiebreaks across all processed candidates for this job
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

    elapsed = time.perf_counter() - t0
    logger.info(
        "Batch %s completed in %.2fs | processed=%d skipped=%d failed=%d",
        batch_id,
        elapsed,
        processed_count,
        skipped_count,
        failed_count,
    )

    if bg_chunk_pairs and settings.embed_chunks_mode == "background":
        threading.Thread(
            target=_background_embed_chunks,
            args=(db, bg_chunk_pairs),
            daemon=True,
        ).start()

    return db.get_batch_status(batch_id) or {}
