"""Hybrid FTS5 + embedding retrieval over stored resume chunks + grounded Ollama synthesis."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple
import httpx
import numpy as np

from app.config import settings
from app.core.logging_config import get_logger
from app.storage.sqlite_store import SQLiteStore

logger = get_logger(__name__)


def _fts_sanitize_query(question: str) -> str:
    tokens = [re.sub(r"[^a-zA-Z0-9_+#]", "", t) for t in question.split()]
    stopwords = {
        "who", "what", "which", "where", "when", "why", "how", "has", "have", "the",
        "and", "for", "with", "about", "any", "did", "does", "candidate", "candidates",
        "resume", "resumes", "tell", "show", "me", "find", "in", "on", "of", "to", "a",
    }
    terms = [t for t in tokens if len(t) >= 2 and t.lower() not in stopwords]
    if not terms:
        return ""
    return " OR ".join(f'"{t}"' for t in terms[:10])


def retrieve_relevant_chunks(
    store: SQLiteStore,
    question: str,
    job_id: Optional[str] = None,
    resume_ids: Optional[List[str]] = None,
    top_k: int = 8,
) -> List[Dict[str, Any]]:
    """Retrieve matching chunks using SQLite FTS5 + optional cosine rerank on stored embeddings."""
    fts_q = _fts_sanitize_query(question)
    rows: List[Dict[str, Any]] = []

    with store.connect() as conn:
        if fts_q:
            try:
                where = ["resume_chunks_fts MATCH ?"]
                params: List[Any] = [fts_q]
                if job_id:
                    where.append("rc.job_id = ?")
                    params.append(job_id)
                if resume_ids:
                    placeholders = ",".join("?" for _ in resume_ids)
                    where.append(f"rc.resume_id IN ({placeholders})")
                    params.extend(resume_ids)

                sql_rows = conn.execute(
                    f"""
                    SELECT rc.chunk_id, rc.resume_id, rc.section, rc.chunk_text, rc.embedding_json,
                           c.candidate_name, s.final_score, s.decision, t.rank_pos
                    FROM resume_chunks_fts fts
                    JOIN resume_chunks rc ON rc.chunk_id = fts.chunk_id
                    JOIN candidates c ON c.resume_id = rc.resume_id
                    LEFT JOIN scores s ON s.resume_id = rc.resume_id AND s.job_id = rc.job_id
                    LEFT JOIN tiebreaks t ON t.resume_id = rc.resume_id AND t.job_id = rc.job_id
                    WHERE {' AND '.join(where)}
                    ORDER BY rank
                    LIMIT 30
                    """,
                    params,
                ).fetchall()
                rows = [dict(r) for r in sql_rows]
            except Exception as exc:
                logger.debug("FTS5 search failed (%s); falling back to chunk scan.", exc)

        if not rows:
            where = ["1=1"]
            params = []
            if job_id:
                where.append("rc.job_id = ?")
                params.append(job_id)
            if resume_ids:
                placeholders = ",".join("?" for _ in resume_ids)
                where.append(f"rc.resume_id IN ({placeholders})")
                params.extend(resume_ids)
            sql_rows = conn.execute(
                f"""
                SELECT rc.chunk_id, rc.resume_id, rc.section, rc.chunk_text, rc.embedding_json,
                       c.candidate_name, s.final_score, s.decision, t.rank_pos
                FROM resume_chunks rc
                JOIN candidates c ON c.resume_id = rc.resume_id
                LEFT JOIN scores s ON s.resume_id = rc.resume_id AND s.job_id = rc.job_id
                LEFT JOIN tiebreaks t ON t.resume_id = rc.resume_id AND t.job_id = rc.job_id
                WHERE {' AND '.join(where)}
                ORDER BY COALESCE(s.final_score, 0) DESC
                LIMIT 40
                """,
                params,
            ).fetchall()
            rows = [dict(r) for r in sql_rows]

    if not rows:
        return []

    # Optional vector rerank if chunk embeddings are present and ST model is available
    has_embs = any(r.get("embedding_json") for r in rows)
    if has_embs:
        try:
            from app.core.nlp_manager import NLPManager
            st = NLPManager.get_sentence_transformer()
            q_vec = st.encode([question], show_progress_bar=False)[0]
            q_norm = q_vec / (np.linalg.norm(q_vec) + 1e-10)
            scored_rows = []
            for r in rows:
                emb_raw = r.get("embedding_json")
                if emb_raw:
                    v = np.asarray(json.loads(emb_raw), dtype=float)
                    sim = float((v / (np.linalg.norm(v) + 1e-10)) @ q_norm)
                else:
                    sim = 0.0
                r_copy = dict(r)
                r_copy["sim"] = sim
                scored_rows.append(r_copy)
            scored_rows.sort(key=lambda x: -x["sim"])
            return scored_rows[:top_k]
        except Exception:
            pass

    return rows[:top_k]


def answer_semantic_rag(
    store: SQLiteStore,
    question: str,
    job_id: Optional[str] = None,
    resume_ids: Optional[List[str]] = None,
    history: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[str, List[Dict[str, Any]]]:
    """Answer open-ended questions grounded strictly in retrieved SQLite chunks."""
    chunks = retrieve_relevant_chunks(store, question, job_id=job_id, resume_ids=resume_ids, top_k=6)
    if not chunks:
        return (
            "The analyzed resume database does not contain matching records to answer this question.",
            [],
        )

    citations: List[Dict[str, Any]] = []
    seen_rids = set()
    context_blocks: List[str] = []

    for ch in chunks:
        rid = ch["resume_id"]
        name = ch["candidate_name"] or "Unknown"
        score = ch["final_score"]
        score_str = f"{score:.2f}%" if score is not None else "N/A"
        context_blocks.append(
            f"[{name} | {rid} | Score: {score_str} | Decision: {ch.get('decision') or 'N/A'} | Section: {ch['section']}]\n"
            f"{ch['chunk_text'][:550]}"
        )
        if rid not in seen_rids:
            seen_rids.add(rid)
            citations.append(
                {
                    "resume_id": rid,
                    "candidate_name": name,
                    "score": score,
                    "decision": ch.get("decision"),
                    "rank": ch.get("rank_pos"),
                    "snippet": ch["chunk_text"][:160],
                }
            )

    history_text = ""
    if history:
        recent_turns = history[-4:]
        history_text = "\n".join(f"{t['role'].upper()}: {t['content']}" for t in recent_turns)

    prompt = (
        "You are an evidence-grounded recruiting assistant. Answer the user's question using ONLY "
        "the RETRIEVED CANDIDATE ROWS below. Always cite candidate names, resume IDs (RES_...), and "
        "scores/numbers from the rows. If the retrieved rows do not contain the answer, explicitly say so. "
        "Never invent facts.\n\n"
        + (f"RECENT CONVERSATION:\n{history_text}\n\n" if history_text else "")
        + "RETRIEVED CANDIDATE ROWS:\n"
        + "\n---\n".join(context_blocks)
        + f"\n\nQUESTION: {question}\nANSWER:"
    )

    try:
        with httpx.Client(timeout=settings.ollama_timeout_seconds) as client:
            resp = client.post(
                f"{settings.ollama_base_url.rstrip('/')}/api/generate",
                json={
                    "model": settings.ollama_model,
                    "prompt": prompt,
                    "stream": False,
                    "options": {"temperature": settings.ollama_temperature},
                },
            )
            resp.raise_for_status()
            ans = resp.json().get("response", "").strip()
            if ans:
                return ans, citations
    except Exception as exc:
        logger.debug("Ollama chat synthesis unavailable (%s); returning deterministic citation summary.", exc)

    # Deterministic grounded fallback
    lines = ["Based on the retrieved resume records in SQLite:"]
    for ch in chunks[:5]:
        score_str = f"{ch['final_score']:.2f}%" if ch["final_score"] is not None else "N/A"
        snippet = ch["chunk_text"].replace("\n", " ")[:180]
        lines.append(
            f"- {ch['candidate_name']} ({ch['resume_id']}, {score_str}, {ch.get('decision') or 'N/A'}) "
            f"[{ch['section']}]: \"{snippet}...\""
        )
    return "\n".join(lines), citations
