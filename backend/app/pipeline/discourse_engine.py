"""
Discourse coherence engine.

Measures how thematically consistent consecutive sentences are.
Uses TF-IDF cosine similarity instead of a neural sentence encoder —
this is entirely sufficient for a coherence *proxy* score and runs in
microseconds rather than seconds.
"""

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity


class DiscourseError(Exception):
    pass


def discourse_stage(data: dict) -> dict:
    units = data.get("units")
    if not units:
        raise DiscourseError("No units available for discourse analysis")

    sentences = [
        u["text"] for u in units
        if u["unit_type"] == "sentence" and not u.get("is_fragment")
    ]

    if len(sentences) < 3:
        data.update({
            "discourse_score": 0.0,
            "sentence_count_for_discourse": len(sentences),
        })
        return data

    # TF-IDF vectorise all sentences at once — O(N) and sub-millisecond
    vectorizer = TfidfVectorizer(
        stop_words="english",
        min_df=1,
        max_features=500,
    )
    try:
        tfidf_matrix = vectorizer.fit_transform(sentences)
    except ValueError:
        # Empty vocabulary (e.g. all stopwords)
        data.update({
            "discourse_score": 0.5,
            "sentence_count_for_discourse": len(sentences),
        })
        return data

    # Consecutive-pair similarities using sparse dot product
    sim_values = []
    for i in range(len(sentences) - 1):
        sim = cosine_similarity(tfidf_matrix[i], tfidf_matrix[i + 1])[0][0]
        sim_values.append(sim)

    discourse_score = round(float(np.mean(sim_values)), 2)

    data.update({
        "discourse_score": discourse_score,
        "sentence_count_for_discourse": len(sentences),
    })
    return data
