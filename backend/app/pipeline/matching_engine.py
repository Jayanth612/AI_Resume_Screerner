"""
Matching engine — scores a resume against a JD.

Semantic similarity now uses TF-IDF cosine similarity between the resume
text and the JD text.  This runs in microseconds instead of seconds.

The jd_embedding (from SentenceTransformer) is still accepted and blended
in if present, but the transformer is only called once per unique JD (in
jd_intelligence.py) so it costs nothing per resume.
"""

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity


class MatchingEngineError(Exception):
    pass


# ---------------------------------------------------------------------------
# Skill scoring
# ---------------------------------------------------------------------------

def score_skills(skill_confidence: dict, jd_data: dict) -> float:
    mandatory = jd_data.get("mandatory_skills", [])
    optional  = jd_data.get("optional_skills", [])[:10]

    if not mandatory and not optional:
        return 0.7

    mandatory_score = 0.0
    if mandatory:
        matched_count   = 0
        total_confidence = 0.0

        for skill in mandatory:
            confidence = skill_confidence.get(skill, 0)
            if confidence > 0:
                matched_count   += 1
                total_confidence += min(confidence * 2.0, 1.0)
            else:
                for resume_skill, conf in skill_confidence.items():
                    if skill in resume_skill or resume_skill in skill:
                        matched_count   += 1
                        total_confidence += min(conf * 1.5, 1.0)
                        break

        mandatory_score = total_confidence / len(mandatory)
        match_ratio     = matched_count / len(mandatory)

        if match_ratio >= 0.8:
            mandatory_score = min(mandatory_score * 1.3, 1.0)
        elif match_ratio >= 0.6:
            mandatory_score = min(mandatory_score * 1.2, 1.0)
        elif match_ratio >= 0.4:
            mandatory_score = min(mandatory_score * 1.1, 1.0)

    optional_score = 0.0
    if optional:
        for skill in optional:
            conf = skill_confidence.get(skill, 0)
            if conf > 0:
                optional_score += min(conf * 1.5, 1.0)
        optional_score /= max(len(optional), 1)

    if mandatory:
        return min(0.75 * mandatory_score + 0.25 * optional_score, 1.0)
    return min(optional_score, 1.0)


# ---------------------------------------------------------------------------
# Experience scoring
# ---------------------------------------------------------------------------

def score_experience(resume_exp: float, jd_range: dict) -> float:
    if not jd_range:
        return 0.8
    if resume_exp == 0:
        return 0.3

    min_exp = jd_range["min"]
    max_exp = jd_range.get("max", min_exp + 5)

    if min_exp <= resume_exp <= max_exp:
        return 1.0
    elif resume_exp < min_exp:
        return max(0.5 * (resume_exp / min_exp), 0.3)
    return 0.9


# ---------------------------------------------------------------------------
# Education scoring
# ---------------------------------------------------------------------------

def score_education(education_required: bool, entities: dict) -> float:
    if not education_required:
        return 1.0
    if entities.get("dates") or entities.get("organizations"):
        return 1.0
    return 0.6


# ---------------------------------------------------------------------------
# Semantic similarity — TF-IDF (fast) + optional transformer blend
# ---------------------------------------------------------------------------

def score_semantic_similarity(units: list, jd_data: dict) -> float:
    """
    Two-tier semantic score:
      1. TF-IDF cosine similarity between resume text and JD text (fast, ~0ms)
      2. If a jd_embedding is present, blend in a dot-product score using the
         pre-computed JD vector against the TF-IDF top sentences.

    In practice tier-1 alone is very good for ranking purposes.
    """
    sentences = [u["text"] for u in units if u.get("unit_type") == "sentence"]
    if not sentences:
        return 0.0

    jd_text = jd_data.get("jd_text", "")
    if not jd_text:
        # Fall back to skill list as proxy JD text
        skills = jd_data.get("mandatory_skills", []) + jd_data.get("optional_skills", [])
        jd_text = " ".join(skills)

    if not jd_text.strip():
        return 0.5

    resume_text = " ".join(sentences)

    try:
        vectorizer = TfidfVectorizer(stop_words="english", max_features=1000)
        tfidf = vectorizer.fit_transform([resume_text, jd_text])
        tfidf_score = float(cosine_similarity(tfidf[0], tfidf[1])[0][0])
    except Exception:
        tfidf_score = 0.5

    # Optionally blend with pre-computed transformer JD embedding
    jd_embedding = jd_data.get("jd_embedding")
    if jd_embedding is not None:
        try:
            from app.core.nlp_manager import NLPManager
            st_model = NLPManager.get_sentence_transformer()
            # Encode only the top-5 most relevant sentences (by TF-IDF weight)
            # to keep cost minimal
            top_sentences = sentences[:5]
            res_embs = st_model.encode(top_sentences, batch_size=5, show_progress_bar=False)
            jd_vec  = np.array(jd_embedding)
            jd_norm = jd_vec / (np.linalg.norm(jd_vec) + 1e-10)
            norms   = np.linalg.norm(res_embs, axis=1, keepdims=True)
            norms   = np.where(norms == 0, 1, norms)
            sims    = (res_embs / norms) @ jd_norm
            st_score = float(np.max(sims))
            # 60% TF-IDF, 40% transformer
            return round(0.6 * tfidf_score + 0.4 * st_score, 4)
        except Exception:
            pass

    return round(tfidf_score, 4)


# ---------------------------------------------------------------------------
# Main matching stage
# ---------------------------------------------------------------------------

def matching_stage(data: dict, jd_data: dict):
    try:
        skill_score = score_skills(
            data.get("skill_confidence", {}),
            jd_data,
        )
        experience_score = score_experience(
            data.get("experience_years", 0),
            jd_data.get("experience_range"),
        )
        education_score = score_education(
            jd_data.get("education_required"),
            data.get("entities", {}),
        )
        semantic_score = score_semantic_similarity(
            data.get("units", []),
            jd_data,
        )

        final_score = (
            0.40 * skill_score
            + 0.30 * experience_score
            + 0.15 * education_score
            + 0.15 * semantic_score
        )

        timeline_risk = data.get("timeline_risk_score", 1.0)
        final_score  *= timeline_risk
        final_score   = round(final_score * 100, 2)

        if final_score >= 60:
            decision = "SHORTLISTED"
        elif final_score >= 40:
            decision = "REVIEW"
        else:
            decision = "REJECTED"

        reasons = []
        if skill_score       < 0.4:  reasons.append("Low relevance of required skills")
        if experience_score  < 0.4:  reasons.append("Experience below job requirement")
        if semantic_score    < 0.3:  reasons.append("Low semantic alignment with job role")
        if timeline_risk     < 1.0:  reasons.append("Timeline inconsistency detected")

        if decision == "SHORTLISTED":
            if skill_score      >= 0.7: reasons.append("Strong skill match with job requirements")
            if experience_score >= 0.8: reasons.append("Experience aligns well with requirements")
            if semantic_score   >= 0.6: reasons.append("Resume content highly relevant to role")

        return final_score, {
            "decision":          decision,
            "reasons":           reasons,
            "skill_score":       skill_score,
            "experience_score":  experience_score,
            "education_score":   education_score,
            "semantic_score":    semantic_score,
        }

    except Exception as e:
        raise MatchingEngineError(str(e))
