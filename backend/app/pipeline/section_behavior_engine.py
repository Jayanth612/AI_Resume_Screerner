import re
from app.core.nlp_manager import NLPManager

class SectionBehaviorError(Exception):
    pass

EDU_KEYWORDS = {
    "bachelor", "master", "b.tech", "m.tech", "degree",
    "university", "college", "education"
}


def section_behavior_stage(data: dict) -> dict:
    units = data.get("units")
    if not units:
        raise SectionBehaviorError("No units available for section behavior analysis")

    # Re-use pre-computed sentence analysis if available (from merged pass)
    if "sent_analysis" in data:
        analysis    = data["sent_analysis"]
        sent_lookup = {a["text"]: a for a in analysis}

        mismatches = total = 0
        results = []
        for unit in units:
            if unit["unit_type"] != "sentence":
                continue
            text = unit["text"]
            a    = sent_lookup.get(text)
            if a:
                verb_density = a["verb_density"]
                inferred     = a["section"]
            else:
                text_lower   = text.lower()
                has_year     = bool(re.search(r"\b(19|20)\d{2}\b", text_lower))
                has_edu      = any(k in text_lower for k in EDU_KEYWORDS)
                verb_density = 0.0
                inferred     = "education" if (has_edu or has_year) else "skills"

            results.append({"text": text, "behavior": {"verb_density": verb_density, "inferred_section": inferred}})
            if inferred == "skills" and verb_density < 0.05:
                mismatches += 1
            total += 1

        data["section_behavior_score"]   = round(1 - (mismatches / max(total, 1)), 2)
        data["section_behavior_results"] = results
        return data

    # Fallback using doc
    doc = data.get("doc")
    if not doc:
        raise SectionBehaviorError("Parsed doc not available")

    sent_map   = {sent.text.strip(): sent for sent in doc.sents}
    mismatches = total = 0
    results    = []

    for unit in units:
        if unit["unit_type"] != "sentence":
            continue
        text = unit["text"]
        span = sent_map.get(text)

        if span is not None:
            n          = len(span)
            verb_count = sum(1 for t in span if t.pos_ == "VERB")
            verb_density = verb_count / max(n, 1)
            text_lower = text.lower()
            has_year   = bool(re.search(r"\b(19|20)\d{2}\b", text_lower))
            has_edu    = any(k in text_lower for k in EDU_KEYWORDS)
            inferred   = "education" if (has_edu or has_year) else ("experience" if verb_density > 0.15 else "skills")
        else:
            verb_density = 0.0
            inferred     = "skills"

        results.append({"text": text, "behavior": {"verb_density": round(verb_density, 2), "inferred_section": inferred}})
        if inferred == "skills" and verb_density < 0.05:
            mismatches += 1
        total += 1

    data["section_behavior_score"]   = round(1 - (mismatches / max(total, 1)), 2)
    data["section_behavior_results"] = results
    return data
