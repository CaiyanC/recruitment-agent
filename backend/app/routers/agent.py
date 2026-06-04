import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlmodel import select

from app.db.session import get_session
from app.models import Application, Candidate, ChatMessage, InterviewMaterial, Position
from app.services.scoring import compute_skill_overlap, extract_score_from_report, stabilize_match_result
from app.services.agent_service import SYSTEM_PROMPT, agent_service
from app.services.pdf_service import INTERVIEW_ALLOWED_SUFFIXES, extract_document_text, save_upload_to_temp
from app.utils.json import json_dumps, safe_json_loads

router = APIRouter()

_executor = ThreadPoolExecutor(max_workers=2)


def _sse(data: dict) -> str:
    return f"data: {json_dumps(data)}\n\n"


def _dedupe_repeated_report(text: str) -> str:
    marker = "# 面试后综合分析报告"
    first = text.find(marker)
    if first < 0:
        marker = "面试后综合分析报告"
        first = text.find(marker)
    if first < 0:
        return text
    second = text.find(marker, first + len(marker))
    if second < 0:
        return text
    before = text[:second].rstrip()
    after = text[second:].strip()
    return before if len(after) > len(before) * 0.6 else text


class ChatRequest(BaseModel):
    message: str
    history: list[dict] | None = None
    candidate_id: int | None = None
    position_id: int | None = None
    application_id: int | None = None


@router.post("/chat")
async def agent_chat(payload: ChatRequest) -> dict:
    message = payload.message

    # Build context as a separate system note — never modify the user's message
    context_parts = []
    if payload.candidate_id:
        with get_session() as session:
            candidate = session.get(Candidate, payload.candidate_id)
            if candidate:
                ctx = f"选中候选人：{candidate.name or '未命名'} (ID={candidate.id})"
                if candidate.resume_json:
                    ctx += f"\n简历结构：{candidate.resume_json[:2000]}"
                ctx += f"\n简历原文：{candidate.resume_text[:2000]}"
                context_parts.append(ctx)

    if payload.position_id:
        with get_session() as session:
            position = session.get(Position, payload.position_id)
            if position:
                ctx = f"选中岗位：{position.job_title} (ID={position.id})"
                if position.structured_json:
                    ctx += f"\n岗位结构：{position.structured_json[:2000]}"
                ctx += f"\n岗位描述：{position.job_description[:2000]}"
                context_parts.append(ctx)

    # Build history with context as a system message (not user message)
    history = payload.history
    if context_parts:
        context_msg = {"role": "system", "content": "[参考数据]\n" + "\n\n".join(context_parts) + "\n\n以上是用户当前选中的候选人和岗位数据。用户明确要求分析时才使用工具深度分析，否则正常对话。"}
        if history:
            history = [history[0], context_msg] + history[1:]
        else:
            history = [{"role": "system", "content": SYSTEM_PROMPT}, context_msg]

    result = agent_service.run(message, history)

    saved_application_id = _save_application(result, payload)

    return {
        "content": result["content"],
        "tool_calls": result["tool_calls"],
        "history": result["history"],
        "application_id": saved_application_id,
    }


@router.post("/chat-stream")
def agent_chat_stream(payload: ChatRequest):
    """流式对话：单次 LLM 调用，逐 token 推送。"""

    def generate():
        if not agent_service.client:
            yield _sse({"event": "error", "data": "AI 服务未配置"})
            return

        message = payload.message

        # Build context (same as /chat)
        context_parts = []
        if payload.candidate_id:
            with get_session() as session:
                candidate = session.get(Candidate, payload.candidate_id)
                if candidate:
                    ctx = f"选中候选人：{candidate.name or '未命名'} (ID={candidate.id})"
                    if candidate.resume_json:
                        ctx += f"\n简历结构：{candidate.resume_json[:2000]}"
                    ctx += f"\n简历原文：{candidate.resume_text[:2000]}"
                    context_parts.append(ctx)

        if payload.position_id:
            with get_session() as session:
                position = session.get(Position, payload.position_id)
                if position:
                    ctx = f"选中岗位：{position.job_title} (ID={position.id})"
                    if position.structured_json:
                        ctx += f"\n岗位结构：{position.structured_json[:2000]}"
                    ctx += f"\n岗位描述：{position.job_description[:2000]}"
                    context_parts.append(ctx)

        # Build messages
        messages = [{"role": "system", "content": SYSTEM_PROMPT}]
        if context_parts:
            messages.append({"role": "system", "content": "[参考数据]\n" + "\n\n".join(context_parts) + "\n\n以上是用户当前选中的候选人和岗位数据。用户明确要求分析时才使用工具深度分析，否则正常对话。"})

        # Add conversation history (last 10 turns to avoid context overflow)
        if payload.history:
            for msg in payload.history[-20:]:
                role = msg.get("role", "")
                if role in ("user", "assistant"):
                    messages.append({"role": role, "content": msg.get("content", "")[:2000]})

        messages.append({"role": "user", "content": message})

        try:
            full_text = ""
            response = agent_service.client.chat.completions.create(
                model=agent_service.settings.deepseek_model,
                messages=messages,
                temperature=0.3,
                stream=True,
            )
            for chunk in response:
                delta = chunk.choices[0].delta
                if delta.content:
                    full_text += delta.content
                    yield _sse({"event": "token", "data": delta.content})
            if payload.application_id:
                with get_session() as session:
                    if session.get(Application, payload.application_id):
                        session.add(ChatMessage(application_id=payload.application_id, role="user", content=message))
                        session.add(ChatMessage(application_id=payload.application_id, role="assistant", content=full_text))
                        session.commit()
            yield _sse({"event": "done", "data": {}})
        except Exception as e:
            yield _sse({"event": "error", "data": str(e)})

    return StreamingResponse(generate(), media_type="text/event-stream")


@router.post("/quick-analysis")
def quick_analysis(candidate_id: int, position_id: int) -> dict:
    """快速分析：跳过 Agent Loop，直接并行跑完完整流程。4 次 API 调用 → 2 轮等待。"""
    with get_session() as session:
        candidate = session.get(Candidate, candidate_id)
        position = session.get(Position, position_id)
        if not candidate or not position:
            return {"error": "Candidate or position not found"}

        resume_text = candidate.resume_text
        job_title = position.job_title
        job_description = position.job_description

    # 第 1 步：解析简历 + 岗位（优先用数据库缓存，没有才调 API）
    if candidate.resume_json:
        resume_json = safe_json_loads(candidate.resume_json, None)
    else:
        resume_json = None

    if position.structured_json:
        job_json = safe_json_loads(position.structured_json, None)
    else:
        job_json = None

    # 并行补齐缺失的解析结果
    futures = {}
    if resume_json is None:
        futures['resume'] = _executor.submit(agent_service._parse_resume, resume_text)
    if job_json is None:
        futures['job'] = _executor.submit(agent_service._parse_job, job_title, job_description)

    if 'resume' in futures:
        resume_json = futures['resume'].result()
    if 'job' in futures:
        job_json = futures['job'].result()

    # 第 2 步：匹配分析
    match_result = agent_service._match(resume_json, job_json)

    # 第 3 步：生成面试问题
    questions = agent_service._generate_questions(resume_json, job_json, match_result)

    # 构建报告
    report = agent_service._build_report(
        candidate.name if candidate else None,
        position.job_title if position else "",
        match_result,
        questions,
    )

    # 保存到数据库
    with get_session() as session:
        application = Application(
            candidate_id=candidate_id,
            position_id=position_id,
            match_score=match_result.get("match_score", 0),
            match_result_json=json_dumps(match_result),
            question_json=json_dumps(questions),
            report_json=json_dumps(report),
            status="analyzed",
        )
        session.add(application)
        session.commit()
        app_id = application.id

    return {
        "application_id": app_id,
        "match_score": match_result.get("match_score", 0),
        "match_result": match_result,
        "questions": questions,
        "report": report,
    }


def _save_application(result: dict, payload: ChatRequest) -> int | None:
    for tc in result.get("tool_calls", []):
        if tc["name"] == "save_application":
            args = tc["arguments"]
            with get_session() as session:
                application = Application(
                    candidate_id=args.get("candidate_id", payload.candidate_id or 0),
                    position_id=args.get("position_id", payload.position_id or 0),
                    match_score=args.get("match_score", 0),
                    match_result_json=json_dumps(args.get("match_result_json", {})),
                    question_json=json_dumps(args.get("question_json", [])),
                    report_json=json_dumps(args.get("report_json", {})),
                    status="analyzed",
                )
                session.add(application)
                session.commit()
                return application.id
    return None


@router.post("/upload-resume")
async def upload_resume(file: UploadFile = File(...)) -> dict:
    """上传简历 PDF，解析并创建候选人，返回 candidate_id 给前端。"""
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
    resume_json = agent_service._parse_resume(extracted_text)

    candidate = Candidate(
        name=resume_json.get("name"),
        resume_text=extracted_text,
        resume_json=json_dumps(resume_json),
        source=Path(file.filename or "").suffix.lower().lstrip(".") or "file",
    )
    with get_session() as session:
        session.add(candidate)
        session.commit()

    return {
        "candidate_id": candidate.id,
        "name": candidate.name,
        "resume_json": resume_json,
    }


class UploadResumeTextRequest(BaseModel):
    text: str


@router.post("/upload-resume-text")
async def upload_resume_text(payload: UploadResumeTextRequest) -> dict:
    """粘贴简历文本，解析并创建候选人。"""
    text = payload.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="简历文本不能为空")
    resume_json = agent_service._parse_resume(text)
    candidate = Candidate(
        name=resume_json.get("name"),
        resume_text=text,
        resume_json=json_dumps(resume_json),
        source="text",
    )
    with get_session() as session:
        session.add(candidate)
        session.commit()
    return {
        "candidate_id": candidate.id,
        "name": candidate.name,
        "resume_json": resume_json,
    }


@router.post("/batch-upload-analyze")
async def batch_upload_analyze(position_id: int | None = Form(None), files: list[UploadFile] = File(...)) -> dict:
    if not files:
        raise HTTPException(status_code=400, detail="No files uploaded")

    job_title = None
    job_json = None
    if position_id is not None:
        with get_session() as session:
            position = session.get(Position, position_id)
            if not position:
                raise HTTPException(status_code=404, detail="Position not found")
            job_title = position.job_title
            job_description = position.job_description
            job_json = safe_json_loads(position.structured_json, None)

        if job_json is None:
            job_json = agent_service._parse_job(job_title, job_description)

    results = []
    for file in files:
        content = await file.read()
        try:
            temp_path = save_upload_to_temp(file.filename or "", content)
            extracted_text = extract_document_text(temp_path)
            resume_json = agent_service._parse_resume(extracted_text)

            with get_session() as session:
                candidate = Candidate(
                    name=resume_json.get("name"),
                    resume_text=extracted_text,
                    resume_json=json_dumps(resume_json),
                    source="pdf",
                )
                session.add(candidate)
                session.commit()

            if job_json is None:
                results.append({
                    "filename": file.filename,
                    "candidate_id": candidate.id,
                    "candidate_name": candidate.name,
                    "status": "parsed",
                })
                continue

            match_result = agent_service._match(resume_json, job_json)
            questions = agent_service._generate_questions(resume_json, job_json, match_result)
            report = agent_service._build_report(resume_json.get("name"), job_title or "", match_result, questions)

            with get_session() as session:
                application = Application(
                    candidate_id=candidate.id,
                    position_id=position_id or 0,
                    match_score=match_result.get("match_score", 0),
                    match_result_json=json_dumps(match_result),
                    question_json=json_dumps(questions),
                    report_json=json_dumps(report),
                    status="analyzed",
                )
                session.add(application)
                session.commit()

            results.append({
                "filename": file.filename,
                "candidate_id": candidate.id,
                "candidate_name": candidate.name,
                "application_id": application.id,
                "match_score": application.match_score,
                "recommendation": match_result.get("recommendation", ""),
                "summary": match_result.get("summary", ""),
                "missing_must_have": match_result.get("missing_must_have", []),
                "status": "analyzed",
            })
        except Exception as exc:
            results.append({
                "filename": file.filename,
                "status": "failed",
                "error": str(exc),
            })

    analyzed = [item for item in results if item.get("status") == "analyzed"]
    parsed = [item for item in results if item.get("status") == "parsed"]
    analyzed.sort(key=lambda item: item.get("match_score", 0), reverse=True)
    failed = [item for item in results if item.get("status") == "failed"]
    return {
        "position_id": position_id,
        "position_title": job_title,
        "items": analyzed + parsed + failed,
        "analyzed_count": len(analyzed),
        "parsed_count": len(parsed),
        "failed_count": len(failed),
    }


@router.get("/context")
def get_context(candidate_id: int | None = None, position_id: int | None = None) -> dict:
    """获取当前会话上下文（候选人、岗位信息）。"""
    result: dict = {"candidate": None, "position": None}
    with get_session() as session:
        if candidate_id:
            c = session.get(Candidate, candidate_id)
            if c:
                result["candidate"] = {
                    "id": c.id, "name": c.name, "resume_json": c.resume_json
                }
        if position_id:
            p = session.get(Position, position_id)
            if p:
                result["position"] = {
                    "id": p.id, "job_title": p.job_title, "structured_json": p.structured_json
                }
    return result


@router.post("/quick-analysis-stream")
def quick_analysis_stream(candidate_id: int, position_id: int):
    """流式分析：一次 LLM 调用，逐 token 推送内容。"""

    def generate():
        with get_session() as session:
            candidate = session.get(Candidate, candidate_id)
            position = session.get(Position, position_id)
            if not candidate or not position:
                yield _sse({"event": "error", "data": "Candidate or position not found"})
                return
            c_name = candidate.name
            j_title = position.job_title

        # Get cached parse results or parse fresh
        resume_json = None
        job_json = None
        if candidate.resume_json:
            resume_json = safe_json_loads(candidate.resume_json, None)
        if position.structured_json:
            job_json = safe_json_loads(position.structured_json, None)

        need_parse = resume_json is None or job_json is None
        if need_parse:
            yield _sse({"event": "progress", "message": "正在解析..."})
            futures = {}
            if resume_json is None:
                futures["resume"] = _executor.submit(agent_service._parse_resume, candidate.resume_text)
            if job_json is None:
                futures["job"] = _executor.submit(agent_service._parse_job, j_title, position.job_description)
            if "resume" in futures: resume_json = futures["resume"].result()
            if "job" in futures: job_json = futures["job"].result()

        yield _sse({"event": "start", "message": "开始生成报告..."})

        full_text = ""
        for token in agent_service.stream_full_analysis(resume_json, job_json):
            full_text += token
            yield _sse({"event": "token", "data": token})

        yield _sse({"event": "content_done", "message": "AI 已完成生成，正在保存报告..."})

        raw_score = extract_score_from_report(full_text)
        match_result = stabilize_match_result(
            {"match_score": raw_score, "full_report": full_text},
            compute_skill_overlap(resume_json, job_json),
            apply_skill_caps=False,
        )
        match_score = match_result.get("match_score", 0)

        try:
            with get_session() as session:
                application = Application(
                    candidate_id=candidate_id,
                    position_id=position_id,
                    match_score=match_score,
                    match_result_json=json_dumps(match_result),
                    question_json=json_dumps([]),
                    report_json=json_dumps({"full_report": full_text}),
                    status="analyzed",
                    report_type="resume_screening",
                )
                session.add(application)
                session.flush()
                session.add(ChatMessage(application_id=application.id, role="assistant", content=full_text))
                session.commit()
                saved_id = application.id

            yield _sse({
                "event": "done",
                "data": {
                    "application_id": saved_id,
                    "match_score": match_score,
                },
            })
        except Exception as save_err:
            yield _sse({"event": "error", "data": f"报告保存失败：{save_err}"})
            yield _sse({
                "event": "done",
                "data": {
                    "application_id": None,
                    "match_score": match_score,
                    "full_report": full_text,
                },
            })

    return StreamingResponse(generate(), media_type="text/event-stream")


@router.post("/quick-analysis-compare")
def quick_analysis_compare(candidate_ids: str, position_id: int):
    """流式对比分析：多个候选人 vs 一个岗位。"""

    def generate():
        ids = [int(x.strip()) for x in candidate_ids.split(",") if x.strip()]
        if len(ids) < 2:
            yield _sse({"event": "error", "data": "至少需要 2 个候选人"})
            return

        with get_session() as session:
            position = session.get(Position, position_id)
            if not position:
                yield _sse({"event": "error", "data": "Position not found"})
                return
            candidates = [session.get(Candidate, cid) for cid in ids]
            if any(c is None for c in candidates):
                yield _sse({"event": "error", "data": "Candidate not found"})
                return

        # Parse job if needed
        job_json = None
        if position.structured_json:
            job_json = safe_json_loads(position.structured_json, None)
        if job_json is None:
            yield _sse({"event": "progress", "message": "正在解析岗位..."})
            job_json = agent_service._parse_job(position.job_title, position.job_description)

        # Parse all candidates in parallel
        candidate_data = []
        futures = {}
        for c in candidates:
            rj = None
            if c.resume_json:
                rj = safe_json_loads(c.resume_json, None)
            if rj is None:
                futures[c.id] = _executor.submit(agent_service._parse_resume, c.resume_text)
            candidate_data.append({"id": c.id, "name": c.name, "resume_json": rj})

        if futures:
            yield _sse({"event": "progress", "message": "正在解析简历..."})
            for cd in candidate_data:
                if cd["resume_json"] is None and cd["id"] in futures:
                    cd["resume_json"] = futures[cd["id"]].result()

        yield _sse({"event": "start", "message": "开始生成对比报告..."})

        full_text = ""
        for token in agent_service.stream_comparison(candidate_data, job_json):
            full_text += token
            yield _sse({"event": "token", "data": token})

        yield _sse({
            "event": "done",
            "data": {
                "full_text": full_text,
            },
        })

    return StreamingResponse(generate(), media_type="text/event-stream")


@router.get("/interview-materials")
def list_interview_materials(candidate_id: int, position_id: int) -> dict:
    with get_session() as session:
        materials = session.exec(
            select(InterviewMaterial)
            .where(InterviewMaterial.candidate_id == candidate_id)
            .where(InterviewMaterial.position_id == position_id)
            .order_by(InterviewMaterial.created_at.desc())
        ).all()
    return {
        "items": [
            {
                "id": item.id,
                "candidate_id": item.candidate_id,
                "position_id": item.position_id,
                "filename": item.filename,
                "file_type": item.file_type,
                "material_type": item.material_type,
                "material_group": item.material_group,
                "extracted_text": item.extracted_text,
                "created_at": item.created_at,
            }
            for item in materials
        ]
    }


@router.post("/interview-materials")
async def upload_interview_material(
    candidate_id: int,
    position_id: int,
    file: UploadFile | None = File(None),
    text: str | None = Form(None),
    material_type: str = Form("interview_record"),
    material_group: str = Form("默认材料组"),
) -> dict:
    allowed_material_types = {"interview_record", "assignment_question", "candidate_answer", "other"}
    if material_type not in allowed_material_types:
        raise HTTPException(status_code=400, detail="Invalid material_type")

    extracted_parts = []
    filename = "pasted-interview-material.txt"
    file_type = "text"

    if file:
        content = await file.read()
        try:
            temp_path = save_upload_to_temp(file.filename or "", content, INTERVIEW_ALLOWED_SUFFIXES)
            extracted_parts.append(extract_document_text(temp_path))
            filename = file.filename or filename
            file_type = Path(file.filename or "").suffix.lower().lstrip(".") or "file"
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    if text and text.strip():
        extracted_parts.append(text.strip())

    extracted_text = "\n\n".join(part for part in extracted_parts if part and part.strip()).strip()
    if not extracted_text.strip():
        raise HTTPException(status_code=400, detail="未能从面试材料中提取到文字")

    with get_session() as session:
        if not session.get(Candidate, candidate_id) or not session.get(Position, position_id):
            raise HTTPException(status_code=404, detail="Candidate or position not found")
        material = InterviewMaterial(
            candidate_id=candidate_id,
            position_id=position_id,
            filename=filename,
            file_type=file_type,
            material_type=material_type,
            material_group=material_group.strip() or "默认材料组",
            extracted_text=extracted_text,
        )
        session.add(material)
        session.commit()
    return {
        "id": material.id,
        "filename": material.filename,
        "file_type": material.file_type,
        "material_type": material.material_type,
        "material_group": material.material_group,
        "extracted_text": material.extracted_text,
        "created_at": material.created_at,
    }


@router.delete("/interview-materials/{material_id}")
def delete_interview_material(material_id: int) -> dict:
    with get_session() as session:
        material = session.get(InterviewMaterial, material_id)
        if not material:
            raise HTTPException(status_code=404, detail="Interview material not found")
        session.delete(material)
        session.commit()
    return {"ok": True, "id": material_id}


@router.post("/comprehensive-analysis-stream")
def comprehensive_analysis_stream(candidate_id: int, position_id: int):
    def generate():
        with get_session() as session:
            candidate = session.get(Candidate, candidate_id)
            position = session.get(Position, position_id)
            if not candidate or not position:
                yield _sse({"event": "error", "data": "Candidate or position not found"})
                return
            materials = session.exec(
                select(InterviewMaterial)
                .where(InterviewMaterial.candidate_id == candidate_id)
                .where(InterviewMaterial.position_id == position_id)
                .order_by(InterviewMaterial.created_at)
            ).all()
            if not materials:
                other_materials = session.exec(
                    select(InterviewMaterial)
                    .where(InterviewMaterial.candidate_id == candidate_id)
                    .order_by(InterviewMaterial.created_at.desc())
                ).all()
                if other_materials:
                    other_position_ids = sorted({item.position_id for item in other_materials})
                    yield _sse({
                        "event": "error",
                        "data": f"当前候选人在岗位 {position_id} 下没有面试材料；已找到该候选人其他岗位的材料：{', '.join(map(str, other_position_ids))}。请给当前报告对应岗位上传材料。",
                    })
                else:
                    yield _sse({"event": "error", "data": "当前候选人和岗位下还没有面试材料，请先上传后再生成综合报告。"})
                return
            screening_application = session.exec(
                select(Application)
                .where(Application.candidate_id == candidate_id)
                .where(Application.position_id == position_id)
                .where(Application.report_type == "resume_screening")
                .order_by(Application.created_at.desc())
            ).first()

        resume_json = safe_json_loads(candidate.resume_json, {}) if candidate.resume_json else {}
        job_json = safe_json_loads(position.structured_json, {}) if position.structured_json else {}
        if not job_json:
            yield _sse({"event": "progress", "message": "正在补全岗位结构化信息..."})
            job_json = agent_service._parse_job(position.job_title, position.job_description)

        screening_report = None
        if screening_application:
            screening_match = safe_json_loads(screening_application.match_result_json, {})
            screening_report_json = safe_json_loads(screening_application.report_json, {})
            screening_report = {
                "id": screening_application.id,
                "match_score": screening_application.match_score,
                "match_result": screening_match,
                "full_report": screening_report_json.get("full_report") or screening_match.get("full_report") or "",
            }

        material_payload = [
            {
                "filename": item.filename,
                "file_type": item.file_type,
                "material_type": item.material_type,
                "material_group": item.material_group,
                "text": item.extracted_text,
            }
            for item in materials
        ]

        yield _sse({"event": "start", "message": "正在结合初筛报告和面试材料生成综合分析..."})

        full_text = ""
        for token in agent_service.stream_interview_comprehensive_analysis(
            resume_json,
            job_json,
            screening_report,
            material_payload,
        ):
            full_text += token
            yield _sse({"event": "token", "data": token})

        full_text = _dedupe_repeated_report(full_text)
        yield _sse({"event": "content_done", "message": "AI 已完成生成，正在保存报告..."})
        raw_score = extract_score_from_report(full_text)
        match_result = stabilize_match_result(
            {
                "match_score": raw_score,
                "full_report": full_text,
                "interview_material_count": len(materials),
                "screening_application_id": screening_report.get("id") if screening_report else None,
                "analysis_mode": "interview_comprehensive",
            },
            compute_skill_overlap(resume_json, job_json),
            apply_skill_caps=False,
        )
        match_score = match_result.get("match_score", 0)

        try:
            with get_session() as session:
                candidate_to_update = session.get(Candidate, candidate_id)
                if candidate_to_update:
                    candidate_to_update.interview_status = "已面试"
                    session.add(candidate_to_update)
                application = Application(
                    candidate_id=candidate_id,
                    position_id=position_id,
                    match_score=match_score,
                    match_result_json=json_dumps(match_result),
                    question_json=json_dumps([]),
                    report_json=json_dumps({"full_report": full_text}),
                    status="analyzed",
                    report_type="interview_comprehensive",
                )
                session.add(application)
                session.flush()
                session.add(ChatMessage(application_id=application.id, role="assistant", content=full_text))
                session.commit()
                saved_id = application.id

            yield _sse({
                "event": "done",
                "data": {
                    "application_id": saved_id,
                    "match_score": match_score,
                },
            })
        except Exception as save_err:
            yield _sse({"event": "error", "data": f"报告保存失败：{save_err}"})
            yield _sse({
                "event": "done",
                "data": {
                    "application_id": None,
                    "match_score": match_score,
                    "full_report": full_text,
                },
            })

    return StreamingResponse(generate(), media_type="text/event-stream")


@router.put("/jobs/{job_id}")
def update_job(job_id: int, job_title: str | None = None, job_description: str | None = None) -> dict:
    """更新岗位信息并重新解析。"""
    with get_session() as session:
        position = session.get(Position, job_id)
        if not position:
            return {"error": "Job not found"}

        if job_title:
            position.job_title = job_title
        if job_description:
            position.job_description = job_description

        # Re-parse
        structured = agent_service._parse_job(position.job_title, position.job_description)
        position.structured_json = json_dumps(structured)
        session.commit()

    return {"id": position.id, "job_title": position.job_title, "structured_json": structured}


class TitleRequest(BaseModel):
    messages: list[dict]


@router.post("/generate-title")
def generate_title(payload: TitleRequest) -> dict:
    """用 AI 为对话生成简短标题（≤15字）。"""
    # Take first few user and assistant messages
    sample = []
    for m in payload.messages[:8]:
        role = m.get("role", "")
        content = (m.get("content", "") or "")[:200]
        if role in ("user", "assistant") and content.strip():
            sample.append({"role": role, "content": content})

    if not sample:
        return {"title": "空会话"}

    prompt = f"""为以下对话生成一个简短标题（不超过15个字），概括对话的核心主题。只输出标题文本，不要引号、不要解释。

对话内容：
{json.dumps(sample, ensure_ascii=False)}"""

    try:
        resp = agent_service._call_llm([
            {"role": "system", "content": "你是对话摘要专家。只输出简短标题，不超过15字，不加引号。"},
            {"role": "user", "content": prompt},
        ])
        title = (resp.get("content") or "").strip().strip('"').strip("'").strip("。").strip("，")
        # Fallback if title is too long or empty
        if not title or len(title) > 30:
            title = title[:25] + "..."
    except Exception:
        title = "未命名会话"

    return {"title": title}
