"""Phase 4 reasoning and stage-by-stage trace package."""

from app.reasoning.fallback_explainer import (
    StructuredExplanation,
    build_evidence_payload,
    generate_deterministic_explanation,
)
from app.reasoning.ollama_client import explain_with_ollama_or_fallback
from app.reasoning.trace_builder import PipelineTrace, TraceStage, build_pipeline_trace

__all__ = [
    "StructuredExplanation",
    "build_evidence_payload",
    "generate_deterministic_explanation",
    "explain_with_ollama_or_fallback",
    "PipelineTrace",
    "TraceStage",
    "build_pipeline_trace",
]
