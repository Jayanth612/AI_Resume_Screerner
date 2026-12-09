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


# ---------------------------------------------------------------------------
# Hybrid mode: Ollama only rewrites the LOCAL evidence explainer's summary.
# No thinking, short JSON output, hard timeout, bounded concurrency, grounded-or-fallback.
# ---------------------------------------------------------------------------
import re as _re

_THINK_RE = _re.compile(r"<think>.*?</think>", _re.IGNORECASE | _re.DOTALL)
_NUM_RE = _re.compile(r"\d+(?:\.\d+)?")
_OLLAMA_SEM = threading.BoundedSemaphore(max(1, settings.ollama_concurrency))
_POLISH_SCHEMA = {
    "type": "object",
    "properties": {"summary": {"type": "string"}},
    "required": ["summary"],
}
_BANNED = ("as an ai", "i think", "i cannot", "<think", "let me", "okay,", "json")


def build_polish_evidence(expl: Dict[str, Any], role: str, final_score: float, decision: str) -> Dict[str, Any]:
    """Compact grounded evidence for the LLM (never the raw resume)."""
    facts = expl.get("facts") or {}
    reqs = []
    for m in (expl.get("requirements_match") or [])[:16]:
        ev = (m.get("evidence") or [{}])[0].get("text", "") if m.get("evidence") else ""
        reqs.append({"requirement": m.get("requirement"), "priority": m.get("priority"), "status": m.get("status"),
                     "evidence": ev[:140]})
    return {
        "role": role,
        "score_pct": round(float(final_score or 0.0), 1),
        "decision": decision,
        "candidate": facts.get("candidate_name"),
        "current_title": facts.get("current_title"),
        "current_company": facts.get("current_company"),
        "total_experience_years": facts.get("total_experience_years"),
        "employers": (facts.get("companies") or [])[:5],
        "education": [{k: e.get(k) for k in ("degree", "institution", "year")} for e in (facts.get("education") or [])[:2]],
        "requirements": reqs,
        "achievements": [a.get("text") for a in (facts.get("achievements") or [])[:2]],
        "risks": [r.get("detail") for r in (expl.get("risk_flags") or [])[:3]],
        "local_summary": expl.get("local_summary") or expl.get("summary", ""),
    }


def _is_grounded(summary: str, evidence: Dict[str, Any]) -> bool:
    if not summary or len(summary) < 40 or len(summary) > 1200:
        return False
    low = summary.lower()
    if any(b in low for b in _BANNED):
        return False
    blob = json.dumps(evidence, ensure_ascii=False)
    blob_nums = set(_NUM_RE.findall(blob))
    for n in _NUM_RE.findall(summary):
        if n not in blob_nums and n.rstrip("0").rstrip(".") not in blob_nums:
            return False  # a number that is not in the evidence -> treat as hallucinated
    return True


def polish_summary_with_ollama(
    expl: Dict[str, Any],
    role: str,
    final_score: float,
    decision: str,
    timeout: float | None = None,
) -> str | None:
    """Return a polished, evidence-grounded summary, or None (caller keeps the local summary)."""
    evidence = build_polish_evidence(expl, role, final_score, decision)
    prompt = (
        "Write a 2-4 sentence assessment of this candidate for a recruiter, using ONLY the facts in the JSON. "
        "Mention the strongest matched requirements with their evidence, the most important missing must-haves, "
        "and the decision. Do not add skills, employers, numbers or dates that are not in the JSON. "
        "No preamble, no reasoning, no lists. Respond as JSON: {\"summary\": \"...\"}.\n\n"
        f"EVIDENCE:\n{json.dumps(evidence, ensure_ascii=False)}"
    )
    payload: Dict[str, Any] = {
        "model": settings.ollama_model,
        "prompt": prompt,
        "stream": False,
        "think": False,
        "format": _POLISH_SCHEMA,
        "keep_alive": settings.ollama_keep_alive,
        "options": {
            "temperature": settings.ollama_hybrid_temperature,
            "num_predict": settings.ollama_num_predict,
            "num_ctx": settings.ollama_num_ctx,
        },
    }
    url = f"{settings.ollama_base_url.rstrip('/')}/api/generate"
    t = timeout if timeout is not None else settings.ollama_hybrid_timeout_seconds
    try:
        with _OLLAMA_SEM:
            with httpx.Client(timeout=t) as client:
                resp = client.post(url, json=payload)
                if resp.status_code == 400 and "think" in resp.text.lower():
                    payload.pop("think", None)  # older Ollama without the think flag
                    resp = client.post(url, json=payload)
                resp.raise_for_status()
                raw = str(resp.json().get("response", ""))
        raw = _THINK_RE.sub("", raw).strip()
        start, end = raw.find("{"), raw.rfind("}")
        data = json.loads(raw[start : end + 1]) if start >= 0 and end > start else {"summary": raw}
        summary = _THINK_RE.sub("", str(data.get("summary", ""))).strip()
        return summary if _is_grounded(summary, evidence) else None
    except Exception as exc:
        logger.debug("Ollama polish unavailable (%s); keeping local summary.", exc)
        return None


def apply_polish(expl: Dict[str, Any], polished: str | None, provider: str = "ollama") -> Dict[str, Any]:
    """Return a copy of the explanation dict with the polished summary (or unchanged if None)."""
    out = dict(expl)
    out.setdefault("local_summary", expl.get("summary", ""))
    if polished:
        out["summary"] = polished
        out["source"] = f"hybrid_{provider}"
        out["explanation_source"] = "hybrid"
        out["polish_provider"] = provider
    else:
        out["explanation_source"] = out.get("explanation_source") or "local"
    return out


# ---------------------------------------------------------------------------
# Provider-agnostic helpers (llama.cpp in-process, or Ollama) used by the polish pass and the chatbot.
# ---------------------------------------------------------------------------
_POLISH_SYSTEM = (
    "You edit hiring assessments for recruiters. You are given a DRAFT written from verified resume evidence. "
    "Rewrite it as 2-3 clear, natural sentences. Keep every concrete detail (candidate name, employer, years, "
    "quoted achievements, matched and missing skills) and the decision exactly as in the DRAFT. "
    "The result MUST still state the quoted achievement(s) in quotation marks, the missing/lacking skills, and the "
    "final decision. Only improve the flow; do not drop facts. "
    "Never add skills, employers, numbers, dates or opinions that are not in the DRAFT. Do not call the score high "
    "or low unless the DECISION says so. No preamble, no lists, no markdown. "
    "Reply with a JSON object {\"summary\": \"...\"}."
)

_DECISION_TEXT = {
    "SHORTLISTED": "SHORTLISTED (score at or above the shortlist threshold)",
    "REVIEW": "REVIEW (borderline score, needs a human look)",
    "REJECTED": "REJECTED (score below the review threshold)",
    "FILTERED_OUT": "FILTERED OUT (a hard must-have requirement is missing)",
}


def build_compact_evidence(expl: Dict[str, Any], role: str, final_score: float, decision: str) -> Dict[str, Any]:
    """Tiny prompt payload (~250 tokens): the local draft is the source of truth; keeps CPU prefill fast."""
    facts = expl.get("facts") or {}
    draft = (expl.get("local_summary") or expl.get("summary") or "").strip()
    return {
        "role": role,
        "candidate": facts.get("candidate_name"),
        "score_pct": round(float(final_score or 0.0), 1),
        "decision": _DECISION_TEXT.get(str(decision).upper(), str(decision)),
        "draft": draft[:900],
    }


def _polish_user_prompt(evidence: Dict[str, Any]) -> str:
    return (
        f"ROLE: {evidence.get('role')}\n"
        f"SCORE: {evidence.get('score_pct')}%\n"
        f"DECISION: {evidence.get('decision')}\n"
        f"DRAFT: {evidence.get('draft')}\n\n"
        "Rewrite the DRAFT now."
    )


_CLAIM_MISMATCH = {
    "SHORTLISTED": _re.compile(r"\b(rejected|filtered out|unsuitable|not (a )?(suitable|fit))\b", _re.I),
    "REVIEW": _re.compile(r"\b(shortlisted|rejected|strong (fit|candidate)|excellent)\b", _re.I),
    "REJECTED": _re.compile(r"\b(shortlisted|strong (fit|candidate)|excellent|high score|highly qualified)\b", _re.I),
    "FILTERED_OUT": _re.compile(r"\b(shortlisted|strong (fit|candidate)|excellent|high score|highly qualified)\b", _re.I),
}
_RATIO_RE = _re.compile(r"\b(\d+)\s+(?:out\s+of|of)\s+(\d+)\b", _re.I)
_WORD_RE = _re.compile(r"[A-Za-z][A-Za-z+#.\-]{4,}")


def _vocab_grounded(summary: str, blob: str, min_ratio: float = 0.6) -> bool:
    """Most longer words of the polished text must already occur in the evidence (catches invented content)."""
    words = {w.lower().strip(".-") for w in _WORD_RE.findall(summary)}
    if not words:
        return False
    low = blob.lower()
    hit = sum(1 for w in words if w in low)
    return hit / len(words) >= min_ratio


_SENT_SPLIT = _re.compile(r"(?<=[.!?])\s+(?=[A-Z\u201c\"])")
_GAP_START = _re.compile(r"^(lacks|no evidence of|missing)\b", _re.I)
_DECISION_KEYS = {
    "SHORTLISTED": ("shortlist",),
    "REVIEW": ("review", "borderline"),
    "REJECTED": ("reject",),
    "FILTERED_OUT": ("filtered out",),
}
_DECISION_SENT = _re.compile(r"(filtered out|rejected|shortlisted|borderline|review)", _re.I)


def enforce_key_facts(summary: str, draft: str, decision: str) -> str:
    """Polish may only improve flow: re-append the decision, the main gaps and one evidence quote if the model dropped them."""
    sents = [x.strip() for x in _SENT_SPLIT.split(draft or "") if x.strip()]
    low = summary.lower()
    extra: list[str] = []
    # 1) main gaps ("Lacks X, Y and Z." / "No evidence of ...")
    gap_sents = [x for x in sents if _GAP_START.match(x)]
    if gap_sents:
        names: list[str] = []
        for g in gap_sents:
            body = _re.sub(r"^(lacks|no evidence of|missing)\s+", "", g, flags=_re.I).rstrip(". ")
            names += [n.strip().lower() for n in _re.split(r",\s*|\s+and\s+", body) if n.strip()]
        if names and not any(n in low for n in names):
            extra.append(gap_sents[0])
    # 2) one verbatim evidence quote
    quotes = _re.findall(r"\u201c([^\u201d]{10,})\u201d", draft or "")
    if quotes and not any(q[:30].lower() in low for q in quotes):
        qs = next((x for x in sents if quotes[0][:30] in x), None)
        if qs:
            extra.append(qs)
    # 3) the decision
    keys = _DECISION_KEYS.get(str(decision).upper(), ())
    if keys and not any(k in low for k in keys):
        ds = next((x for x in reversed(sents) if _DECISION_SENT.search(x)), sents[-1] if sents else "")
        if ds:
            extra.append(ds)
    return (summary.rstrip() + " " + " ".join(extra)).strip() if extra else summary


def _extract_summary(raw: str, evidence: Dict[str, Any], decision: str = "") -> str | None:
    raw = _THINK_RE.sub("", raw or "").strip()
    start, end = raw.find("{"), raw.rfind("}")
    data = json.loads(raw[start : end + 1]) if start >= 0 and end > start else {"summary": raw}
    summary = _THINK_RE.sub("", str(data.get("summary", ""))).strip()
    if not _is_grounded(summary, evidence):
        return None
    pat = _CLAIM_MISMATCH.get(str(decision).upper())
    if pat and pat.search(summary) and not pat.search(evidence.get("draft", "")):
        return None  # contradicts the decision
    if not _vocab_grounded(summary, json.dumps(evidence, ensure_ascii=False)):
        return None
    draft_low = evidence.get("draft", "").lower()
    for x, y in _RATIO_RE.findall(summary):  # "N of M requirements" must match the draft exactly
        if f"{x} of {y}" not in draft_low and f"{x} out of {y}" not in draft_low:
            return None
    return enforce_key_facts(summary, evidence.get("draft", ""), decision)


def polish_summary(
    expl: Dict[str, Any],
    role: str,
    final_score: float,
    decision: str,
    timeout: float | None = None,
) -> str | None:
    """Polish via the active provider (llamacpp / ollama). Returns grounded text or None -> keep local summary."""
    from app.reasoning import llm_provider

    evidence = build_compact_evidence(expl, role, final_score, decision)
    try:
        raw = llm_provider.generate_json(_POLISH_SYSTEM, _polish_user_prompt(evidence), _POLISH_SCHEMA, timeout=timeout)
        return _extract_summary(raw, evidence, decision)
    except Exception as exc:
        logger.debug("LLM polish unavailable (%s); keeping local summary.", exc)
        return None


def ollama_generate_json(prompt: str, schema: Dict[str, Any], timeout: float | None = None) -> str:
    """One JSON-constrained Ollama generation (think disabled). Raises on failure."""
    from app.reasoning.llm_provider import LLMUnavailable

    payload: Dict[str, Any] = {
        "model": settings.ollama_model, "prompt": prompt, "stream": False, "think": False, "format": schema,
        "keep_alive": settings.ollama_keep_alive,
        "options": {"temperature": settings.ollama_hybrid_temperature, "num_predict": settings.ollama_num_predict,
                    "num_ctx": settings.ollama_num_ctx},
    }
    url = f"{settings.ollama_base_url.rstrip('/')}/api/generate"
    try:
        with _OLLAMA_SEM:
            with httpx.Client(timeout=timeout if timeout is not None else settings.ollama_hybrid_timeout_seconds) as client:
                resp = client.post(url, json=payload)
                if resp.status_code == 400 and "think" in resp.text.lower():
                    payload.pop("think", None)
                    resp = client.post(url, json=payload)
                resp.raise_for_status()
                return str(resp.json().get("response", ""))
    except Exception as exc:
        raise LLMUnavailable(f"ollama: {exc}") from exc


def ollama_generate_text(prompt: str, timeout: float | None = None) -> str:
    from app.reasoning.llm_provider import LLMUnavailable

    try:
        with httpx.Client(timeout=timeout if timeout is not None else settings.ollama_timeout_seconds) as client:
            resp = client.post(
                f"{settings.ollama_base_url.rstrip('/')}/api/generate",
                json={"model": settings.ollama_model, "prompt": prompt, "stream": False, "think": False,
                      "keep_alive": settings.ollama_keep_alive,
                      "options": {"temperature": settings.ollama_temperature}},
            )
            resp.raise_for_status()
            return str(resp.json().get("response", "")).strip()
    except Exception as exc:
        raise LLMUnavailable(f"ollama: {exc}") from exc
