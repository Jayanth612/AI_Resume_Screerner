"""Structured SQL QA over SQLite candidates, parsed_resumes, features, scores, traces, tiebreaks."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from app.chat.intent_router import ChatIntent
from app.scoring.tiebreaker import select_top_n
from app.storage.sqlite_store import SQLiteStore


def _find_candidate_matches(store: SQLiteStore, question: str, job_id: Optional[str], resume_ids: List[str]) -> List[Dict[str, Any]]:
    """Resolve candidate rows by explicit resume_id or candidate_name substring in the question."""
    with store.connect() as conn:
        where = "WHERE c.job_id = ?" if job_id else "WHERE 1=1"
        params: List[Any] = [job_id] if job_id else []
        rows = conn.execute(
            f"""
            SELECT c.resume_id, c.candidate_name, c.status, c.error_message,
                   s.final_score, s.percentile, s.decision, s.passed_hard_filters,
                   s.knockout_reasons_json, s.breakdown_json, s.explanation_json,
                   t.rank_pos, t.reason AS tie_reason,
                   f.sub_features_json, f.feature_details_json
            FROM candidates c
            LEFT JOIN scores s ON s.resume_id = c.resume_id AND s.job_id = c.job_id
            LEFT JOIN tiebreaks t ON t.resume_id = c.resume_id AND t.job_id = c.job_id
            LEFT JOIN features f ON f.resume_id = c.resume_id AND f.job_id = c.job_id
            {where}
            ORDER BY COALESCE(t.rank_pos, 9999999) ASC
            """,
            params,
        ).fetchall()

    q_low = question.lower()
    matched: List[Dict[str, Any]] = []
    rid_set = {r.upper() for r in resume_ids}

    for r in rows:
        name = (r["candidate_name"] or "").strip()
        rid = r["resume_id"]
        hit = rid.upper() in rid_set
        if not hit and name and name.lower() != "unknown":
            # Match full name or distinctive parts (>=3 chars)
            parts = [p for p in re.split(r"\s+", name.lower()) if len(p) >= 3]
            if name.lower() in q_low or any(re.search(rf"\b{re.escape(p)}\b", q_low) for p in parts):
                hit = True
        if hit:
            matched.append(dict(r))
    return matched


def answer_structured_query(
    store: SQLiteStore,
    question: str,
    intent: ChatIntent,
    job_id: Optional[str] = None,
    prior_citations: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[str, List[Dict[str, Any]]]:
    """Answer structured HR questions directly from SQLite aggregations & rows."""
    if intent.kind == "top_n":
        with store.connect() as conn:
            where = ["c.status = 'PROCESSED'"]
            params: List[Any] = []
            if job_id:
                where.append("c.job_id = ?")
                params.append(job_id)
            if intent.decision_filter:
                where.append("s.decision = ?")
                params.append(intent.decision_filter)

            rows = conn.execute(
                f"""
                SELECT c.resume_id, c.candidate_name, s.final_score, s.percentile, s.decision,
                       s.passed_hard_filters, t.rank_pos, t.reason AS tie_reason,
                       f.sub_features_json, f.feature_details_json
                FROM candidates c
                JOIN scores s ON s.resume_id = c.resume_id AND s.job_id = c.job_id
                LEFT JOIN tiebreaks t ON t.resume_id = c.resume_id AND t.job_id = c.job_id
                LEFT JOIN features f ON f.resume_id = c.resume_id AND f.job_id = c.job_id
                WHERE {' AND '.join(where)}
                ORDER BY COALESCE(t.rank_pos, 9999999) ASC, s.final_score DESC
                LIMIT ?
                """,
                params + [intent.top_n + 5],
            ).fetchall()

        if not rows:
            return "No processed candidates were found in the database for this job.", []

        pool = []
        for r in rows:
            fd = json.loads(r["feature_details_json"])
            pool.append(
                {
                    "resume_id": r["resume_id"],
                    "candidate_name": r["candidate_name"] or "Unknown",
                    "final_score": r["final_score"],
                    "percentile": r["percentile"],
                    "decision": r["decision"],
                    "passed_hard_filters": bool(r["passed_hard_filters"]),
                    "sub_features": json.loads(r["sub_features_json"]),
                    "recent_relevant_years": float(fd.get("experience", {}).get("recent_relevant_years", 0.0)),
                    "total_years": float(fd.get("experience", {}).get("total_years", 0.0)),
                    "tie_reason": r["tie_reason"] or "",
                }
            )

        sel = select_top_n(pool, n=intent.top_n, eligible_only=True)
        lines = [f"Top {len(sel.selected)} candidate(s) from SQLite ranking ({sel.winning_reason}):"]
        citations = []
        for idx, item in enumerate(sel.selected, 1):
            sf = item["sub_features"]
            lines.append(
                f"{idx}. {item['candidate_name']} ({item['resume_id']}) — {item['final_score']:.2f}% "
                f"[{item['decision']}] | Must-have: {sf.get('required_skill_coverage', 0)*100:.0f}%, "
                f"Evidence skill: {sf.get('evidence_skill_score', 0)*100:.0f}%, "
                f"Exp: {item.get('total_years', 0):.1f} yrs"
                + (f" | {item['tie_reason']}" if item.get("tie_reason") else "")
            )
            citations.append(
                {
                    "resume_id": item["resume_id"],
                    "candidate_name": item["candidate_name"],
                    "score": item["final_score"],
                    "decision": item["decision"],
                    "rank": idx,
                }
            )
        return "\n".join(lines), citations

    if intent.kind == "filter_query":
        with store.connect() as conn:
            where = ["c.status = 'PROCESSED'"]
            params: List[Any] = []
            if job_id:
                where.append("c.job_id = ?")
                params.append(job_id)

            rows = conn.execute(
                f"""
                SELECT c.resume_id, c.candidate_name, s.final_score, s.decision, t.rank_pos,
                       p.parsed_json, f.feature_details_json
                FROM candidates c
                JOIN scores s ON s.resume_id = c.resume_id AND s.job_id = c.job_id
                JOIN parsed_resumes p ON p.resume_id = c.resume_id
                LEFT JOIN tiebreaks t ON t.resume_id = c.resume_id AND t.job_id = c.job_id
                LEFT JOIN features f ON f.resume_id = c.resume_id AND f.job_id = c.job_id
                WHERE {' AND '.join(where)}
                ORDER BY s.final_score DESC
                """,
                params,
            ).fetchall()

        matches = []
        req_skills = {s.lower() for s in intent.skills}
        for r in rows:
            parsed = json.loads(r["parsed_json"])
            cand_skills = {s.lower() for s in parsed.get("skills_normalized", [])}
            yrs = float(parsed.get("total_experience_years", 0.0))
            if req_skills and not req_skills.issubset(cand_skills):
                continue
            if intent.min_years is not None and yrs < intent.min_years:
                continue
            matches.append((r, yrs))

        if not matches:
            crit = []
            if intent.skills:
                crit.append("skills: " + ", ".join(intent.skills))
            if intent.min_years is not None:
                crit.append(f">= {intent.min_years} years")
            return f"No candidates in the database matched ({'; '.join(crit)}).", []

        lines = [f"Found {len(matches)} matching candidate(s):"]
        citations = []
        for r, yrs in matches[:15]:
            lines.append(
                f"- {r['candidate_name']} ({r['resume_id']}): {r['final_score']:.2f}% [{r['decision']}], "
                f"{yrs:.1f} yrs merged experience"
            )
            citations.append(
                {
                    "resume_id": r["resume_id"],
                    "candidate_name": r["candidate_name"],
                    "score": r["final_score"],
                    "decision": r["decision"],
                    "rank": r["rank_pos"],
                }
            )
        return "\n".join(lines), citations

    if intent.kind == "why_rejected":
        matched = _find_candidate_matches(store, question, job_id, intent.resume_ids)
        if not matched and prior_citations:
            # Follow-up question referring to last discussed candidate
            matched = _find_candidate_matches(store, "", job_id, [prior_citations[0]["resume_id"]])
        if not matched:
            return "Could not identify which candidate you are asking about in the stored resumes. Please specify a candidate name or resume ID (e.g., RES_...).", []

        r = matched[0]
        knockouts = json.loads(r["knockout_reasons_json"]) if r["knockout_reasons_json"] else []
        expl = json.loads(r["explanation_json"]) if r["explanation_json"] else {}
        sf = json.loads(r["sub_features_json"]) if r["sub_features_json"] else {}

        parts = [
            f"{r['candidate_name']} ({r['resume_id']}) has status {r['status']}, decision {r['decision'] or 'N/A'}, score {r['final_score'] if r['final_score'] is not None else 'N/A'}%."
        ]
        if r["error_message"]:
            parts.append(f"Processing error: {r['error_message']}")
        if knockouts:
            parts.append("Hard filter knockouts: " + "; ".join(knockouts))
        if expl.get("gaps"):
            parts.append("Key gaps: " + "; ".join(f"{g['gap']} ({g['impact']})" for g in expl["gaps"][:3]))
        if sf:
            parts.append(
                f"Sub-scores — Must-have skills: {sf.get('required_skill_coverage', 0)*100:.0f}%, "
                f"Evidence skills: {sf.get('evidence_skill_score', 0)*100:.0f}%, "
                f"Experience: {sf.get('relevant_experience', 0)*100:.0f}%."
            )
        return "\n".join(parts), [
            {
                "resume_id": r["resume_id"],
                "candidate_name": r["candidate_name"],
                "score": r["final_score"],
                "decision": r["decision"],
                "rank": r["rank_pos"],
            }
        ]

    if intent.kind == "compare":
        matched = _find_candidate_matches(store, question, job_id, intent.resume_ids)
        if len(matched) < 2 and prior_citations and len(prior_citations) >= 2:
            matched = _find_candidate_matches(
                store, "", job_id, [c["resume_id"] for c in prior_citations[:2]]
            )
        if len(matched) < 2:
            return "Please name two candidates or resume IDs present in the database to compare (e.g., 'compare Alice and Bob').", []

        a, b = matched[0], matched[1]
        sf_a = json.loads(a["sub_features_json"] or "{}")
        sf_b = json.loads(b["sub_features_json"] or "{}")
        fd_a = json.loads(a["feature_details_json"] or "{}")
        fd_b = json.loads(b["feature_details_json"] or "{}")

        lines = [
            f"Comparison: {a['candidate_name']} ({a['resume_id']}) vs {b['candidate_name']} ({b['resume_id']}):",
            f"- Final Score: {a['final_score']:.2f}% ({a['decision']}, Rank #{a['rank_pos']}) vs {b['final_score']:.2f}% ({b['decision']}, Rank #{b['rank_pos']})",
            f"- Must-Have Skills: {sf_a.get('required_skill_coverage', 0)*100:.0f}% vs {sf_b.get('required_skill_coverage', 0)*100:.0f}%",
            f"- Evidence-Weighted Skills: {sf_a.get('evidence_skill_score', 0)*100:.0f}% vs {sf_b.get('evidence_skill_score', 0)*100:.0f}%",
            f"- Merged Experience: {fd_a.get('experience', {}).get('total_years', 0):.1f} yrs vs {fd_b.get('experience', {}).get('total_years', 0):.1f} yrs",
            f"- Semantic Alignment: {sf_a.get('semantic_similarity', 0)*100:.0f}% vs {sf_b.get('semantic_similarity', 0)*100:.0f}%",
            f"- Achievements Impact: {sf_a.get('achievements_impact', 0)*100:.0f}% vs {sf_b.get('achievements_impact', 0)*100:.0f}%",
        ]
        citations = [
            {"resume_id": x["resume_id"], "candidate_name": x["candidate_name"], "score": x["final_score"], "decision": x["decision"], "rank": x["rank_pos"]}
            for x in (a, b)
        ]
        return "\n".join(lines), citations

    return "Unsupported structured intent.", []
