from app.core.nlp_manager import NLPManager

nlp = NLPManager.get_spacy()


class SemanticRoleError(Exception):
    pass


ACTION_VERBS_BLACKLIST = {"have", "know", "familiar", "experience"}


def analyze_semantic_roles(span) -> dict:
    actor = action = obj = context = False
    for token in span:
        dep = token.dep_
        if dep in ("nsubj", "nsubjpass"):
            actor = True
        if token.pos_ == "VERB" and token.lemma_.lower() not in ACTION_VERBS_BLACKLIST:
            action = True
        if dep in ("dobj", "pobj", "attr", "obj"):
            obj = True
        if dep in ("prep", "advcl", "xcomp", "acl"):
            context = True
    return {"has_actor": actor, "has_action": action, "has_object": obj, "has_context": context}


def semantic_role_stage(data: dict) -> dict:
    # Re-use pre-computed sentence analysis if available (from merged pass)
    if "sent_analysis" in data:
        analysis = data["sent_analysis"]
        total    = len(analysis)
        valid    = sum(1 for a in analysis if a["sem_valid"])
        if total == 0:
            raise SemanticRoleError("No valid sentences available")
        score = round(valid / total, 2)
        data["semantic_role_score"]   = score
        data["semantic_role_results"] = [
            {"text": a["text"], "semantic_roles": a["roles"], "is_semantically_valid": a["sem_valid"]}
            for a in analysis
        ]
        print("Semantic role score:", score)
        return data

    # Fallback: original single-pass logic
    full_doc = data.get("doc")
    if not full_doc:
        raise SemanticRoleError("No parsed document available")

    valid_count = total = 0
    results = []
    for sent in full_doc.sents:
        text = sent.text.strip()
        if len(text.split()) < 3:
            continue
        total += 1
        roles = analyze_semantic_roles(sent)
        ok = roles["has_action"] and (roles["has_object"] or roles["has_context"] or roles["has_actor"])
        if ok:
            valid_count += 1
        results.append({"text": text, "semantic_roles": roles, "is_semantically_valid": ok})

    if total == 0:
        raise SemanticRoleError("No valid sentences available")

    score = round(valid_count / total, 2)
    data["semantic_role_score"]   = score
    data["semantic_role_results"] = results
    print("Semantic role score:", score)
    return data
