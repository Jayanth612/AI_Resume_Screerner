"""Tests for the LLM provider abstraction (llama.cpp mocked: no model or network needed)."""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import settings
from app.reasoning import llm_provider, ollama_client

EVIDENCE_EXPL = {
    "summary": "Alice Builder is a Backend Engineer at CloudCore with 5 years of experience. Meets 1 of 1 must-have requirements; for Python, for example: \u201cBuilt FastAPI services in Python at CloudCore\u201d. Shortlisted at 80.0%.",
    "facts": {"candidate_name": "Alice Builder", "current_title": "Backend Engineer", "current_company": "CloudCore",
              "total_experience_years": 5, "companies": ["CloudCore"], "education": [], "achievements": []},
    "requirements_match": [{"requirement": "Python", "priority": "must", "status": "met",
                            "evidence": [{"text": "Built FastAPI services in Python at CloudCore"}]}],
    "risk_flags": [],
}


class _FakeLlama:
    calls: list = []
    delay = 0.0
    finish = "stop"
    reply = json.dumps({"summary": "Alice Builder built FastAPI services in Python at CloudCore, so she is shortlisted at 80.0%."})

    def __init__(self, **kwargs):
        _FakeLlama.init_kwargs = kwargs

    def create_chat_completion(self, **kwargs):
        _FakeLlama.calls.append(kwargs)
        assert kwargs.get("stream") is True
        text = _FakeLlama.reply
        step = max(1, len(text) // 4)

        def _gen():
            for i in range(0, len(text), step):
                yield {"choices": [{"delta": {"content": text[i : i + step]}, "finish_reason": None}]}
                if _FakeLlama.delay:
                    time.sleep(_FakeLlama.delay)
            yield {"choices": [{"delta": {}, "finish_reason": _FakeLlama.finish}]}

        return _gen()


def _fake_llama_module():
    return SimpleNamespace(Llama=_FakeLlama)


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.model = Path(self._tmp.name) / "fake.gguf"
        with open(self.model, "wb") as fh:
            fh.truncate(60_000_000)  # sparse; passes the size sanity check
        self._patches = [
            mock.patch.object(settings, "llm_model_path", str(self.model)),
            mock.patch.object(settings, "llm_provider", "auto"),
            mock.patch.object(llm_provider, "_LLAMA_IMPORT_OK", True),
            mock.patch.dict(sys.modules, {"llama_cpp": _fake_llama_module()}),
        ]
        for p in self._patches:
            p.start()
        llm_provider._RUNTIME.unload()
        llm_provider._RUNTIME._load_error = None
        _FakeLlama.calls = []

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        llm_provider._RUNTIME.unload()
        llm_provider._RUNTIME._load_error = None
        self._tmp.cleanup()


class TestResolution(_Base):
    def test_auto_prefers_llamacpp_when_model_present(self):
        self.assertEqual(llm_provider.resolve_provider(), "llamacpp")
        self.assertTrue(llm_provider.is_llm_available())
        self.assertEqual(llm_provider.llm_concurrency(), 1)

    def test_auto_falls_to_ollama_then_none(self):
        with mock.patch.object(settings, "llm_model_path", str(Path(self._tmp.name) / "missing.gguf")):
            with mock.patch.object(llm_provider, "_ollama_ok", return_value=True):
                self.assertEqual(llm_provider.resolve_provider(), "ollama")
            with mock.patch.object(llm_provider, "_ollama_ok", return_value=False):
                self.assertEqual(llm_provider.resolve_provider(), "none")
                self.assertFalse(llm_provider.is_llm_available())

    def test_explicit_providers(self):
        with mock.patch.object(settings, "llm_provider", "none"):
            self.assertEqual(llm_provider.resolve_provider(), "none")
        with mock.patch.object(settings, "llm_provider", "ollama"), mock.patch.object(llm_provider, "_ollama_ok", return_value=False):
            self.assertEqual(llm_provider.resolve_provider(), "none")
        with mock.patch.object(settings, "llm_provider", "llamacpp"):
            self.assertEqual(llm_provider.resolve_provider(), "llamacpp")

    def test_status_does_not_load_model(self):
        st = llm_provider.provider_status(probe_ollama=False)
        self.assertEqual(st["active"], "llamacpp")
        self.assertFalse(st["llamacpp"]["loaded"])
        self.assertTrue(st["llamacpp"]["model_present"])
        self.assertFalse(hasattr(_FakeLlama, "init_kwargs"))

    def test_status_when_model_missing(self):
        with mock.patch.object(settings, "llm_model_path", str(Path(self._tmp.name) / "missing.gguf")), \
             mock.patch.object(llm_provider, "_ollama_ok", return_value=False):
            st = llm_provider.provider_status()
        self.assertEqual(st["active"], "none")
        self.assertFalse(st["available"])
        self.assertIn("download_model", st["note"])


class TestLlamaCppGeneration(_Base):
    def test_json_generation_uses_schema_bounds_and_singleton(self):
        schema = {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]}
        with mock.patch.object(settings, "llm_max_tokens", 123), mock.patch.object(settings, "llm_threads", 3):
            out1 = llm_provider.generate_json("sys", "usr", schema)
            _FakeLlama.init_kwargs.pop("x", None)
            first_init = dict(_FakeLlama.init_kwargs)
            llm_provider.generate_json("sys", "usr", schema)
        self.assertIn("summary", json.loads(out1))
        call = _FakeLlama.calls[0]
        self.assertTrue(call["stream"])
        self.assertEqual(call["response_format"], {"type": "json_object", "schema": schema})
        self.assertEqual(call["max_tokens"], 123)
        self.assertEqual(call["messages"][0]["role"], "system")
        self.assertEqual(first_init["n_threads"], 3)
        self.assertFalse(first_init["verbose"])
        self.assertEqual(len(_FakeLlama.calls), 2)
        self.assertTrue(llm_provider.get_runtime().loaded)

    def test_text_generation_has_no_json_constraint(self):
        _FakeLlama.reply = "Alice Builder (RES_1, 80.00%) is the best match."
        try:
            out = llm_provider.generate_text("sys", "usr")
        finally:
            _FakeLlama.reply = json.dumps({"summary": "Alice Builder built FastAPI services in Python at CloudCore, so she is shortlisted at 80.0%."})
        self.assertIn("Alice Builder", out)
        self.assertNotIn("response_format", _FakeLlama.calls[0])

    def test_load_failure_raises_and_disables_provider(self):
        class _Boom:
            def __init__(self, **k):
                raise RuntimeError("bad gguf")

        with mock.patch.dict(sys.modules, {"llama_cpp": SimpleNamespace(Llama=_Boom)}):
            with self.assertRaises(llm_provider.LLMUnavailable):
                llm_provider.generate_json("s", "u", {"type": "object"})
        with mock.patch.object(llm_provider, "_ollama_ok", return_value=False):
            self.assertEqual(llm_provider.resolve_provider(), "none")  # no retry storm


class TestTimeoutAndLength(_Base):
    def test_timeout_raises(self):
        _FakeLlama.delay = 0.3
        try:
            with self.assertRaises(llm_provider.LLMUnavailable):
                llm_provider.generate_json("s", "u", {"type": "object"}, timeout=1.0)
        finally:
            _FakeLlama.delay = 0.0

    def test_truncated_json_raises(self):
        _FakeLlama.finish = "length"
        try:
            with self.assertRaises(llm_provider.LLMUnavailable):
                llm_provider.generate_json("s", "u", {"type": "object"})
        finally:
            _FakeLlama.finish = "stop"


class TestPolishViaProvider(_Base):
    def test_polish_summary_ok(self):
        out = ollama_client.polish_summary(EVIDENCE_EXPL, "Backend Engineer", 80.0, "SHORTLISTED")
        self.assertIsNotNone(out)
        self.assertIn("Alice Builder", out)
        self.assertNotIn("alice@example.com", json.dumps(_FakeLlama.calls[0]["messages"]))

    def test_hallucinated_number_falls_back(self):
        _FakeLlama.reply = json.dumps({"summary": "Alice Builder has 27 years of experience and led 950 engineers at CloudCore."})
        try:
            self.assertIsNone(ollama_client.polish_summary(EVIDENCE_EXPL, "Backend Engineer", 80.0, "SHORTLISTED"))
        finally:
            _FakeLlama.reply = json.dumps({"summary": "Alice Builder built FastAPI services in Python at CloudCore, so she is shortlisted at 80.0%."})

    def test_garbage_and_exceptions_fall_back(self):
        _FakeLlama.reply = '{"summary": "trunc'
        try:
            self.assertIsNone(ollama_client.polish_summary(EVIDENCE_EXPL, "Backend Engineer", 80.0, "SHORTLISTED"))
        finally:
            _FakeLlama.reply = json.dumps({"summary": "Alice Builder built FastAPI services in Python at CloudCore, so she is shortlisted at 80.0%."})

    def test_no_provider_returns_none(self):
        with mock.patch.object(settings, "llm_provider", "none"):
            self.assertIsNone(ollama_client.polish_summary(EVIDENCE_EXPL, "Backend Engineer", 80.0, "SHORTLISTED"))
        self.assertEqual(_FakeLlama.calls, [])

    def test_apply_polish_records_provider(self):
        out = ollama_client.apply_polish({"summary": "local"}, "new text", "llamacpp")
        self.assertEqual(out["source"], "hybrid_llamacpp")
        self.assertEqual(out["polish_provider"], "llamacpp")
        self.assertEqual(out["local_summary"], "local")


class TestKeyFactEnforcement(unittest.TestCase):
    DRAFT = (
        "IT Engineer is an IT Engineer at Loomis, with 18.0 years of experience. Meets 2 of 17 must-have requirements; "
        "for SQL, for example: \u201cCreated and reorganized SQL queries and scripts\u201d. "
        "Lacks JavaScript, TypeScript and React. Filtered out (Missing must-have skill(s): JavaScript) despite a 43.1% score."
    )

    def test_appends_dropped_decision_gaps_and_quote(self):
        out = ollama_client.enforce_key_facts("IT Engineer at Loomis meets 2 of 17.", self.DRAFT, "FILTERED_OUT")
        self.assertIn("Lacks JavaScript, TypeScript and React.", out)
        self.assertIn("Created and reorganized SQL queries", out)
        self.assertIn("Filtered out", out)

    def test_keeps_text_when_facts_present(self):
        good = ("IT Engineer at Loomis meets 2 of 17, e.g. \u201cCreated and reorganized SQL queries and scripts\u201d; "
                "lacks JavaScript and React, so the candidate is filtered out.")
        self.assertEqual(ollama_client.enforce_key_facts(good, self.DRAFT, "FILTERED_OUT"), good)

    def test_polish_summary_keeps_facts_end_to_end(self):
        expl = {"summary": self.DRAFT, "local_summary": self.DRAFT, "facts": {"candidate_name": "IT Engineer"}}
        with mock.patch.object(settings, "llm_provider", "llamacpp"), \
             mock.patch.object(settings, "llm_model_path", __file__), \
             mock.patch.object(llm_provider, "model_file_present", return_value=True), \
             mock.patch.object(llm_provider, "llama_cpp_installed", return_value=True), \
             mock.patch.object(llm_provider._RUNTIME, "chat",
                               return_value=json.dumps({"summary": "IT Engineer at Loomis has 18.0 years of experience and meets 2 of 17 requirements."})):
            out = ollama_client.polish_summary(expl, "Full Stack Engineer", 43.1, "FILTERED_OUT")
        self.assertIsNotNone(out)
        self.assertIn("Filtered out", out)
        self.assertIn("JavaScript", out)

    def test_wrong_requirement_ratio_is_rejected(self):
        expl = {"summary": self.DRAFT, "local_summary": self.DRAFT, "facts": {}}
        with mock.patch.object(llm_provider, "model_file_present", return_value=True), \
             mock.patch.object(llm_provider, "llama_cpp_installed", return_value=True), \
             mock.patch.object(settings, "llm_provider", "llamacpp"), \
             mock.patch.object(llm_provider._RUNTIME, "chat",
                               return_value=json.dumps({"summary": "IT Engineer at Loomis meets 17 out of 17 must-have requirements but lacks JavaScript."})):
            self.assertIsNone(ollama_client.polish_summary(expl, "Full Stack Engineer", 43.1, "FILTERED_OUT"))

    def test_contradicting_decision_is_rejected(self):
        expl = {"summary": self.DRAFT, "local_summary": self.DRAFT, "facts": {}}
        with mock.patch.object(llm_provider, "model_file_present", return_value=True), \
             mock.patch.object(llm_provider, "llama_cpp_installed", return_value=True), \
             mock.patch.object(settings, "llm_provider", "llamacpp"), \
             mock.patch.object(llm_provider._RUNTIME, "chat",
                               return_value=json.dumps({"summary": "IT Engineer at Loomis is a strong candidate with 18.0 years of experience and was shortlisted."})):
            self.assertIsNone(ollama_client.polish_summary(expl, "Full Stack Engineer", 43.1, "FILTERED_OUT"))


class TestChatFallback(_Base):
    def test_generate_text_unavailable_raises(self):
        with mock.patch.object(settings, "llm_provider", "none"):
            with self.assertRaises(llm_provider.LLMUnavailable):
                llm_provider.generate_text("s", "u")


if __name__ == "__main__":
    unittest.main()
