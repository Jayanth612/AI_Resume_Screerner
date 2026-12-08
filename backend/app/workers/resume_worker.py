"""
Resume processing worker.

Key design decisions for speed:
  1. batch_ingestion()  — text extraction in parallel threads + nlp.pipe() once
  2. All pipeline stages run in-memory; NO DB writes until the very end
  3. Single db.commit() per resume — eliminates MySQL lock contention
  4. Per-resume stages run in a thread pool after batch ingestion
  5. segmentation_stage does one merged pass over doc.sents for grammar,
     semantic_role and section_behavior so the doc is never iterated twice
"""

import time, uuid
from app.database import SessionLocal
from app.models.resume   import Resume
from app.models.engine_score import EngineScore
from app.models.explanation  import Explanation

from app.pipeline.ingestion              import ingestion_stage, batch_ingestion
from app.pipeline.document_intelligence  import document_intelligence_stage
from app.pipeline.segmentation           import segmentation_stage
from app.pipeline.grammar_engine         import grammar_stage
from app.pipeline.semantic_role_engine   import semantic_role_stage
from app.pipeline.discourse_engine       import discourse_stage
from app.pipeline.section_behavior_engine import section_behavior_stage
from app.pipeline.consistency_engine     import consistency_stage
from app.pipeline.quality_gate           import quality_gate_stage
from app.pipeline.ner_engine             import ner_stage
from app.pipeline.skill_intelligence     import skill_intelligence_stage
from app.pipeline.matching_engine        import matching_stage


# ── Pure in-memory pipeline — NO DB access ───────────────────────────────────

def _run_pipeline_pure(data: dict, jd_data: dict) -> dict:
    """
    Run all pipeline stages on already-ingested data.
    Returns a result dict. Never touches the database.
    """
    result = {
        "status":        "ERROR",
        "error_message": None,
        "quality_score": None,
        "decision":      None,
        "final_score":   None,
        "candidate_name": None,
        "extracted_text": data.get("raw_text", "")[:5000],
        "file_path":     data.get("file_path", ""),
        "skill_data":    None,
        "engine_scores": [],
        "reasons":       [],
    }

    try:
        data = document_intelligence_stage(data)
        data = segmentation_stage(data)        # single merged pass over doc.sents
        data = grammar_stage(data)             # reads sent_analysis — no extra iteration
        data = semantic_role_stage(data)       # reads sent_analysis — no extra iteration
        data = discourse_stage(data)           # TF-IDF, fast
        data = section_behavior_stage(data)    # reads sent_analysis — no extra iteration
        data = consistency_stage(data)         # regex only

        is_valid, quality_score = quality_gate_stage(data)
        result["quality_score"] = quality_score

        if not is_valid:
            result["status"]  = "INVALID_RESUME"
            result["decision"] = "REJECTED"
            reasons = []
            if data.get("grammar_score", 0) < 0.20:
                reasons.append("Poor grammar quality")
            if data.get("semantic_role_score", 0) < 0.50:
                reasons.append("Weak sentence structure")
            if data.get("fragment_ratio", 0) > 0.60:
                reasons.append("Too many incomplete sentences")
            if quality_score < 0.45:
                reasons.append("Overall quality below threshold")
            result["error_message"] = (
                "Quality gate failed: " + ", ".join(reasons)
                if reasons else "Resume quality below minimum standards"
            )
            return result

        data = ner_stage(data)
        names = data.get("entities", {}).get("names", [])
        result["candidate_name"] = names[0] if names else None

        data["jd_data"] = jd_data
        data = skill_intelligence_stage(data)
        final_score, final_score_data = matching_stage(data, jd_data)

        matched_skills = []
        missing_skills = []
        if jd_data.get("mandatory_skills"):
            skill_conf = data.get("skill_confidence", {})
            for skill in jd_data["mandatory_skills"]:
                (matched_skills if skill_conf.get(skill, 0) > 0.3 else missing_skills).append(skill)

        result["skill_data"] = {
            "matched":       matched_skills,
            "missing":       missing_skills,
            "all_jd_skills": jd_data.get("mandatory_skills", []) + jd_data.get("optional_skills", [])[:5],
        }
        result["status"]      = "PROCESSED"
        result["final_score"] = final_score
        result["decision"]    = final_score_data["decision"]
        result["engine_scores"] = [
            ("Skill Match",    round(final_score_data.get("skill_score",      0) * 100, 2)),
            ("Experience",     round(final_score_data.get("experience_score", 0) * 100, 2)),
            ("Education",      round(final_score_data.get("education_score",  0) * 100, 2)),
            ("Semantic Match", round(final_score_data.get("semantic_score",   0) * 100, 2)),
            ("Quality Gate",   round(quality_score                              * 100, 2)),
        ]
        result["reasons"] = final_score_data.get("reasons", [])

    except Exception as e:
        import traceback; traceback.print_exc()
        result["status"]        = "ERROR"
        result["error_message"] = f"Processing error: {e}"

    return result


# ── Single DB write per resume ────────────────────────────────────────────────

def _write_result(resume_id: str, res: dict, db) -> None:
    """Write a completed pipeline result to DB in one transaction."""
    resume = db.query(Resume).filter(Resume.resume_id == resume_id).first()
    if not resume:
        return

    resume.status         = res["status"]
    resume.extracted_text = res["extracted_text"]
    resume.quality_score  = res["quality_score"]
    resume.decision       = res["decision"]
    resume.final_score    = res["final_score"]
    resume.file_path      = res["file_path"]
    resume.error_message  = res["error_message"]
    resume.skill_data     = res["skill_data"]

    if res["candidate_name"] and (not resume.candidate_name or resume.candidate_name == "Unknown"):
        resume.candidate_name = res["candidate_name"]

    for engine_name, score in res.get("engine_scores", []):
        db.add(EngineScore(id=uuid.uuid4().hex, resume_id=resume_id, engine=engine_name, score=score))

    for reason in res.get("reasons", []):
        db.add(Explanation(id=uuid.uuid4().hex, resume_id=resume_id, message=reason))

    db.commit()


# ── Single-resume path ────────────────────────────────────────────────────────

def process_resume_async(resume_id: str, file_path: str, jd_data: dict = None):
    if jd_data is None:
        jd_data = {}
    db = SessionLocal()
    try:
        data = ingestion_stage(file_path)
        res  = _run_pipeline_pure(data, jd_data)
        _write_result(resume_id, res, db)
    except Exception as e:
        import traceback; traceback.print_exc()
        resume = db.query(Resume).filter(Resume.resume_id == resume_id).first()
        if resume:
            resume.status        = "ERROR"
            resume.error_message = str(e)
            db.commit()
    finally:
        db.close()


# ── Batch path ────────────────────────────────────────────────────────────────

def process_batch(items: list, jd_data: dict = None):
    if not items:
        return
    if jd_data is None:
        jd_data = {}

    t0         = time.perf_counter()
    ids        = [i[0] for i in items]
    file_paths = [i[1] for i in items]
    n          = len(items)
    print(f"[Batch] Starting {n} resumes")

    # Step 1 — batch extract + spaCy nlp.pipe() (most expensive, done once)
    ingestion_results = batch_ingestion(file_paths)
    print(f"[Batch] Ingestion done in {time.perf_counter()-t0:.1f}s")

    # Step 2 — run pipeline in-memory per resume (parallel threads)
    # These stages are now pure Python with no DB access, so threads help
    # with scheduling even under the GIL.
    from concurrent.futures import ThreadPoolExecutor

    def _process_one(args):
        resume_id, ingest = args
        if ingest.get("error"):
            return resume_id, {"status": "ERROR", "error_message": f"Ingestion failed: {ingest['error']}",
                                "quality_score": None, "decision": None, "final_score": None,
                                "candidate_name": None, "extracted_text": "", "file_path": "",
                                "skill_data": None, "engine_scores": [], "reasons": []}
        return resume_id, _run_pipeline_pure(ingest, jd_data)

    import multiprocessing
    n_workers = min(n, multiprocessing.cpu_count() * 2, 16)
    with ThreadPoolExecutor(max_workers=n_workers) as pool:
        pipeline_results = list(pool.map(_process_one, zip(ids, ingestion_results)))

    t1 = time.perf_counter()
    print(f"[Batch] Pipeline done in {t1-t0:.1f}s")

    # Step 3 — write all results to DB sequentially (no lock contention)
    for resume_id, res in pipeline_results:
        db = SessionLocal()
        try:
            _write_result(resume_id, res, db)
        except Exception as e:
            import traceback; traceback.print_exc()
            try:
                resume = db.query(Resume).filter(Resume.resume_id == resume_id).first()
                if resume:
                    resume.status        = "ERROR"
                    resume.error_message = str(e)
                    db.commit()
            except Exception:
                pass
        finally:
            db.close()

    total = time.perf_counter() - t0
    print(f"[Batch] All {n} resumes done in {total:.1f}s  ({total/n:.2f}s each)")
