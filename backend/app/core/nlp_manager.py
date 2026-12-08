"""
NLP model manager — single shared instances, thread-safe lazy init.

spaCy model variants:
  get_spacy()         disable=['ner'] — used for everything (batch + single resume)
                      Keeps tok2vec → tagger → parser chain intact so POS tags,
                      dependency relations and sentence boundaries all work correctly.
                      NER is handled by fast regex in ner_engine.py instead.
  get_spacy_full()    all pipes enabled — only used if explicit NER is ever needed

SentenceTransformer:
  Used only for the JD embedding (once per unique JD, cached).
  Never called inside the per-resume pipeline hot-path.
"""

import threading
import spacy


class NLPManager:
    _spacy      = None   # disable=['ner']  — the main model
    _st_model   = None

    _lock_spacy = threading.Lock()
    _lock_st    = threading.Lock()

    @classmethod
    def get_spacy(cls):
        """
        Returns spaCy with NER disabled.
        tok2vec → tagger → parser are all active, so POS tags, dependency
        relations and sentence boundaries work correctly.
        NER is replaced by regex in ner_engine.py.
        """
        if cls._spacy is None:
            with cls._lock_spacy:
                if cls._spacy is None:
                    try:
                        nlp = spacy.load("en_core_web_sm", disable=["ner"])
                        nlp.max_length = 2_000_000
                        cls._spacy = nlp
                    except OSError:
                        raise RuntimeError(
                            "spaCy model 'en_core_web_sm' not found. "
                            "Run: python -m spacy download en_core_web_sm"
                        )
        return cls._spacy

    # Keep this alias so batch_ingestion import still works
    @classmethod
    def get_spacy_no_ner(cls):
        return cls.get_spacy()

    @classmethod
    def get_sentence_transformer(cls):
        """
        Returns the SentenceTransformer.
        Call only for JD embedding (once per unique JD, cached by upload router).
        Do NOT call inside the per-resume pipeline.
        """
        if cls._st_model is None:
            with cls._lock_st:
                if cls._st_model is None:
                    from sentence_transformers import SentenceTransformer
                    cls._st_model = SentenceTransformer("all-MiniLM-L6-v2")
        return cls._st_model

    @classmethod
    def prewarm(cls):
        """Load all models at startup to avoid cold-start latency on first request."""
        cls.get_spacy()
        cls.get_sentence_transformer()
