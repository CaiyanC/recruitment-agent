from fastapi import APIRouter, File, HTTPException, UploadFile

from app.db.session import get_session
from app.models import Candidate
from app.schemas import ResumeUploadResponse
from app.services.ai_service import ai_service
from pathlib import Path

from app.services.pdf_service import extract_document_text, save_upload_to_temp
from app.utils.json import json_dumps

router = APIRouter()


@router.post("/upload", response_model=ResumeUploadResponse)
async def upload_resume(file: UploadFile = File(...)) -> dict:
    content = await file.read()
    try:
        temp_path = save_upload_to_temp(file.filename or "", content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        extracted_text = extract_document_text(temp_path)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not extracted_text.strip():
        raise HTTPException(status_code=400, detail="未能从简历文件中提取到文字")
    resume_json = ai_service.parse_resume(extracted_text)
    candidate = Candidate(
        name=resume_json.get("name"),
        resume_text=extracted_text,
        resume_json=json_dumps(resume_json),
        source=Path(file.filename or "").suffix.lower().lstrip(".") or "file",
    )
    with get_session() as session:
        session.add(candidate)
        session.commit()
        session.refresh(candidate)
    return {
        "candidate_id": candidate.id,
        "name": candidate.name,
        "extracted_text": extracted_text,
        "resume_json": resume_json,
    }
