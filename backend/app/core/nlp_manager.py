"""NLP model manager — single shared instances configured from app.config."""

from __future__ import annotations

import threading
from app.config import settings
from app.core.logging_config import get_logger

logger = get_logger(__name__)


class NLPManager:
    _spacy = None
    _st_model = None

    _lock_spacy = threading.Lock()
    _lock_st = threading.Lock()

    @classmethod
    def get_spacy(cls):
        if cls._spacy is None:
            with cls._lock_spacy:
                if cls._spacy is None:
                    import spacy
                    try:
                        nlp = spacy.load(settings.spacy_model, disable=["ner"])
                        nlp.max_length = 2_000_000
                        cls._spacy = nlp
                    except OSError as exc:
                        raise RuntimeError(
                            f"spaCy model '{settings.spacy_model}' not found. "
                            f"Run: python -m spacy download {settings.spacy_model}"
                        ) from exc
        return cls._spacy

    @classmethod
    def get_spacy_no_ner(cls):
        return cls.get_spacy()

    @classmethod
    def get_sentence_transformer(cls):
        if cls._st_model is None:
            with cls._lock_st:
                if cls._st_model is None:
                    try:
                        import torch
                        from app.config import SYSTEM_SPECS
                        torch.set_num_threads(max(1, int(SYSTEM_SPECS["physical_cpus"])))
                    except Exception:
                        pass
                    from sentence_transformers import SentenceTransformer
                    try:
                        # Prefer local HuggingFace cache immediately without network stalls
                        cls._st_model = SentenceTransformer(
                            settings.embedding_model,
                            local_files_only=True,
                        )
                    except Exception:
                        cls._st_model = SentenceTransformer(settings.embedding_model)
        return cls._st_model

    @classmethod
    def prewarm(cls):
        """Optionally load local models at startup when installed."""
        try:
            cls.get_spacy()
        except Exception as exc:
            logger.warning("spaCy prewarm skipped: %s", exc)
        try:
            cls.get_sentence_transformer()
        except Exception as exc:
            logger.warning("SentenceTransformer prewarm skipped: %s", exc)
