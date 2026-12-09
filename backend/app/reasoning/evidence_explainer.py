"""Local, deterministic, evidence-grounded explainer (no LLM, milliseconds per resume).

Pipeline per (JD, resume):
  1. JD -> discrete requirements (skills, years, degree, certifications, seniority, and the
     remaining requirement / responsibility sentences), each with a priority: must | core | nice.
  2. Resume -> evidence units (experience bullets with their role label, project bullets,
     summary sentences, skills lines, certifications, education).
  3. Each requirement -> best evidence: skill alias matching (taxonomy), structured checks for
     years / degree / seniority, and embedding cosine + keyword overlap for free-text sentences.
     Status = met | partial | missing with a 0..1 score and quoted evidence.
  4. Facts, risk flags, strengths, gaps and a fact-driven narrative summary.

Scores and decisions are NOT computed here; they come from app.scoring.engine unchanged.
"""

from __future__ import annotations

import hashlib
import re
import threading
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from app.config import settings
from app.features.jd_analyzer import (
    DEGREE_REQ_PATTERNS,
    EXP_MIN_RE,
    EXP_RANGE_RE,
    MUST_HAVE_HEADERS,
    PREFERRED_HEADERS,
    JobRequirements,
)
from app.features.relation_builder import SENIORITY_ORDER, infer_title_seniority
from app.parsing.entity_extractor import ACTION_VERBS, DEGREE_RANK
from app.parsing.schemas import ParsedResume
from app.parsing.skill_taxonomy import _COMPILED_PATTERNS, find_skills_in_text, normalize_skill_name
from app.reasoning.fallback_explainer import EvidenceClaim, GapItem, StructuredExplanation

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
_STOP = set(
    """a an the and or of to in on for with by from as at is are be been being this that these those
    will would should can could must may you your we our they their it its into using use used via
    have has had do does did not no all any each other such than then there here also per across
    experience years year strong good excellent ability skills knowledge understanding working work
    team role candidate etc including include includes plus preferred required requirement requirements""".split()
)
_WORD_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9+#.\-/]*")
_NUM_RE = re.compile(r"\d+(?:\.\d+)?")
_SECTION_RANK = {"experience": 0, "projects": 1, "certifications": 2, "achievements": 3, "summary": 4, "education": 5, "skills": 6, "other": 7}
_DEGREE_LABEL = {"phd": "PhD", "masters": "Master's", "bachelors": "Bachelor's", "associate": "Associate", "diploma": "Diploma"}
_RESP_HEADERS = ("responsibilities", "what you will do", "what you'll do", "role overview", "about the role", "duties")
_CERT_RE = re.compile(r"\bcertif", re.IGNORECASE)

# canonical skill -> list of compiled alias patterns (longest alias first, as in the taxonomy)
_SKILL_PATTERNS: Dict[str, List[re.Pattern]] = {}
for _pat, _alias, _canon in _COMPILED_PATTERNS:
    _SKILL_PATTERNS.setdefault(_canon, []).append(_pat)

_JD_CACHE: Dict[str, Dict[str, Any]] = {}
_JD_CACHE_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _tokens(text: str) -> set:
    return {w.lower().strip(".-/") for w in _WORD_RE.findall(text or "") if len(w) > 2 and w.lower() not in _STOP}


def _keyword_overlap(req_tokens: set, text: str) -> float:
    if not req_tokens:
        return 0.0
    return len(req_tokens & _tokens(text)) / len(req_tokens)


def _clip(text: str, n: int = 140) -> str:
    t = re.sub(r"\s+", " ", (text or "")).strip(" -•*\u2022")
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def _pick(options: Sequence[str], seed: str, salt: str) -> str:
    """Deterministic phrase choice so wording varies between candidates but is stable per resume."""
    h = int(hashlib.md5((seed + "|" + salt).encode("utf-8")).hexdigest()[:8], 16)
    return options[h % len(options)]


def _skill_patterns(skill: str) -> List[re.Pattern]:
    pats = _SKILL_PATTERNS.get(skill)
    if pats:
        return pats
    esc = re.escape(skill.strip())
    return [re.compile(rf"(?<![a-zA-Z0-9_+#.]){esc}(?![a-zA-Z0-9_+#])", re.IGNORECASE)] if esc else []


def _fmt_years(y: float) -> str:
    y = float(y or 0)
    if y <= 0:
        return "no dated"
    if y < 1:
        return f"{int(round(y * 12))} months of"
    return f"{y:.1f} years of"


# ---------------------------------------------------------------------------
# 1. JD -> requirements (cached per JD)
# ---------------------------------------------------------------------------
def extract_jd_requirements(jd: JobRequirements) -> List[Dict[str, Any]]:
    key = jd.jd_hash + "|" + ",".join(jd.must_have_skills) + "|" + ",".join(jd.preferred_skills)
    with _JD_CACHE_LOCK:
        hit = _JD_CACHE.get(key)
    if hit is not None:
        return hit["reqs"]

    reqs: List[Dict[str, Any]] = []
    for s in jd.must_have_skills:
        reqs.append({"kind": "skill", "priority": "must", "requirement": s, "skill": s})
    for s in jd.preferred_skills:
        reqs.append({"kind": "skill", "priority": "nice", "requirement": s, "skill": s})

    if jd.min_years_experience:
        lo, hi = jd.min_years_experience, jd.max_years_experience
        m = EXP_RANGE_RE.search(jd.jd_text)
        txt = f"{lo:g}-{hi:g} years of experience" if (m and hi) else f"{lo:g}+ years of experience"
        reqs.append({"kind": "experience", "priority": "must", "requirement": txt, "min_years": lo, "max_years": hi if m else None})

    if jd.required_degree_level:
        label = _DEGREE_LABEL.get(jd.required_degree_level, jd.required_degree_level)
        fields = f" in {jd.required_fields_of_study[0].title()}" if jd.required_fields_of_study else ""
        reqs.append({"kind": "education", "priority": "must", "requirement": f"{label} degree{fields}", "level": jd.required_degree_level})

    if jd.target_seniority:
        reqs.append({"kind": "seniority", "priority": "nice", "requirement": f"{jd.target_seniority.title()}-level seniority", "level": jd.target_seniority})

    # Free-text requirement / responsibility sentences
    mode = "unknown"
    seen = set()
    for raw in [ln.strip() for ln in jd.jd_text.splitlines() if ln.strip()]:
        low = raw.lower()
        short = len(raw.split()) <= 6
        if short and any(h in low for h in MUST_HAVE_HEADERS):
            mode = "must"; continue
        if short and any(h in low for h in PREFERRED_HEADERS):
            mode = "nice"; continue
        if short and any(h in low for h in _RESP_HEADERS):
            mode = "core"; continue
        for sent in re.split(r"(?<=[.;!?])\s+", raw.lstrip("-•*\u2022 ").strip()):
            sent = sent.strip(" .;")
            words = sent.split()
            if len(words) < 4 or len(sent) > 260:
                continue
            slow = sent.lower()
            if EXP_MIN_RE.search(sent) or EXP_RANGE_RE.search(sent):
                continue  # covered by the experience requirement
            if any(p.search(sent) for _, p in DEGREE_REQ_PATTERNS) and jd.required_degree_level:
                continue  # covered by the education requirement
            skills_here = [c for c, _ in find_skills_in_text(sent)]
            content = _tokens(sent) - {s.lower() for s in skills_here}
            if len(content) < 3:
                continue  # pure skill list; skills already have their own requirements
            if slow in seen:
                continue
            seen.add(slow)
            if any(w in slow for w in ("preferred", "nice to have", "bonus", "a plus", "good to have")) or mode == "nice":
                prio = "nice"
            elif any(w in slow for w in ("must", "required", "mandatory", "essential")) or mode == "must":
                prio = "must"
            else:
                prio = "core"
            kind = "certification" if _CERT_RE.search(sent) else "statement"
            reqs.append({"kind": kind, "priority": prio, "requirement": sent, "tokens": sorted(_tokens(sent))})
            if sum(1 for r in reqs if r["kind"] in ("statement", "certification")) >= 10:
                break

    for i, r in enumerate(reqs):
        r["id"] = f"R{i + 1}"

    with _JD_CACHE_LOCK:
        if len(_JD_CACHE) > 64:
            _JD_CACHE.clear()
        _JD_CACHE[key] = {"reqs": reqs, "emb": None}
    return reqs


def requirement_texts_needing_embeddings(jd: JobRequirements) -> List[str]:
    return [r["requirement"] for r in extract_jd_requirements(jd) if r["kind"] in ("statement", "certification")]


def get_requirement_embeddings(jd: JobRequirements, encoder=None) -> Optional[np.ndarray]:
    """Normalized embeddings of free-text requirements, cached per JD."""
    reqs = extract_jd_requirements(jd)
    key = jd.jd_hash + "|" + ",".join(jd.must_have_skills) + "|" + ",".join(jd.preferred_skills)
    with _JD_CACHE_LOCK:
        entry = _JD_CACHE.get(key)
        if entry is not None and entry.get("emb") is not None:
            return entry["emb"]
    texts = [r["requirement"] for r in reqs if r["kind"] in ("statement", "certification")]
    if not texts or encoder is None:
        return None
    vecs = encoder(texts)
    if vecs is None:
        return None
    mat = _normalize(np.asarray(vecs, dtype=np.float32))
    with _JD_CACHE_LOCK:
        if key in _JD_CACHE:
            _JD_CACHE[key]["emb"] = mat
    return mat


def _normalize(mat: np.ndarray) -> np.ndarray:
    if mat.ndim == 1:
        mat = mat[None, :]
    n = np.linalg.norm(mat, axis=1, keepdims=True)
    n[n == 0] = 1.0
    return mat / n


# ---------------------------------------------------------------------------
# 2. Resume -> evidence units
# ---------------------------------------------------------------------------
def build_evidence_units(parsed: ParsedResume, max_units: Optional[int] = None) -> List[Dict[str, Any]]:
    """All evidence units (capped at 150). Use semantic_unit_indices() for the embedding budget."""
    max_units = max_units or 150
    units: List[Dict[str, Any]] = []

    def add(text: str, section: str, label: str = "", recent: bool = False):
        t = _clip(text, 300)
        if len(t) >= 12:
            units.append({"text": t, "section": section, "label": label, "recent": recent})

    for idx, e in enumerate(parsed.experience):
        label = " @ ".join(p for p in (e.title, e.company) if p) or "Role"
        if e.date_raw:
            label += f" ({e.date_raw})"
        recent = e.is_current or idx == 0
        lines = e.bullets or [ln for ln in (e.raw_block or "").splitlines()[1:] if ln.strip()]
        for b in lines[:8]:
            add(b, "experience", label, recent)
    for p in parsed.projects:
        label = f"Project: {p.name}" if p.name else "Project"
        lines = p.bullets or ([p.description] if p.description else [])
        for b in lines[:5]:
            add(b, "projects", label)
    for sent in re.split(r"(?<=[.!?])\s+", parsed.sections.get("summary", "") or ""):
        add(sent, "summary", "Summary")
    for c in parsed.certifications:
        add(c.raw_text or c.name, "certifications", "Certification")
    for ln in (parsed.sections.get("skills", "") or "").splitlines()[:6]:
        add(ln, "skills", "Skills section")
    for e in parsed.education[:2]:
        add(e.raw_block or f"{e.degree} {e.institution}", "education", "Education")
    if not any(u["section"] in ("experience", "projects") for u in units):
        for ln in (parsed.sections.get("experience", "") or "").splitlines()[:12]:
            add(ln, "experience", "Experience section")

    # keep the most informative units if over budget (experience/projects first, original order kept)
    if len(units) > max_units:
        ranked = sorted(range(len(units)), key=lambda i: (_SECTION_RANK.get(units[i]["section"], 9), i))[:max_units]
        units = [units[i] for i in sorted(ranked)]
    return units


def semantic_unit_indices(
    units: List[Dict[str, Any]], budget: Optional[int] = None, jd: Optional[JobRequirements] = None
) -> List[int]:
    """Indices of the units to embed (embedding is the dominant cost, so this is kept small).
    With a JD: units sharing words with the free-text requirements first, then experience/projects/
    summary/certifications by section rank. Original order kept."""
    budget = budget or settings.explainer_max_units
    cand = [i for i, u in enumerate(units) if u["section"] not in ("skills", "education")]
    if len(cand) <= budget:
        return cand
    req_toks: List[set] = []
    if jd is not None:
        req_toks = [set(r.get("tokens") or _tokens(r["requirement"])) for r in extract_jd_requirements(jd)
                    if r["kind"] in ("statement", "certification")]

    def _key(i: int) -> Tuple:
        ov = max((_keyword_overlap(t, units[i]["text"]) for t in req_toks if t), default=0.0)
        return (-ov, _SECTION_RANK.get(units[i]["section"], 9), 0 if units[i].get("recent") else 1, i)

    return sorted(sorted(cand, key=_key)[:budget])


# ---------------------------------------------------------------------------
# 3. Requirement matching
# ---------------------------------------------------------------------------
def _unit_order_key(u: Dict[str, Any]) -> Tuple:
    first = (u["text"].split() or [""])[0].lower().strip(".,")
    return (_SECTION_RANK.get(u["section"], 9), 0 if u.get("recent") else 1, 0 if first in ACTION_VERBS else 1)


def _match_skill(req, parsed, units, skill_years) -> Dict[str, Any]:
    skill = req["skill"]
    pats = _skill_patterns(skill)
    hits = [u for u in units if any(p.search(u["text"]) for p in pats)]
    hits.sort(key=_unit_order_key)
    listed = skill in parsed.skills_normalized
    if hits and hits[0]["section"] in ("experience", "projects"):
        best = hits[0]
        status, score = "met", (1.0 if best.get("recent") or best["section"] == "projects" else 0.85)
        yrs = skill_years.get(skill, 0.0)
        note = f"used in {best['label']}" + (f"; ~{yrs:.1f} yrs associated" if yrs >= 0.5 else "")
    elif hits or listed:
        best = hits[0] if hits else None
        status, score = "partial", 0.5
        note = "listed but not shown in a role or project"
    else:
        best, status, score, note = None, "missing", 0.0, "not found in resume"
    ev = [{"text": h["text"], "section": h["section"], "source": h["label"]} for h in hits[:2]]
    return {"status": status, "score": score, "evidence": ev, "note": note}


def _match_experience(req, parsed, facts) -> Dict[str, Any]:
    yrs = float(parsed.total_experience_years or 0.0)
    lo = float(req["min_years"])
    if yrs >= lo:
        status, score = "met", 1.0
    elif yrs >= 0.6 * lo:
        status, score = "partial", round(yrs / lo, 2)
    else:
        status, score = "missing", round(min(0.5, yrs / lo), 2) if lo else 0.0
    roles = facts["roles"]
    if roles:
        r0 = roles[0]
        ev_text = f"{yrs:.1f} yrs across {len(roles)} role(s); latest: {r0['title'] or 'Role'} @ {r0['company'] or 'employer'} ({r0['dates'] or 'dates n/a'})"
    else:
        ev_text = "No dated work experience found"
    return {"status": status, "score": score, "evidence": [{"text": ev_text, "section": "experience", "source": "Timeline"}],
            "note": f"{yrs:.1f} of {lo:g}+ years"}


def _match_education(req, parsed) -> Dict[str, Any]:
    need = DEGREE_RANK.get(req["level"], 0)
    have = DEGREE_RANK.get(parsed.highest_degree_level, 0)
    best = None
    for e in parsed.education:
        if e.degree_level == parsed.highest_degree_level:
            best = e
            break
    ev = [{"text": _clip(" ".join(x for x in (best.degree, best.field, best.institution, str(best.year or "")) if x)), "section": "education", "source": "Education"}] if best else []
    if have >= need and have > 0:
        return {"status": "met", "score": 1.0, "evidence": ev, "note": f"has {parsed.highest_degree_level}"}
    if have > 0:
        return {"status": "partial", "score": 0.5, "evidence": ev, "note": f"has {parsed.highest_degree_level}, needs {req['level']}"}
    return {"status": "missing", "score": 0.0, "evidence": ev, "note": "no qualifying degree found"}


def _match_seniority(req, parsed) -> Dict[str, Any]:
    if not parsed.experience:
        return {"status": "missing", "score": 0.0, "evidence": [], "note": "no roles to infer seniority"}
    title = parsed.experience[0].title
    cand = infer_title_seniority(title)
    diff = SENIORITY_ORDER[cand] - SENIORITY_ORDER[req["level"]]
    ev = [{"text": f"Latest title: {title or 'n/a'} (reads as {cand})", "section": "experience", "source": "Timeline"}]
    if diff == 0:
        return {"status": "met", "score": 1.0, "evidence": ev, "note": f"{cand} matches"}
    if abs(diff) == 1:
        return {"status": "partial", "score": 0.6, "evidence": ev, "note": f"{cand} vs {req['level']} ({'above' if diff > 0 else 'below'})"}
    return {"status": "missing", "score": 0.2, "evidence": ev, "note": f"{cand} vs {req['level']}"}


def _match_statement(req, units, sims_row: Optional[np.ndarray], sem_idx: Optional[List[int]] = None) -> Dict[str, Any]:
    toks = set(req.get("tokens") or _tokens(req["requirement"]))
    scored = []
    if sims_row is not None and sem_idx is not None:
        for j, i in enumerate(sem_idx):
            scored.append((0.8 * float(sims_row[j]) + 0.2 * _keyword_overlap(toks, units[i]["text"]), i))
    else:
        sims_row = None
        for i, u in enumerate(units):
            if u["section"] in ("skills", "education"):
                continue
            scored.append((_keyword_overlap(toks, u["text"]), i))
    if not scored:
        return {"status": "missing", "score": 0.0, "evidence": [], "note": "no resume lines to compare"}
    scored.sort(key=lambda x: (-x[0], _unit_order_key(units[x[1]])))
    best_s, best_i = scored[0]
    if sims_row is not None:
        met_t, part_t = settings.explainer_met_threshold, settings.explainer_partial_threshold
    else:
        met_t, part_t = 0.40, 0.20
    status = "met" if best_s >= met_t else ("partial" if best_s >= part_t else "missing")
    ev = [] if status == "missing" else [
        {"text": units[i]["text"], "section": units[i]["section"], "source": units[i]["label"], "similarity": round(s, 3)}
        for s, i in scored[:2] if s >= part_t
    ]
    return {"status": status, "score": round(max(0.0, min(1.0, best_s)), 3), "evidence": ev,
            "note": "closest resume evidence" if ev else "no closely related experience found"}


# ---------------------------------------------------------------------------
# 4. Facts and risks
# ---------------------------------------------------------------------------
def _collect_facts(parsed: ParsedResume, scoring) -> Dict[str, Any]:
    exp_detail = (scoring.feature_details or {}).get("experience", {}) if scoring else {}
    skill_years: Dict[str, float] = {}
    skill_recent: Dict[str, bool] = {}
    skill_evid: Dict[str, bool] = {}
    for o in parsed.skill_occurrences:
        skill_years[o.canonical_name] = max(skill_years.get(o.canonical_name, 0.0), float(o.years_associated or 0.0))
        skill_recent[o.canonical_name] = skill_recent.get(o.canonical_name, False) or bool(o.is_recent)
        skill_evid[o.canonical_name] = skill_evid.get(o.canonical_name, False) or o.section in ("experience", "projects")
    roles = [
        {"title": e.title, "company": e.company, "dates": e.date_raw, "duration_months": e.duration_months, "is_current": e.is_current}
        for e in parsed.experience
    ]
    finished = [r["duration_months"] for r in roles if not r["is_current"] and r["duration_months"] > 0]
    return {
        "candidate_name": parsed.contact.name,
        "total_experience_years": round(float(parsed.total_experience_years or 0.0), 2),
        "relevant_experience_years": float(exp_detail.get("relevant_years", 0.0) or 0.0),
        "current_title": roles[0]["title"] if roles else "",
        "current_company": roles[0]["company"] if roles else "",
        "roles": roles[:8],
        "companies": list(dict.fromkeys(r["company"] for r in roles if r["company"]))[:8],
        "avg_tenure_months": round(sum(finished) / len(finished), 1) if finished else None,
        "seniority": infer_title_seniority(roles[0]["title"]) if roles else None,
        "education": [
            {"degree": e.degree, "level": e.degree_level, "field": e.field, "institution": e.institution, "year": e.year, "gpa": e.gpa}
            for e in parsed.education[:3]
        ],
        "highest_degree_level": parsed.highest_degree_level,
        "certifications": [c.name for c in parsed.certifications][:6],
        "skills_with_years": sorted(
            [
                {"skill": s, "years": round(skill_years.get(s, 0.0), 1), "recent": skill_recent.get(s, False), "evidenced": skill_evid.get(s, False)}
                for s in parsed.skills_normalized
            ],
            key=lambda d: (-int(d["evidenced"]), -d["years"], d["skill"]),
        )[:20],
        "achievements": [{"text": _clip(a.text, 180), "metric": a.value_str, "type": a.metric_type} for a in parsed.quantified_achievements[:5]],
        "projects": [p.name for p in parsed.projects if p.name][:6],
        "employment_gaps": [g.model_dump() for g in parsed.employment_gaps[:3]],
    }, skill_years


def _risk_flags(parsed: ParsedResume, facts: Dict[str, Any], matches: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    flags: List[Dict[str, Any]] = []
    roles = facts["roles"]
    finished = [r for r in roles if not r["is_current"] and r["duration_months"] > 0]
    if len(finished) >= 3 and facts["avg_tenure_months"] is not None and facts["avg_tenure_months"] < 14:
        flags.append({"flag": "short_tenure", "severity": "medium",
                      "detail": f"Average tenure {facts['avg_tenure_months']:.0f} months across {len(finished)} completed roles"})
    for g in parsed.employment_gaps[:2]:
        if g.gap_months >= 6:
            flags.append({"flag": "employment_gap", "severity": "low" if g.gap_months < 12 else "medium",
                          "detail": f"{g.gap_months}-month gap ({g.start_date} to {g.end_date})"})
    listed_only = [m["requirement"] for m in matches if m["kind"] == "skill" and m["priority"] == "must" and m["status"] == "partial"]
    if listed_only:
        flags.append({"flag": "unverified_must_haves", "severity": "medium",
                      "detail": "Must-have skills only listed, not shown in work: " + ", ".join(listed_only[:5])})
    if roles and parsed.total_experience_months == 0:
        flags.append({"flag": "undated_experience", "severity": "low", "detail": "Roles found but no parseable dates"})
    ext = parsed.extraction
    if ext.mean_ocr_confidence is not None and ext.mean_ocr_confidence < settings.ocr_low_confidence_threshold:
        flags.append({"flag": "low_ocr_confidence", "severity": "low",
                      "detail": f"Scanned resume read with {ext.mean_ocr_confidence:.0f}% OCR confidence; details may be incomplete"})
    if parsed.word_count and parsed.word_count < 120:
        flags.append({"flag": "thin_resume", "severity": "low", "detail": f"Only {parsed.word_count} words of content"})
    return flags


# ---------------------------------------------------------------------------
# 5. Narrative
# ---------------------------------------------------------------------------
def _join(items: List[str], n: int = 4) -> str:
    items = [i for i in items if i][:n]
    if not items:
        return ""
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _summary(parsed, facts, matches, scoring, role, seed) -> str:
    name = facts["candidate_name"] if facts["candidate_name"] and facts["candidate_name"] != "Unknown" else "This candidate"
    must = [m for m in matches if m["priority"] == "must"]
    must_met = [m for m in must if m["status"] == "met"]
    must_skill_missing = [m["requirement"] for m in must if m["kind"] == "skill" and m["status"] == "missing"]
    must_skill_partial = [m["requirement"] for m in must if m["kind"] == "skill" and m["status"] == "partial"]
    yrs = facts["total_experience_years"]
    parts: List[str] = []

    # Who they are
    if facts["roles"]:
        r0 = facts["roles"][0]
        title = r0["title"] or "professional"
        at = f" at {r0['company']}" if r0["company"] else ""
        verb = "is currently" if r0["is_current"] else _pick(["most recently worked as", "was last", "last served as"], seed, "who")
        parts.append(f"{name} {verb} {_article(title)} {title}{at}, with {_fmt_years(yrs)} experience"
                     + (f" across {len(facts['companies'])} employers" if len(facts["companies"]) > 1 else "") + ".")
    elif facts["projects"]:
        parts.append(f"{name} has no dated work history; the profile rests on {len(facts['projects'])} project(s) such as {facts['projects'][0]}.")
    else:
        parts.append(f"{name} has no dated work history in the resume.")

    # Coverage with one concrete quote
    quoted = None
    if must:
        lead = _pick(["Covers", "Meets", "Satisfies"], seed, "cov")
        cov = f"{lead} {len(must_met)} of {len(must)} must-have requirements"
        quoted = next((m for m in must_met if m["kind"] == "skill" and m["evidence"]), None)
        if quoted:
            q = _clip(quoted["evidence"][0]["text"], 110)
            cov += f"; for {quoted['requirement']}, for example: \u201c{q}\u201d"
        parts.append(cov + ".")

    # Gaps
    if must_skill_missing:
        parts.append(_pick(["No evidence of", "Missing", "Lacks"], seed, "gap") + f" {_join(must_skill_missing)}.")
    if must_skill_partial:
        parts.append(f"{_join(must_skill_partial)} {'is' if len(must_skill_partial) == 1 else 'are'} only listed, not demonstrated in a role or project.")
    exp_m = next((m for m in matches if m["kind"] == "experience"), None)
    if exp_m and exp_m["status"] != "met":
        parts.append(f"Experience is short of the bar ({exp_m['note']}).")

    # Stand-out impact (skip a line already quoted above)
    quoted_txt = _clip(quoted["evidence"][0]["text"], 110) if (must and quoted) else ""
    ach = next((a for a in facts["achievements"] if _clip(a["text"], 110) != quoted_txt), None)
    if ach:
        parts.append(_pick(["Stand-out impact:", "Notable result:", "Strongest quantified result:"], seed, "ach")
                     + f" \u201c{_clip(ach['text'], 120)}\u201d.")

    # Decision context
    if scoring is not None:
        if scoring.filter_evaluation.knockout_reasons:
            parts.append(f"Filtered out ({'; '.join(scoring.filter_evaluation.knockout_reasons[:2])}) despite a {scoring.final_score:.1f}% score.")
        else:
            parts.append(f"Scores {scoring.final_score:.1f}% for {role} \u2192 {scoring.decision}.")
    return " ".join(parts)


def _article(word: str) -> str:
    return "an" if (word[:1].lower() in "aeiou") else "a"


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def explain_with_evidence(
    parsed: ParsedResume,
    jd: JobRequirements,
    scoring=None,
    evidence_payload: Optional[Dict[str, Any]] = None,
    unit_embeddings: Optional[np.ndarray] = None,
    req_embeddings: Optional[np.ndarray] = None,
    units: Optional[List[Dict[str, Any]]] = None,
    sem_idx: Optional[List[int]] = None,
) -> StructuredExplanation:
    """Build the full local explanation. Embeddings are optional (keyword fallback).
    unit_embeddings must be aligned with sem_idx (default: semantic_unit_indices(units))."""
    reqs = extract_jd_requirements(jd)
    units = units if units is not None else build_evidence_units(parsed)
    if sem_idx is None:
        sem_idx = semantic_unit_indices(units, jd=jd)
    facts, skill_years = _collect_facts(parsed, scoring)
    role = jd.title or "the role"
    seed = parsed.extraction.content_hash or parsed.resume_id or facts["candidate_name"]

    sims = None
    if unit_embeddings is not None and req_embeddings is not None and len(sem_idx) and len(unit_embeddings) == len(sem_idx):
        sims = req_embeddings @ _normalize(np.asarray(unit_embeddings, dtype=np.float32)).T

    matches: List[Dict[str, Any]] = []
    stmt_idx = 0
    for r in reqs:
        if r["kind"] == "skill":
            res = _match_skill(r, parsed, units, skill_years)
        elif r["kind"] == "experience":
            res = _match_experience(r, parsed, facts)
        elif r["kind"] == "education":
            res = _match_education(r, parsed)
        elif r["kind"] == "seniority":
            res = _match_seniority(r, parsed)
        else:
            row = sims[stmt_idx] if sims is not None and stmt_idx < len(sims) else None
            stmt_idx += 1
            res = _match_statement(r, units, row, sem_idx)
        matches.append({"id": r["id"], "requirement": r["requirement"], "kind": r["kind"], "priority": r["priority"], **res})

    risks = _risk_flags(parsed, facts, matches)

    # Strengths (concrete, quoted)
    strengths: List[EvidenceClaim] = []
    for m in [m for m in matches if m["status"] == "met" and m["evidence"]]:
        if m["kind"] == "skill":
            strengths.append(EvidenceClaim(claim=f"{m['requirement']} \u2014 {m['note']}", evidence=f"\u201c{_clip(m['evidence'][0]['text'])}\u201d"))
        elif m["kind"] in ("experience", "education", "seniority"):
            strengths.append(EvidenceClaim(claim=f"Meets: {m['requirement']}", evidence=m["evidence"][0]["text"]))
        else:
            strengths.append(EvidenceClaim(claim=f"Relevant to \u201c{_clip(m['requirement'], 80)}\u201d", evidence=f"\u201c{_clip(m['evidence'][0]['text'])}\u201d ({m['evidence'][0]['source']})"))
        if len(strengths) >= 5:
            break
    for a in facts["achievements"][:2]:
        if len(strengths) >= 6:
            break
        strengths.append(EvidenceClaim(claim=f"Quantified impact ({a['metric']})", evidence=f"\u201c{a['text']}\u201d"))

    # Gaps
    gaps: List[GapItem] = []
    miss_must = [m["requirement"] for m in matches if m["priority"] == "must" and m["kind"] == "skill" and m["status"] == "missing"]
    if miss_must:
        gaps.append(GapItem(gap=f"Missing must-have: {_join(miss_must, 6)}", impact="Lowers must-have coverage; may trigger the hard filter."))
    part_must = [m["requirement"] for m in matches if m["priority"] == "must" and m["kind"] == "skill" and m["status"] == "partial"]
    if part_must:
        gaps.append(GapItem(gap=f"Listed but not demonstrated: {_join(part_must, 6)}", impact="No job or project line shows these in use."))
    for m in matches:
        if m["kind"] in ("experience", "education") and m["status"] != "met":
            gaps.append(GapItem(gap=f"{m['requirement']}: {m['note']}", impact="Below the stated requirement."))
    for m in matches:
        if m["kind"] in ("statement", "certification") and m["priority"] in ("must", "core") and m["status"] == "missing":
            gaps.append(GapItem(gap=f"No evidence for \u201c{_clip(m['requirement'], 90)}\u201d", impact="Requirement not reflected in the resume."))
            if len(gaps) >= 5:
                break
    miss_nice = [m["requirement"] for m in matches if m["priority"] == "nice" and m["kind"] == "skill" and m["status"] == "missing"]
    if miss_nice and len(gaps) < 6:
        gaps.append(GapItem(gap=f"Nice-to-have not found: {_join(miss_nice, 5)}", impact="Minor; affects preferred-skill coverage."))
    for f in risks:
        if len(gaps) >= 7:
            break
        if f["flag"] != "unverified_must_haves":
            gaps.append(GapItem(gap=f["detail"], impact=f"Risk flag ({f['severity']})."))
    if not gaps:
        gaps.append(GapItem(gap="No requirement gaps found", impact="Ranking depends on depth of evidence and semantic fit."))
    if not strengths:
        strengths.append(EvidenceClaim(claim="Limited matching evidence", evidence=f"{len(units)} resume lines compared against {len(reqs)} requirements"))

    must = [m for m in matches if m["priority"] == "must"]
    nice = [m for m in matches if m["priority"] == "nice"]
    total_w = sum(2 if m["priority"] == "must" else 1 for m in matches) or 1
    match_summary = {
        "requirements_total": len(matches),
        "must_total": len(must),
        "must_met": sum(1 for m in must if m["status"] == "met"),
        "must_partial": sum(1 for m in must if m["status"] == "partial"),
        "must_missing": sum(1 for m in must if m["status"] == "missing"),
        "core_total": sum(1 for m in matches if m["priority"] == "core"),
        "core_met": sum(1 for m in matches if m["priority"] == "core" and m["status"] == "met"),
        "nice_total": len(nice),
        "nice_met": sum(1 for m in nice if m["status"] == "met"),
        "coverage_pct": round(100.0 * sum((2 if m["priority"] == "must" else 1) * m["score"] for m in matches) / total_w, 1),
        "semantic": sims is not None,
    }

    summary = _summary(parsed, facts, matches, scoring, role, seed)

    ev = evidence_payload or {}
    diff_parts: List[str] = []
    if ev.get("cooccurrence_profiles"):
        diff_parts.append(f"Profile signals: {', '.join(ev['cooccurrence_profiles'][:2])}")
    tb = ev.get("tie_break") or {}
    if tb.get("tie_break_reason"):
        diff_parts.append(tb["tie_break_reason"])
    elif ev.get("percentile") is not None:
        diff_parts.append(f"Ranks at {ev['percentile']:.1f}th percentile of evaluated resumes")
    if facts["achievements"]:
        diff_parts.append(f"Top metric: {facts['achievements'][0]['metric']}")
    differentiating_note = ". ".join(diff_parts) if diff_parts else f"Coverage {match_summary['coverage_pct']}% of weighted requirements."

    bullet_reasons = [f"Strength: {s.claim} \u2014 {s.evidence}" for s in strengths[:4]] + [f"Gap: {g.gap} ({g.impact})" for g in gaps[:3]]

    return StructuredExplanation(
        source="local_evidence",
        explanation_source="local",
        summary=summary,
        local_summary=summary,
        strengths=strengths,
        gaps=gaps,
        differentiating_note=differentiating_note,
        bullet_reasons=bullet_reasons,
        requirements_match=matches,
        match_summary=match_summary,
        facts=facts,
        risk_flags=risks,
    )