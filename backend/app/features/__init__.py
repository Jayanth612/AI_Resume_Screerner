"""Phase 3 feature extraction and JD intelligence package."""

from app.features.feature_extractor import extract_feature_vector
from app.features.jd_analyzer import JobRequirements, analyze_job_description, compute_jd_hash
from app.features.relation_builder import build_resume_relations

__all__ = [
    "extract_feature_vector",
    "JobRequirements",
    "analyze_job_description",
    "compute_jd_hash",
    "build_resume_relations",
]
