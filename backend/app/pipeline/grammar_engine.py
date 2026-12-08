from app.core.nlp_manager import NLPManager

nlp = NLPManager.get_spacy()


class GrammarValidationError(Exception):
    pass


def is_valid_sentence(span) -> bool:
    has_subject = False
    has_verb    = False
    has_root    = False
    for token in span:
        dep = token.dep_
        if dep in ("nsubj", "nsubjpass"):
            has_subject = True
        if token.pos_ == "VERB":
            has_verb = True
        if dep == "ROOT":
            has_root = True
    return has_subject and has_verb and has_root


def grammar_stage(data: dict) -> dict:
    # Re-use pre-computed sentence analysis if available (from merged pass)
    if "sent_analysis" in data:
        analysis    = data["sent_analysis"]
        total       = len(analysis)
        valid_count = sum(1 for a in analysis if a["grammar_valid"])
        if total == 0:
            raise GrammarValidationError("No sentences detected")
        data["grammar_score"]   = round(valid_count / total, 2)
        data["grammar_results"] = [
            {"text": a["text"], "is_grammatically_valid": a["grammar_valid"]}
            for a in analysis
        ]
        return data

    # Fallback: original single-pass logic
    doc = data.get("doc")
    if not doc:
        raise GrammarValidationError("Parsed doc not available")

    valid_count = 0
    total       = 0
    results     = []
    for sent in doc.sents:
        text = sent.text.strip()
        if not text:
            continue
        total += 1
        ok = is_valid_sentence(sent)
        if ok:
            valid_count += 1
        results.append({"text": text, "is_grammatically_valid": ok})

    if total == 0:
        raise GrammarValidationError("No sentences detected")

    data["grammar_score"]   = round(valid_count / total, 2)
    data["grammar_results"] = results
    return data
