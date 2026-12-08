"""
Segmentation stage — also performs the single merged pass over doc.sents
so that grammar, semantic_role, and section_behavior can read pre-computed
results without iterating the doc again.

One pass over doc.sents computes everything all four stages need:
  - sentence text, fragment flag           → segmentation
  - grammar_valid (nsubj + VERB + ROOT)    → grammar_engine
  - sem_valid (action + object/context)    → semantic_role_engine
  - verb_density, section inference        → section_behavior_engine
"""

import re

EDU_KEYWORDS = {
    "bachelor", "master", "b.tech", "m.tech", "degree",
    "university", "college", "education"
}
ACTION_VERBS_BLACKLIST = {"have", "know", "familiar", "experience"}


class SegmentationError(Exception):
    pass


def segmentation_stage(data: dict) -> dict:
    doc = data.get("doc")
    if not doc:
        raise SegmentationError("Parsed doc not available")

    units        = []
    sent_analysis = []   # shared pre-computed data for downstream stages
    fragment_count = 0

    for sent in doc.sents:
        text = sent.text.strip()
        if not text:
            continue

        tokens = [t for t in sent if not t.is_space]
        n      = len(tokens)

        # ── Fragment detection ────────────────────────────────────────────
        has_verb_any = any(t.pos_ == "VERB" for t in sent)
        is_fragment  = n < 4 or not has_verb_any

        units.append({"unit_type": "sentence", "text": text, "is_fragment": is_fragment})
        if is_fragment:
            fragment_count += 1

        # ── Skip very short fragments for scoring ─────────────────────────
        if len(text.split()) < 3:
            continue

        # ── Grammar validity ──────────────────────────────────────────────
        has_subject = has_verb_grammar = has_root = False
        # ── Semantic roles ────────────────────────────────────────────────
        has_action = has_object = has_context = has_actor = False
        # ── Section / verb density ────────────────────────────────────────
        verb_count = 0

        for token in sent:
            dep = token.dep_
            pos = token.pos_
            lemma_lower = token.lemma_.lower()

            # Grammar
            if dep in ("nsubj", "nsubjpass"):
                has_subject = True
                has_actor   = True
            if pos == "VERB":
                has_verb_grammar = True
                verb_count += 1
                if lemma_lower not in ACTION_VERBS_BLACKLIST:
                    has_action = True
            if dep == "ROOT":
                has_root = True
            if dep in ("dobj", "pobj", "attr", "obj"):
                has_object = True
            if dep in ("prep", "advcl", "xcomp", "acl"):
                has_context = True

        grammar_valid = has_subject and has_verb_grammar and has_root
        sem_valid     = has_action and (has_object or has_context or has_actor)
        verb_density  = round(verb_count / max(n, 1), 2)

        text_lower = text.lower()
        has_year   = bool(re.search(r"\b(19|20)\d{2}\b", text_lower))
        has_edu    = any(k in text_lower for k in EDU_KEYWORDS)
        if has_edu or has_year:
            section = "education"
        elif verb_density > 0.15:
            section = "experience"
        else:
            section = "skills"

        roles = {
            "has_actor":   has_actor,
            "has_action":  has_action,
            "has_object":  has_object,
            "has_context": has_context,
        }

        sent_analysis.append({
            "text":          text,
            "is_fragment":   is_fragment,
            "grammar_valid": grammar_valid,
            "sem_valid":     sem_valid,
            "roles":         roles,
            "verb_density":  verb_density,
            "section":       section,
        })

    if not units:
        raise SegmentationError("No sentences detected")

    total         = len(units)
    fragment_ratio = round(fragment_count / total, 2)

    data.update({
        "units":         units,
        "fragment_ratio": fragment_ratio,
        "sent_analysis": sent_analysis,   # shared for grammar/semantic/section stages
    })
    return data
