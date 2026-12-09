"""Test session setup: never load a real model or call a real LLM server from the unit tests."""
import os

os.environ.setdefault("LLM_PROVIDER", "none")
