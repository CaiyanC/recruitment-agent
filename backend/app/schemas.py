from __future__ import annotations

from typing import Any, List, Optional

from pydantic import BaseModel, Field


class PositionCreate(BaseModel):
    job_title: str
    job_description: str
    requirements_text: Optional[str] = None


class PositionUpdate(BaseModel):
    job_title: Optional[str] = None
    job_description: Optional[str] = None
    requirements_text: Optional[str] = None
    structured_json: Optional[dict[str, Any]] = None


class CandidateUpdate(BaseModel):
    name: Optional[str] = None
    resume_text: Optional[str] = None
    resume_json: Optional[dict[str, Any]] = None
    interview_status: Optional[str] = None


class ResumeUploadResponse(BaseModel):
    candidate_id: int
    name: Optional[str] = None
    extracted_text: str
    resume_json: dict[str, Any]


class PositionResponse(BaseModel):
    id: int
    job_title: str
    job_description: str
    requirements_text: Optional[str] = None
    structured_json: dict[str, Any]


class CandidateResponse(BaseModel):
    id: int
    name: Optional[str] = None
    resume_text: str
    resume_json: dict[str, Any]
    source: str


class MatchRequest(BaseModel):
    candidate_id: int
    position_id: int


class QuestionItem(BaseModel):
    question: str
    reason: str
    reference_answer: str
    focus: str


class AnalyzeResponse(BaseModel):
    application_id: int
    match_score: int
    match_result: dict[str, Any]
    questions: List[QuestionItem]
    report: dict[str, Any]
