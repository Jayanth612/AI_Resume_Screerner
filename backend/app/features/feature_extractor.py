"""Phase 3 normalized feature extractor operating solely on ParsedResume + JobRequirements."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from app.config import settings
from app.core.logging_config import get_logger
from app.features.jd_analyzer import JobRequirements
from app.features.relation_builder import build_resume_relations, infer_title_seniority, SENIORITY_ORDER
from app.features.writing_quality import evaluate_ats_completeness, evaluate_writing_quality
from app.parsing.entity_extractor import DEGREE_RANK
from app.parsing.schemas import ParsedResume, SkillOccurrence

logger = get_logger(__name__)

_ST_MODEL_CACHE = None


def _get_st_model_safe():
    """Lazily load local SentenceTransformer if installed; return None if unavailable."""
    global _ST_MODEL_CACHE
    if _ST_MODEL_CACHE is not None:
        return _ST_MODEL_CACHE if _ST_MODEL_CACHE is not False else None
    try:
        from app.core.nlp_manager import NLPManager
        _ST_MODEL_CACHE = NLPManager.get_sentence_transformer()
        return _ST_MODEL_CACHE
    except Exception as exc:
        logger.warning("SentenceTransformer unavailable (%s); using TF-IDF section similarity fallback.", exc)
        _ST_MODEL_CACHE = False
        return None


def compute_skill_features(parsed: ParsedResume, jd: JobRequirements) -> Dict[str, Any]:
    """
    Compute:
      - required_skill_coverage in [0, 1]
      - preferred_skill_coverage in [0, 1]
      - evidence_skill_score in [0, 1] (section-weighted + recency-weighted + depth)
    """
    norm_set = set(parsed.skills_normalized)
    occ_by_skill: Dict[str, List[SkillOccurrence]] = {}
    for occ in parsed.skill_occurrences:
        occ_by_skill.setdefault(occ.canonical_name, []).append(occ)

    must = jd.must_have_skills
    pref = jd.preferred_skills

    matched_must = [s for s in must if s in norm_set]
    missing_must = [s for s in must if s not in norm_set]
    matched_pref = [s for s in pref if s in norm_set]
    missing_pref = [s for s in pref if s not in norm_set]

    req_cov = (len(matched_must) / len(must)) if must else (0.85 if norm_set else 0.3)
    pref_cov = (len(matched_pref) / len(pref)) if pref else (0.75 if norm_set else 0.3)

    target_skills = must if must else (pref if pref else parsed.skills_normalized[:10])
    section_weights = settings.skill_section_weights
    halflife = max(0.5, settings.recency_decay_halflife_years)

    skill_evidence_detail: Dict[str, Dict[str, Any]] = {}
    evidence_scores: List[float] = []

    for skill in target_skills:
        occs = occ_by_skill.get(skill, [])
        if not occs:
            if skill in must or skill in pref:
                evidence_scores.append(0.0)
            continue

        best_section_w = max(section_weights.get(o.section, 0.35) for o in occs)
        in_exp_or_proj = any(o.section in ("experience", "projects") for o in occs)
        in_action = any(o.in_action_bullet for o in occs)
        recent = any(o.is_recent for o in occs)
        max_years = max((o.years_associated for o in occs), default=0.0)

        # Recency factor
        if in_exp_or_proj:
            age_proxy = 0.0 if recent else 3.5
            recency_mult = math.exp(-math.log(2) * age_proxy / halflife)
        else:
            recency_mult = 0.72

        depth_bonus = min(0.15, 0.04 * max(0, len(occs) - 1))
        action_bonus = 0.10 if in_action else 0.0
        tenure_bonus = min(0.10, max_years * 0.025)

        raw = best_section_w * recency_mult + depth_bonus + action_bonus + tenure_bonus
        val = min(1.0, round(raw, 4))

        # Must-have skills carry 1.5x weight in evidence average
        weight = 1.5 if skill in must else 1.0
        evidence_scores.extend([val] * (3 if weight > 1 else 2))

        sections_seen = sorted({o.section for o in occs})
        best_occ = max(occs, key=lambda o: section_weights.get(o.section, 0.35))
        skill_evidence_detail[skill] = {
            "evidence_score": val,
            "sections": sections_seen,
            "demonstrated_in_work_or_project": in_exp_or_proj,
            "in_action_bullet": in_action,
            "is_recent": recent,
            "best_snippet": best_occ.context_snippet,
            "entry_label": best_occ.entry_label,
        }

    evidence_score = (sum(evidence_scores) / len(evidence_scores)) if evidence_scores else 0.0

    return {
        "required_skill_coverage": round(req_cov, 4),
        "preferred_skill_coverage": round(pref_cov, 4),
        "evidence_skill_score": round(min(1.0, evidence_score), 4),
        "matched_must_have": matched_must,
        "missing_must_have": missing_must,
        "matched_preferred": matched_pref,
        "missing_preferred": missing_pref,
        "skill_evidence_detail": skill_evidence_detail,
    }


def compute_experience_feature(parsed: ParsedResume, jd: JobRequirements) -> Dict[str, Any]:
    """
    Compute continuous relevant experience score in [0, 1] combining:
      - relevant years (weighted by JD skill overlap in each role)
      - total merged years vs JD min/max
      - recency of relevant roles
      - title/seniority alignment
    """
    total_years = parsed.total_experience_years
    jd_skills = set(jd.must_have_skills + jd.preferred_skills)

    # Compute relevant years from experience entries that use JD skills or match title tokens
    title_tokens = {w.lower() for w in jd.title.split() if len(w) > 2}
    relevant_months = 0
    recent_relevant_months = 0

    for idx, exp in enumerate(parsed.experience):
        exp_skills = set(exp.skills_used)
        title_hit = bool(title_tokens & {w.lower() for w in exp.title.split()})
        overlap = len(exp_skills & jd_skills)
        relevance_ratio = 1.0 if (overlap >= 2 or title_hit) else (0.65 if overlap == 1 else 0.35)
        relevant_months += int(round(exp.duration_months * relevance_ratio))
        if exp.is_current or idx == 0:
            recent_relevant_months += int(round(exp.duration_months * relevance_ratio))

    relevant_years = round(min(total_years, relevant_months / 12.0), 2) if parsed.experience else 0.0
    if jd.min_years_experience and jd.min_years_experience > 0:
        target = jd.min_years_experience
        # Smooth continuous curve: 0 -> 0.0, target -> 0.88, max -> 1.0
        if relevant_years >= target:
            over = min(1.0, (relevant_years - target) / max(3.0, target))
            years_score = 0.88 + 0.12 * over
        else:
            years_score = 0.88 * (relevant_years / target) ** 0.85
    else:
        # No explicit years requirement: smooth saturating curve up to 5 years
        years_score = min(1.0, 0.35 + 0.65 * (1.0 - math.exp(-relevant_years / 3.0))) if total_years > 0 else 0.25

    # Recency & seniority match
    has_current = any(e.is_current for e in parsed.experience)
    recency_score = 1.0 if has_current else (0.75 if parsed.experience else 0.30)

    seniority_score = 0.75
    if jd.target_seniority and parsed.experience:
        latest_title = parsed.experience[0].title
        cand_sen = infer_title_seniority(latest_title)
        diff = abs(SENIORITY_ORDER[cand_sen] - SENIORITY_ORDER[jd.target_seniority])
        seniority_score = max(0.35, 1.0 - 0.22 * diff)

    score = 0.60 * years_score + 0.20 * recency_score + 0.20 * seniority_score
    return {
        "score": round(max(0.0, min(1.0, score)), 4),
        "total_years": total_years,
        "relevant_years": relevant_years,
        "recent_relevant_years": round(recent_relevant_months / 12.0, 2),
        "seniority_score": round(seniority_score, 4),
    }


def compute_education_feature(parsed: ParsedResume, jd: JobRequirements) -> Dict[str, Any]:
    """Compare candidate's highest degree and field of study against JD requirements."""
    cand_rank = DEGREE_RANK.get(parsed.highest_degree_level, 0)
    req_level = jd.required_degree_level
    req_rank = DEGREE_RANK.get(req_level, 0) if req_level else 0

    if not req_level:
        base = 0.60 + min(0.40, cand_rank * 0.10)
    else:
        if cand_rank >= req_rank:
            base = 0.90 + min(0.10, (cand_rank - req_rank) * 0.05)
        elif cand_rank == 0:
            base = 0.20
        else:
            base = max(0.30, 0.75 * (cand_rank / max(req_rank, 1)))

    field_bonus = 0.0
    if jd.required_fields_of_study and parsed.education:
        edu_blob = " ".join(f"{e.degree} {e.field} {e.raw_block}".lower() for e in parsed.education)
        if any(f in edu_blob for f in jd.required_fields_of_study):
            field_bonus = 0.10

    return {
        "score": round(min(1.0, base + field_bonus), 4),
        "highest_degree_level": parsed.highest_degree_level,
        "required_degree_level": req_level,
    }


def compute_semantic_similarity(
    parsed: ParsedResume,
    jd: JobRequirements,
    jd_embedding: Optional[np.ndarray] = None,
    use_transformer: bool = True,
    precomputed_section_embeddings: Optional[Dict[str, np.ndarray]] = None,
) -> Dict[str, Any]:
    """
    Section-wise semantic similarity between JD and parsed resume sections.
    Uses precomputed batched embeddings or local SentenceTransformer, blended with TF-IDF.
    """
    max_chars = settings.semantic_max_chars
    section_texts: Dict[str, str] = {}
    for sec in ("experience", "projects", "summary", "skills"):
        txt = parsed.sections.get(sec, "").strip()
        if txt:
            section_texts[sec] = txt[:max_chars]

    if not section_texts or not jd.jd_text.strip():
        return {"score": 0.0, "method": "none", "section_scores": {}}

    sec_names = list(section_texts.keys())
    sec_vals = [section_texts[k] for k in sec_names]

    # TF-IDF section-wise baseline (always deterministic & fast)
    tfidf_scores: Dict[str, float] = {}
    try:
        vec = TfidfVectorizer(stop_words="english", max_features=1500)
        mat = vec.fit_transform([jd.jd_text[:max_chars * 2]] + sec_vals)
        jd_vec_tfidf = mat[0]
        for idx, name in enumerate(sec_names):
            sim = float(cosine_similarity(jd_vec_tfidf, mat[idx + 1])[0][0])
            tfidf_scores[name] = max(0.0, min(1.0, sim))
    except Exception:
        tfidf_scores = {name: 0.0 for name in sec_names}

    st_scores: Dict[str, float] = {}
    method = "tfidf"
    if precomputed_section_embeddings is not None and jd_embedding is not None:
        jd_emb = np.asarray(jd_embedding)
        jd_norm = jd_emb / (np.linalg.norm(jd_emb) + 1e-10)
        for name in sec_names:
            vec = precomputed_section_embeddings.get(name)
            if vec is not None:
                v_arr = np.asarray(vec)
                v_norm = np.linalg.norm(v_arr) or 1.0
                st_scores[name] = max(0.0, min(1.0, float((v_arr / v_norm) @ jd_norm)))
        if st_scores:
            method = "sentence_transformer+tfidf"
    elif use_transformer:
        st_model = _get_st_model_safe()
        if st_model is not None:
            try:
                if jd_embedding is None:
                    jd_emb = st_model.encode([jd.jd_text[:max_chars]], show_progress_bar=False)[0]
                else:
                    jd_emb = np.asarray(jd_embedding)
                sec_embs = st_model.encode(sec_vals, batch_size=settings.embedding_batch_size, show_progress_bar=False)
                jd_norm = jd_emb / (np.linalg.norm(jd_emb) + 1e-10)
                sec_norms = np.linalg.norm(sec_embs, axis=1, keepdims=True)
                sec_norms = np.where(sec_norms == 0, 1.0, sec_norms)
                sims = (sec_embs / sec_norms) @ jd_norm
                for idx, name in enumerate(sec_names):
                    st_scores[name] = max(0.0, min(1.0, float(sims[idx])))
                method = "sentence_transformer+tfidf"
            except Exception as exc:
                logger.warning("Transformer section similarity failed (%s); keeping TF-IDF.", exc)

    sec_weights_map = {"experience": 0.45, "projects": 0.25, "summary": 0.15, "skills": 0.15}
    total_w = sum(sec_weights_map[n] for n in sec_names) or 1.0
    combined_by_sec: Dict[str, float] = {}
    weighted_sum = 0.0

    for name in sec_names:
        if name in st_scores:
            s_val = 0.70 * st_scores[name] + 0.30 * tfidf_scores.get(name, 0.0)
        else:
            s_val = tfidf_scores.get(name, 0.0)
        combined_by_sec[name] = round(s_val, 4)
        weighted_sum += (sec_weights_map[name] / total_w) * s_val

    return {
        "score": round(max(0.0, min(1.0, weighted_sum)), 4),
        "method": method,
        "section_scores": combined_by_sec,
    }


def compute_achievements_feature(parsed: ParsedResume) -> Dict[str, Any]:
    """Score quantified impact (numbers, %, $, scale) normalized to [0, 1]."""
    ach = parsed.quantified_achievements
    if not ach:
        return {"score": 0.10, "count": 0, "metric_types": []}

    metric_types = sorted({a.metric_type for a in ach})
    count_factor = 1.0 - math.exp(-len(ach) / 3.5)
    diversity_factor = len(metric_types) / 4.0
    score = 0.15 + 0.65 * count_factor + 0.20 * diversity_factor
    return {
        "score": round(min(1.0, score), 4),
        "count": len(ach),
        "metric_types": metric_types,
    }


def extract_feature_vector(
    parsed: ParsedResume,
    jd: JobRequirements,
    jd_embedding: Optional[np.ndarray] = None,
    use_transformer: bool = True,
    precomputed_section_embeddings: Optional[Dict[str, np.ndarray]] = None,
) -> Dict[str, Any]:
    """
    Compute all normalized [0, 1] sub-features + relations from ParsedResume + JobRequirements.
    Never reads raw unparsed text blobs.
    """
    skills_feat = compute_skill_features(parsed, jd)
    exp_feat = compute_experience_feature(parsed, jd)
    edu_feat = compute_education_feature(parsed, jd)
    sem_feat = compute_semantic_similarity(
        parsed,
        jd,
        jd_embedding=jd_embedding,
        use_transformer=use_transformer,
        precomputed_section_embeddings=precomputed_section_embeddings,
    )
    ach_feat = compute_achievements_feature(parsed)
    writing_feat = evaluate_writing_quality(parsed)
    ats_feat = evaluate_ats_completeness(parsed)
    relations = build_resume_relations(parsed)

    sub_features = {
        "required_skill_coverage": skills_feat["required_skill_coverage"],
        "preferred_skill_coverage": skills_feat["preferred_skill_coverage"],
        "evidence_skill_score": skills_feat["evidence_skill_score"],
        "relevant_experience": exp_feat["score"],
        "semantic_similarity": sem_feat["score"],
        "education_match": edu_feat["score"],
        "achievements_impact": ach_feat["score"],
        "writing_quality": writing_feat["score"],
        "ats_completeness": ats_feat["score"],
    }

    return {
        "sub_features": sub_features,
        "skills": skills_feat,
        "experience": exp_feat,
        "education": edu_feat,
        "semantic": sem_feat,
        "achievements": ach_feat,
        "writing": writing_feat,
        "ats": ats_feat,
        "relations": relations,
    }
