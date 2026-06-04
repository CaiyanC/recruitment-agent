from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Field, SQLModel


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class PositionBase(SQLModel):
    job_title: str
    job_description: str
    requirements_text: Optional[str] = None
    structured_json: Optional[str] = None


class Position(PositionBase, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class CandidateBase(SQLModel):
    name: Optional[str] = None
    resume_text: str
    resume_json: Optional[str] = None
    source: str = "pdf"
    interview_status: str = "未面试"


class Candidate(CandidateBase, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class ApplicationBase(SQLModel):
    candidate_id: int
    position_id: int
    match_score: int = 0
    match_result_json: Optional[str] = None
    question_json: Optional[str] = None
    report_json: Optional[str] = None
    status: str = "created"
    report_type: str = "resume_screening"


class Application(ApplicationBase, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    created_at: datetime = Field(default_factory=utc_now)


class ChatMessage(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    application_id: int = Field(index=True)
    role: str
    content: str
    created_at: datetime = Field(default_factory=utc_now)


class InterviewMaterial(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    candidate_id: int = Field(index=True)
    position_id: int = Field(index=True)
    filename: str
    file_type: str
    material_type: str = "interview"
    material_group: str = "默认材料组"
    extracted_text: str
    created_at: datetime = Field(default_factory=utc_now)
