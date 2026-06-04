import csv
import io

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from docx import Document
from sqlmodel import select

from app.db.session import get_session
from app.models import Application, Candidate, ChatMessage, Position
from app.utils.json import safe_json_loads

router = APIRouter()


@router.get("")
def list_applications() -> dict:
    with get_session() as session:
        items = session.exec(select(Application).order_by(Application.created_at.desc())).all()
        candidate_map = {item.id: item for item in session.exec(select(Candidate)).all()}
        position_map = {item.id: item for item in session.exec(select(Position)).all()}

    return {
        "items": [
            {
                "id": item.id,
                "candidate_id": item.candidate_id,
                "candidate_name": candidate_map.get(item.candidate_id).name if candidate_map.get(item.candidate_id) else None,
                "position_id": item.position_id,
                "position_title": position_map.get(item.position_id).job_title if position_map.get(item.position_id) else None,
                "match_score": item.match_score,
                "status": item.status,
                "report_type": item.report_type,
                "created_at": item.created_at,
            }
            for item in items
        ]
    }


@router.get("/{application_id}")
def get_application(application_id: int) -> dict:
    with get_session() as session:
        item = session.get(Application, application_id)
        if not item:
            raise HTTPException(status_code=404, detail="Application not found")
        candidate = session.get(Candidate, item.candidate_id)
        position = session.get(Position, item.position_id)
        chat_messages = session.exec(
            select(ChatMessage).where(ChatMessage.application_id == application_id).order_by(ChatMessage.created_at)
        ).all()
    return {
        "id": item.id,
        "candidate_id": item.candidate_id,
        "candidate_name": candidate.name if candidate else None,
        "position_id": item.position_id,
        "position_title": position.job_title if position else None,
        "match_score": item.match_score,
        "match_result_json": item.match_result_json,
        "question_json": item.question_json,
        "report_json": item.report_json,
        "chat_messages": [
            {
                "id": msg.id,
                "role": msg.role,
                "content": msg.content,
                "created_at": msg.created_at,
            }
            for msg in chat_messages
        ],
        "status": item.status,
        "report_type": item.report_type,
        "created_at": item.created_at,
    }


@router.delete("/{application_id}")
def delete_application(application_id: int) -> dict:
    with get_session() as session:
        item = session.get(Application, application_id)
        if not item:
            raise HTTPException(status_code=404, detail="Application not found")
        chat_messages = session.exec(select(ChatMessage).where(ChatMessage.application_id == application_id)).all()
        for message in chat_messages:
            session.delete(message)
        session.delete(item)
        session.commit()
    return {"ok": True, "id": application_id}


@router.get("/{application_id}/export")
def export_application(application_id: int, format: str = "markdown"):
    with get_session() as session:
        item = session.get(Application, application_id)
        if not item:
            raise HTTPException(status_code=404, detail="Application not found")
        candidate = session.get(Candidate, item.candidate_id)
        position = session.get(Position, item.position_id)

    match_result = safe_json_loads(item.match_result_json, {})
    questions = safe_json_loads(item.question_json, [])
    report = safe_json_loads(item.report_json, {})
    candidate_name = candidate.name if candidate else f"Candidate {item.candidate_id}"
    position_title = position.job_title if position else f"Position {item.position_id}"

    if format.lower() == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["candidate", "position", "match_score", "recommendation", "summary"])
        writer.writerow([
            candidate_name,
            position_title,
            item.match_score,
            match_result.get("recommendation") or report.get("recommendation") or "",
            match_result.get("summary") or report.get("summary") or "",
        ])
        for idx, question in enumerate(questions if isinstance(questions, list) else [], start=1):
            writer.writerow([f"question_{idx}", question.get("question", ""), question.get("focus", ""), question.get("reason", ""), question.get("reference_answer", "")])
        return Response(
            content=buffer.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="application-{application_id}.csv"'},
        )

    markdown = _build_markdown(candidate_name, position_title, item.match_score, match_result, questions, report)
    if format.lower() == "docx":
        document = Document()
        document.add_heading(f"{candidate_name} - {position_title}", level=1)
        for line in markdown.splitlines():
            if line.startswith("## "):
                document.add_heading(line[3:], level=2)
            elif line.startswith("# "):
                continue
            elif line.startswith("- "):
                document.add_paragraph(line[2:], style="List Bullet")
            elif line.strip():
                document.add_paragraph(line)
        output = io.BytesIO()
        document.save(output)
        return Response(
            content=output.getvalue(),
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": f'attachment; filename="application-{application_id}.docx"'},
        )

    return Response(
        content=markdown,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="application-{application_id}.md"'},
    )


def _build_markdown(candidate_name: str, position_title: str, score: int, match_result: dict, questions, report: dict) -> str:
    if isinstance(report, dict) and report.get("full_report"):
        return f"# {candidate_name} - {position_title}\n\n{report['full_report']}\n"

    lines = [
        f"# {candidate_name} - {position_title}",
        "",
        f"匹配分数：{score}/100",
        f"推荐结论：{match_result.get('recommendation') or report.get('recommendation') or ''}",
        "",
        "## 总结",
        match_result.get("summary") or report.get("summary") or "",
        "",
        "## 优势",
    ]
    lines += [f"- {item}" for item in match_result.get("strengths", [])]
    lines += ["", "## 缺口"]
    lines += [f"- {item}" for item in match_result.get("gaps", [])]
    lines += ["", "## 风险"]
    lines += [f"- {item}" for item in match_result.get("risks", [])]
    lines += ["", "## 面试问题"]
    for idx, question in enumerate(questions if isinstance(questions, list) else [], start=1):
        lines.append(f"{idx}. {question.get('question', '')}")
        if question.get("reason"):
            lines.append(f"   - 理由：{question['reason']}")
        if question.get("reference_answer"):
            lines.append(f"   - 参考答案：{question['reference_answer']}")
    return "\n".join(lines).strip() + "\n"
