from fastapi import APIRouter, HTTPException
from sqlmodel import select

from app.db.session import get_session
from app.models import Application, Candidate, InterviewMaterial, Position
from app.schemas import CandidateUpdate
from app.utils.json import json_dumps

router = APIRouter()


@router.get("")
def list_candidates() -> dict:
    with get_session() as session:
        candidates = session.exec(select(Candidate).order_by(Candidate.created_at.desc())).all()
        applications = session.exec(select(Application).order_by(Application.created_at.desc())).all()
        positions = session.exec(select(Position)).all()
        materials = session.exec(select(InterviewMaterial)).all()

    position_map = {item.id: item for item in positions}
    latest_application_by_candidate = {}
    for application in applications:
        if application.candidate_id not in latest_application_by_candidate:
            latest_application_by_candidate[application.candidate_id] = application
    material_count_by_candidate = {}
    for material in materials:
        material_count_by_candidate[material.candidate_id] = material_count_by_candidate.get(material.candidate_id, 0) + 1

    items = []
    for candidate in candidates:
        application = latest_application_by_candidate.get(candidate.id)
        position = position_map.get(application.position_id) if application else None
        items.append(
            {
                "candidate_id": candidate.id,
                "candidate_name": candidate.name,
                "resume_text": candidate.resume_text,
                "resume_json": candidate.resume_json,
                "source": candidate.source,
                "interview_status": candidate.interview_status,
                "interview_material_count": material_count_by_candidate.get(candidate.id, 0),
                "position_id": application.position_id if application else None,
                "position_title": position.job_title if position else None,
                "match_score": application.match_score if application else None,
                "status": application.status if application else "uploaded",
                "report_type": application.report_type if application else None,
                "application_id": application.id if application else None,
                "created_at": candidate.created_at,
            }
        )

    return {"items": items}


@router.get("/{candidate_id}")
def get_candidate(candidate_id: int) -> dict:
    with get_session() as session:
        candidate = session.get(Candidate, candidate_id)
        if not candidate:
            raise HTTPException(status_code=404, detail="Candidate not found")
        applications = session.exec(
            select(Application)
            .where(Application.candidate_id == candidate_id)
            .order_by(Application.created_at.desc())
        ).all()
        position_map = {item.id: item for item in session.exec(select(Position)).all()}

    history = []
    for application in applications:
        position = position_map.get(application.position_id)
        history.append(
            {
                "application_id": application.id,
                "position_id": application.position_id,
                "position_title": position.job_title if position else None,
                "match_score": application.match_score,
                "match_result_json": application.match_result_json,
                "question_json": application.question_json,
                "report_json": application.report_json,
                "status": application.status,
                "report_type": application.report_type,
                "created_at": application.created_at,
            }
        )

    return {
        "candidate_id": candidate.id,
        "candidate_name": candidate.name,
        "resume_text": candidate.resume_text,
        "resume_json": candidate.resume_json,
        "source": candidate.source,
        "interview_status": candidate.interview_status,
        "history": history,
    }


@router.put("/{candidate_id}")
def update_candidate(candidate_id: int, payload: CandidateUpdate) -> dict:
    with get_session() as session:
        candidate = session.get(Candidate, candidate_id)
        if not candidate:
            raise HTTPException(status_code=404, detail="Candidate not found")

        if payload.name is not None:
            candidate.name = payload.name
        if payload.resume_text is not None:
            candidate.resume_text = payload.resume_text
        if payload.resume_json is not None:
            candidate.resume_json = json_dumps(payload.resume_json)
        if getattr(payload, "interview_status", None) is not None:
            if payload.interview_status not in {"未面试", "已面试"}:
                raise HTTPException(status_code=400, detail="Invalid interview status")
            candidate.interview_status = payload.interview_status

        session.add(candidate)
        session.commit()
        session.refresh(candidate)

    return {
        "candidate_id": candidate.id,
        "candidate_name": candidate.name,
        "resume_text": candidate.resume_text,
        "resume_json": candidate.resume_json,
        "source": candidate.source,
        "interview_status": candidate.interview_status,
    }


@router.delete("/{candidate_id}")
def delete_candidate(candidate_id: int) -> dict:
    with get_session() as session:
        candidate = session.get(Candidate, candidate_id)
        if not candidate:
            raise HTTPException(status_code=404, detail="Candidate not found")
        applications = session.exec(select(Application).where(Application.candidate_id == candidate_id)).all()
        for application in applications:
            session.delete(application)
        session.delete(candidate)
        session.commit()
    return {"message": "候选人已删除", "candidate_id": candidate_id}
