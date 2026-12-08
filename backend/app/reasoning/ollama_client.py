"""Local Ollama reasoning client (strict JSON schema, temperature=0, safe fallback)."""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Dict

import httpx

from app.config import settings
from app.core.logging_config import get_logger
from app.reasoning.fallback_explainer import (
    EvidenceClaim,
    GapItem,
    StructuredExplanation,
    generate_deterministic_explanation,
)

logger = get_logger(__name__)

_EXPLANATION_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "strengths": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "claim": {"type": "string"},
                    "evidence": {"type": "string"},
                },
                "required": ["claim", "evidence"],
            },
        },
        "gaps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "gap": {"type": "string"},
                    "impact": {"type": "string"},
                },
                "required": ["gap", "impact"],
            },
        },
        "differentiating_note": {"type": "string"},
    },
    "required": ["summary", "strengths", "gaps", "differentiating_note"],
}


_OLLAMA_PROBE_LOCK = threading.Lock()
_OLLAMA_AVAILABLE_CACHE: tuple[float, bool] = (0.0, False)


def is_ollama_available(force_refresh: bool = False) -> bool:
    """Fast cached health check so unavailable Ollama never stalls batch runs."""
    global _OLLAMA_AVAILABLE_CACHE
    now = time.monotonic()
    ts, status = _OLLAMA_AVAILABLE_CACHE
    if not force_refresh and (now - ts) < 60.0:
        return status
    with _OLLAMA_PROBE_LOCK:
        ts, status = _OLLAMA_AVAILABLE_CACHE
        if not force_refresh and (now - ts) < 60.0:
            return status
        try:
            with httpx.Client(timeout=settings.ollama_probe_timeout_seconds) as client:
                r = client.get(f"{settings.ollama_base_url.rstrip('/')}/api/tags")
                ok = r.status_code == 200
        except Exception:
            ok = False
        _OLLAMA_AVAILABLE_CACHE = (time.monotonic(), ok)
        return ok


def explain_with_ollama_or_fallback(
    evidence: Dict[str, Any],
    allow_llm: bool = True,
) -> StructuredExplanation:
    """
    Use local Ollama to turn structured evidence (never raw text) into an
    evidence-grounded JSON explanation. Falls back cleanly on any error.
    """
    if not allow_llm or not is_ollama_available():
        return generate_deterministic_explanation(evidence)

    prompt = (
        "You are an objective hiring analyst. Using ONLY the structured JSON evidence below, "
        "explain why this candidate received their exact score and decision. "
        "Do NOT invent any facts, skills, dates, or numbers not present in the JSON. "
        "Quote exact snippets or role labels from the evidence for every strength and gap.\n\n"
        f"EVIDENCE:\n{json.dumps(evidence, ensure_ascii=False)}"
    )

    payload = {
        "model": settings.ollama_model,
        "prompt": prompt,
        "stream": False,
        "format": _EXPLANATION_JSON_SCHEMA,
        "options": {
            "temperature": settings.ollama_temperature,
        },
    }

    try:
        with httpx.Client(timeout=settings.ollama_timeout_seconds) as client:
            resp = client.post(f"{settings.ollama_base_url.rstrip('/')}/api/generate", json=payload)
            resp.raise_for_status()
            body = resp.json()
            raw_json = body.get("response", "").strip()
            parsed = json.loads(raw_json)

            strengths = [
                EvidenceClaim(claim=s["claim"], evidence=s["evidence"])
                for s in parsed.get("strengths", [])
                if isinstance(s, dict) and s.get("claim") and s.get("evidence")
            ]
            gaps = [
                GapItem(gap=g["gap"], impact=g["impact"])
                for g in parsed.get("gaps", [])
                if isinstance(g, dict) and g.get("gap") and g.get("impact")
            ]
            summary = str(parsed.get("summary", "")).strip()
            diff_note = str(parsed.get("differentiating_note", "")).strip()
            if not summary or (not strengths and not gaps):
                raise ValueError("Incomplete JSON fields from Ollama")

            bullet_reasons = [f"Strength: {s.claim} — {s.evidence}" for s in strengths[:4]] + [
                f"Gap: {g.gap} ({g.impact})" for g in gaps[:3]
            ]
            return StructuredExplanation(
                source="ollama",
                summary=summary,
                strengths=strengths,
                gaps=gaps,
                differentiating_note=diff_note,
                bullet_reasons=bullet_reasons,
            )
    except Exception as exc:
        logger.debug("Ollama explanation unavailable (%s); using deterministic fallback.", exc)
        return generate_deterministic_explanation(evidence)
