from fastapi import APIRouter, HTTPException
from sqlmodel import select

from app.db.session import get_session
from app.models import Application, Candidate, Position
from app.schemas import AnalyzeResponse, MatchRequest
from app.services.ai_service import ai_service
from app.utils.json import json_dumps, safe_json_loads

router = APIRouter()


@router.post("", response_model=AnalyzeResponse)
def analyze(payload: MatchRequest) -> dict:
    with get_session() as session:
        candidate = session.get(Candidate, payload.candidate_id)
        position = session.get(Position, payload.position_id)
        if not candidate or not position:
            raise HTTPException(status_code=404, detail="Candidate or position not found")

        resume_json = safe_json_loads(candidate.resume_json, {})
        job_json = safe_json_loads(position.structured_json, {})
        match_result = ai_service.match(resume_json, job_json)
        questions = ai_service.generate_questions(resume_json, job_json, match_result)
        report = ai_service.build_report(candidate.name, position.job_title, match_result, questions)

        application = Application(
            candidate_id=candidate.id,
            position_id=position.id,
            match_score=match_result.get("match_score", 0),
            match_result_json=json_dumps(match_result),
            question_json=json_dumps(questions),
            report_json=json_dumps(report),
            status="analyzed",
        )
        session.add(application)
        session.commit()
        session.refresh(application)

    return {
        "application_id": application.id,
        "match_score": application.match_score,
        "match_result": match_result,
        "questions": questions,
        "report": report,
    }


@router.post("/recommend-job")
def recommend_job(payload: MatchRequest) -> dict:
    with get_session() as session:
        candidate = session.get(Candidate, payload.candidate_id)
        if not candidate:
            raise HTTPException(status_code=404, detail="Candidate not found")

        jobs = session.exec(select(Position).order_by(Position.created_at.desc())).all()
        if not jobs:
            raise HTTPException(status_code=404, detail="No jobs found")

        resume_json = safe_json_loads(candidate.resume_json, {})
        job_scores = []
        for job in jobs:
            job_json = safe_json_loads(job.structured_json, {})
            result = ai_service.match(resume_json, job_json)
            job_scores.append(
                {
                    "job_id": job.id,
                    "job_title": job.job_title,
                    "match_score": result.get("match_score", 0),
                    "summary": result.get("summary", ""),
                    "recommendation": result.get("recommendation", ""),
                }
            )

        job_scores.sort(key=lambda item: item["match_score"], reverse=True)
        best = job_scores[0]
        return {
            "candidate_id": candidate.id,
            "candidate_name": candidate.name,
            "best_job": best,
            "job_scores": job_scores,
        }


@router.get("")
def list_applications() -> dict:
    with get_session() as session:
        items = session.exec(select(Application).order_by(Application.created_at.desc())).all()
    return {
        "items": [
            {
                "id": item.id,
                "candidate_id": item.candidate_id,
                "position_id": item.position_id,
                "match_score": item.match_score,
                "status": item.status,
                "created_at": item.created_at,
            }
            for item in items
        ]
    }
