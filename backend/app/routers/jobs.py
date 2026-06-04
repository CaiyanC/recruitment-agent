from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from sqlmodel import select

from app.db.session import get_session
from app.models import Position
from app.schemas import PositionCreate, PositionUpdate
from app.services.ai_service import ai_service
from app.services.pdf_service import extract_document_text, save_upload_to_temp
from app.utils.json import json_dumps

router = APIRouter()


@router.post("/upload")
async def upload_job_document(file: UploadFile = File(...)) -> dict:
    content = await file.read()
    print(f"[DEBUG upload] filename={file.filename!r}, content_type={file.content_type!r}, content_len={len(content)}")
    try:
        temp_path = save_upload_to_temp(file.filename or "", content)
        extracted_text = extract_document_text(temp_path)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not extracted_text.strip():
        raise HTTPException(status_code=400, detail="未能从岗位文档中提取到文字")

    title = Path(file.filename or "岗位文档").stem
    structured = ai_service.parse_job(extracted_text, title)
    return {
        "filename": file.filename,
        "job_title": structured.get("job_title") or title,
        "job_description": extracted_text,
        "structured_json": structured,
    }


@router.post("")
def create_job(payload: PositionCreate) -> dict:
    structured = ai_service.parse_job(payload.job_description, payload.job_title)
    position = Position(
        job_title=payload.job_title,
        job_description=payload.job_description,
        requirements_text=payload.requirements_text,
        structured_json=json_dumps(structured),
    )
    with get_session() as session:
        session.add(position)
        session.commit()
    return {
        "id": position.id,
        "job_title": position.job_title,
        "job_description": position.job_description,
        "requirements_text": position.requirements_text,
        "structured_json": structured,
        "message": "岗位已保存",
    }


@router.get("")
def list_jobs() -> dict:
    with get_session() as session:
        positions = session.exec(select(Position).order_by(Position.created_at.desc())).all()
    return {
        "items": [
            {
                "id": item.id,
                "job_title": item.job_title,
                "job_description": item.job_description,
                "requirements_text": item.requirements_text,
                "structured_json": item.structured_json,
            }
            for item in positions
        ]
    }


@router.get("/{job_id}")
def get_job(job_id: int) -> dict:
    with get_session() as session:
        position = session.get(Position, job_id)
        if not position:
            raise HTTPException(status_code=404, detail="Job not found")
    return {
        "id": position.id,
        "job_title": position.job_title,
        "job_description": position.job_description,
        "requirements_text": position.requirements_text,
        "structured_json": position.structured_json,
        "created_at": position.created_at,
    }


@router.put("/{job_id}")
def update_job(job_id: int, payload: PositionUpdate) -> dict:
    with get_session() as session:
        position = session.get(Position, job_id)
        if not position:
            raise HTTPException(status_code=404, detail="Job not found")

        if payload.job_title is not None:
            position.job_title = payload.job_title
        if payload.job_description is not None:
            position.job_description = payload.job_description
        if payload.requirements_text is not None:
            position.requirements_text = payload.requirements_text

        if payload.structured_json is not None:
            structured = payload.structured_json
        else:
            structured = ai_service.parse_job(position.job_description, position.job_title)
        position.structured_json = json_dumps(structured)

        session.add(position)
        session.commit()

    return {
        "id": position.id,
        "job_title": position.job_title,
        "job_description": position.job_description,
        "requirements_text": position.requirements_text,
        "structured_json": structured,
    }


@router.delete("/{job_id}")
def delete_job(job_id: int) -> dict:
    with get_session() as session:
        position = session.get(Position, job_id)
        if not position:
            raise HTTPException(status_code=404, detail="Job not found")
        session.delete(position)
        session.commit()
    return {"message": "岗位已删除", "job_id": job_id}
