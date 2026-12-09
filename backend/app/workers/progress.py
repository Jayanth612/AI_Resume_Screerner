"""In-memory live progress for running batches (stage, current file, rate, ETA, LLM polish)."""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, Optional

_LOCK = threading.Lock()
_PROGRESS: Dict[str, Dict[str, Any]] = {}


def start(batch_id: str, total: int) -> None:
    with _LOCK:
        if len(_PROGRESS) > 2000:
            for k in list(_PROGRESS)[:1000]:
                _PROGRESS.pop(k, None)
        _PROGRESS[batch_id] = {"stage": "queued", "total": total, "ingested": 0, "completed": 0,
                               "current_file": None, "t0": time.time(), "llm_polish": None}


def update(batch_id: str, **kw: Any) -> None:
    with _LOCK:
        p = _PROGRESS.get(batch_id)
        if p is None:
            return
        if kw.pop("inc_ingested", False):
            p["ingested"] += 1
        p.update(kw)


def update_llm(batch_id: str, **kw: Any) -> None:
    with _LOCK:
        p = _PROGRESS.get(batch_id)
        if p is None:
            return
        cur = p.get("llm_polish") or {}
        cur.update(kw)
        p["llm_polish"] = cur


def get(batch_id: str) -> Optional[Dict[str, Any]]:
    """Public view: stage, current_file, files_per_sec, eta_seconds, ingested_count, llm_polish."""
    with _LOCK:
        p = _PROGRESS.get(batch_id)
        if p is None:
            return None
        p = dict(p)
    elapsed = max(1e-6, time.time() - p["t0"])
    done = max(p["completed"], p["ingested"])
    fps = done / elapsed if done else 0.0
    remaining = max(0, p["total"] - p["completed"])
    eta = 0.0 if p["stage"] in ("completed", "failed") else (remaining / fps if fps > 0 else None)
    return {
        "stage": p["stage"],
        "current_file": p["current_file"],
        "ingested_count": p["ingested"],
        "files_per_sec": round(fps, 2),
        "eta_seconds": round(eta, 1) if eta is not None else None,
        "elapsed_seconds": round(elapsed, 1),
        "llm_polish": p.get("llm_polish"),
    }