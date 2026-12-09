"""LLM provider abstraction: in-process llama.cpp (default if a GGUF is present) or Ollama, or none.

Resolution of ``LLM_PROVIDER`` (default ``auto``):
    llamacpp -> the GGUF at LLM_MODEL_PATH exists and ``llama_cpp`` imports
    ollama   -> else, an Ollama server answers on OLLAMA_BASE_URL
    none     -> else (callers keep the local evidence explanation)

The model is only used to *polish* text that the local evidence explainer already produced; it never
sees the raw resume and never changes scores/decisions. No "thinking": llama.cpp is asked for a
grammar-constrained JSON object with bounded ``max_tokens`` and a wall-clock deadline.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.config import BACKEND_DIR, SYSTEM_SPECS, settings
from app.core.logging_config import get_logger

logger = get_logger(__name__)

VALID_PROVIDERS = ("auto", "llamacpp", "ollama", "none")


class LLMUnavailable(RuntimeError):
    """Raised when the selected provider cannot produce output (callers fall back to local text)."""


# ---------------------------------------------------------------------------
# llama.cpp (in-process)
# ---------------------------------------------------------------------------
def model_path() -> Path:
    p = Path(settings.llm_model_path).expanduser()
    return p if p.is_absolute() else (BACKEND_DIR / p)


def model_file_present() -> bool:
    try:
        return model_path().is_file() and model_path().stat().st_size > 50_000_000
    except OSError:
        return False


_LLAMA_IMPORT_OK: Optional[bool] = None


def llama_cpp_installed() -> bool:
    global _LLAMA_IMPORT_OK
    if _LLAMA_IMPORT_OK is None:
        try:
            import llama_cpp  # noqa: F401

            _LLAMA_IMPORT_OK = True
        except Exception as exc:  # ImportError or broken DLL
            logger.info("llama-cpp-python not importable (%s).", exc)
            _LLAMA_IMPORT_OK = False
    return _LLAMA_IMPORT_OK


def _threads() -> int:
    if settings.llm_threads and settings.llm_threads > 0:
        return settings.llm_threads
    phys = int(SYSTEM_SPECS.get("physical_cpus") or os.cpu_count() or 4)
    return max(1, phys - 1) if phys >= 4 else max(1, phys)


class _LlamaCppRuntime:
    """Lazy, thread-safe singleton around one ``llama_cpp.Llama`` instance."""

    def __init__(self) -> None:
        self._load_lock = threading.Lock()
        self._gen_lock = threading.Lock()  # a llama.cpp context is not re-entrant
        self._llm: Any = None
        self._loaded_path: Optional[str] = None
        self._load_error: Optional[str] = None
        self.load_seconds: Optional[float] = None

    @property
    def loaded(self) -> bool:
        return self._llm is not None

    @property
    def load_error(self) -> Optional[str]:
        return self._load_error

    def _get(self) -> Any:
        path = str(model_path())
        if self._llm is not None and self._loaded_path == path:
            return self._llm
        with self._load_lock:
            if self._llm is not None and self._loaded_path == path:
                return self._llm
            if not model_file_present():
                raise LLMUnavailable(f"model file not found: {path}")
            try:
                from llama_cpp import Llama

                t0 = time.perf_counter()
                self._llm = Llama(
                    model_path=path,
                    n_ctx=int(settings.llm_ctx),
                    n_threads=_threads(),
                    n_threads_batch=_threads(),
                    n_batch=512,
                    use_mmap=True,
                    verbose=False,
                )
                self._loaded_path = path
                self._load_error = None
                self.load_seconds = round(time.perf_counter() - t0, 2)
                logger.info("Loaded GGUF %s in %.1fs (ctx=%s threads=%s)", Path(path).name, self.load_seconds,
                            settings.llm_ctx, _threads())
            except Exception as exc:
                self._load_error = f"{type(exc).__name__}: {exc}"
                logger.warning("Could not load GGUF model %s: %s", path, exc)
                raise LLMUnavailable(self._load_error) from exc
            return self._llm

    def chat(
        self,
        messages: List[Dict[str, str]],
        *,
        schema: Optional[Dict[str, Any]],
        max_tokens: int,
        temperature: float,
        timeout: float,
    ) -> str:
        deadline = time.monotonic() + max(1.0, float(timeout))
        llm = self._get()
        if not self._gen_lock.acquire(timeout=max(0.1, deadline - time.monotonic())):
            raise LLMUnavailable("local model busy (timeout waiting for the generation slot)")
        try:
            kwargs: Dict[str, Any] = dict(
                messages=messages,
                max_tokens=int(max_tokens),
                temperature=float(temperature),
                top_p=0.9,
                repeat_penalty=1.1,
                stream=True,  # lets us enforce a wall-clock deadline between tokens
            )
            if schema is not None:
                kwargs["response_format"] = {"type": "json_object", "schema": schema}
            parts: List[str] = []
            finish: Optional[str] = None
            stream = llm.create_chat_completion(**kwargs)
            try:
                for chunk in stream:
                    choice = chunk["choices"][0]
                    parts.append(choice.get("delta", {}).get("content") or "")
                    finish = choice.get("finish_reason") or finish
                    if time.monotonic() > deadline:
                        raise LLMUnavailable("local model timed out")
            finally:
                close = getattr(stream, "close", None)
                if callable(close):
                    close()
            if finish == "length" and schema is not None:
                raise LLMUnavailable("local model hit max_tokens before finishing the JSON")
            return "".join(parts)
        finally:
            self._gen_lock.release()

    def unload(self) -> None:
        with self._load_lock:
            self._llm = None
            self._loaded_path = None


_RUNTIME = _LlamaCppRuntime()


def get_runtime() -> _LlamaCppRuntime:
    return _RUNTIME


# ---------------------------------------------------------------------------
# Provider resolution
# ---------------------------------------------------------------------------
def configured_provider() -> str:
    p = (settings.llm_provider or "auto").strip().lower()
    return p if p in VALID_PROVIDERS else "auto"


def _ollama_ok(force: bool = False) -> bool:
    from app.reasoning.ollama_client import is_ollama_available

    return is_ollama_available(force_refresh=force)


def resolve_provider(force_refresh: bool = False) -> str:
    """Return the provider that would be used right now: 'llamacpp' | 'ollama' | 'none'."""
    cfg = configured_provider()
    if cfg == "none":
        return "none"
    if cfg in ("auto", "llamacpp"):
        if model_file_present() and llama_cpp_installed() and _RUNTIME.load_error is None:
            return "llamacpp"
        if cfg == "llamacpp":
            return "none"
    if cfg in ("auto", "ollama") and _ollama_ok(force_refresh):
        return "ollama"
    return "none"


def is_llm_available(force_refresh: bool = False) -> bool:
    return resolve_provider(force_refresh) != "none"


def llm_concurrency() -> int:
    """llama.cpp runs one generation at a time (it already uses all threads); Ollama can overlap."""
    return 1 if resolve_provider() == "llamacpp" else max(1, settings.ollama_concurrency)


def active_model_name() -> str:
    prov = resolve_provider()
    if prov == "llamacpp":
        return model_path().name
    if prov == "ollama":
        return settings.ollama_model
    return ""


def provider_status(probe_ollama: bool = True) -> Dict[str, Any]:
    """Cheap status for GET /api/config (never loads the model)."""
    cfg = configured_provider()
    present = model_file_present()
    installed = llama_cpp_installed() if present or cfg in ("auto", "llamacpp") else False
    active = resolve_provider()
    ollama_up = False
    if probe_ollama and cfg in ("auto", "ollama"):
        ollama_up = _ollama_ok()
    if active == "llamacpp":
        note = "Local in-process model ready (loads on first use)." if not _RUNTIME.loaded else "Local in-process model loaded."
    elif active == "ollama":
        note = "Using Ollama server."
    elif cfg == "none":
        note = "LLM disabled (LLM_PROVIDER=none); local evidence explanations only."
    elif _RUNTIME.load_error:
        note = f"Local model failed to load ({_RUNTIME.load_error}); local evidence explanations only."
    elif not present:
        note = "No local model file; run scripts/download_model.py (or start Ollama). Local evidence explanations are used."
    elif not installed:
        note = "llama-cpp-python is not installed; local evidence explanations are used."
    else:
        note = "No LLM available; local evidence explanations are used."
    return {
        "configured": cfg,
        "active": active,
        "available": active != "none",
        "model": active_model_name(),
        "note": note,
        "llamacpp": {
            "installed": installed,
            "model_path": str(model_path()),
            "model_present": present,
            "loaded": _RUNTIME.loaded,
            "load_seconds": _RUNTIME.load_seconds,
            "threads": _threads(),
            "ctx": settings.llm_ctx,
            "max_tokens": settings.llm_max_tokens,
            "error": _RUNTIME.load_error,
        },
        "ollama": {"base_url": settings.ollama_base_url, "model": settings.ollama_model, "reachable": ollama_up},
    }


# ---------------------------------------------------------------------------
# Generation entry points (raise LLMUnavailable on any failure; callers fall back to local text)
# ---------------------------------------------------------------------------
def generate_json(
    system: str,
    user: str,
    schema: Dict[str, Any],
    *,
    max_tokens: Optional[int] = None,
    temperature: Optional[float] = None,
    timeout: Optional[float] = None,
) -> str:
    """One JSON-constrained completion from the active provider; returns the raw JSON string."""
    prov = resolve_provider()
    if prov == "llamacpp":
        return _RUNTIME.chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            schema=schema,
            max_tokens=max_tokens or settings.llm_max_tokens,
            temperature=settings.llm_temperature if temperature is None else temperature,
            timeout=timeout or settings.llm_timeout_seconds,
        )
    if prov == "ollama":
        from app.reasoning.ollama_client import ollama_generate_json

        return ollama_generate_json(system + "\n\n" + user, schema, timeout=timeout)
    raise LLMUnavailable("no LLM provider available")


def generate_text(
    system: str,
    user: str,
    *,
    max_tokens: Optional[int] = None,
    temperature: float = 0.1,
    timeout: Optional[float] = None,
) -> str:
    """Plain-text completion (chatbot synthesis)."""
    prov = resolve_provider()
    if prov == "llamacpp":
        return _RUNTIME.chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            schema=None,
            max_tokens=max_tokens or settings.llm_chat_max_tokens,
            temperature=temperature,
            timeout=timeout or settings.llm_chat_timeout_seconds,
        )
    if prov == "ollama":
        from app.reasoning.ollama_client import ollama_generate_text

        return ollama_generate_text(system + "\n\n" + user, timeout=timeout)
    raise LLMUnavailable("no LLM provider available")
