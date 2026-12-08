"""High-level Phase 6 chat service with per-session history and intent routing."""

from __future__ import annotations

from typing import Any, Dict, Optional

from app.chat.intent_router import classify_chat_intent
from app.chat.rag_qa import answer_semantic_rag
from app.chat.sql_qa import answer_structured_query
from app.storage.sqlite_store import SQLiteStore, get_store


def ask_resume_chatbot(
    session_id: str,
    question: str,
    job_id: Optional[str] = None,
    store: Optional[SQLiteStore] = None,
) -> Dict[str, Any]:
    """Route question to SQL or RAG over SQLite, cite candidates & metrics, and persist history."""
    db = store or get_store()
    history = db.get_chat_history(session_id, limit=10)
    prior_citations: list = []
    for h in reversed(history):
        if h.get("citations"):
            prior_citations = h["citations"]
            break

    intent = classify_chat_intent(question)
    if intent.kind in ("top_n", "compare", "why_rejected", "filter_query"):
        answer, citations = answer_structured_query(
            db,
            question,
            intent,
            job_id=job_id,
            prior_citations=prior_citations,
        )
    else:
        # Support follow-up referencing prior candidate if none named explicitly
        follow_ids = intent.resume_ids
        if not follow_ids and prior_citations and any(
            pron in question.lower() for pron in ("this candidate", "they", "their", "them", "he ", "she ")
        ):
            follow_ids = [c["resume_id"] for c in prior_citations[:2]]
        answer, citations = answer_semantic_rag(
            db,
            question,
            job_id=job_id,
            resume_ids=follow_ids or None,
            history=history,
        )

    db.append_chat_message(session_id, "user", question, citations=[], job_id=job_id)
    db.append_chat_message(session_id, "assistant", answer, citations=citations, job_id=job_id)

    return {
        "session_id": session_id,
        "intent": intent.kind,
        "answer": answer,
        "citations": citations,
        "history": db.get_chat_history(session_id, limit=20),
    }
