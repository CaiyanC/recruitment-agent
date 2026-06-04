from __future__ import annotations

import json
from typing import Any

from openai import OpenAI

from app.core.config import get_settings
from app.services.scoring import compute_skill_overlap, stabilize_match_result


class AIService:
    def __init__(self) -> None:
        self.settings = get_settings()
        self.client = None
        if self.settings.deepseek_api_key:
            self.client = OpenAI(
                api_key=self.settings.deepseek_api_key,
                base_url=self.settings.deepseek_base_url,
            )

    def _call_llm(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        if not self.client:
            return {}

        response = self.client.chat.completions.create(
            model=self.settings.deepseek_model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.2,
            response_format={"type": "json_object"},
        )
        content = response.choices[0].message.content or "{}"
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            return {"raw": content}

    def parse_resume(self, text: str) -> dict[str, Any]:
        result = self._call_llm(
            "你是招聘系统中的简历解析器。请只输出严格 JSON，不要输出 Markdown。",
            f"请从以下简历文本中抽取结构化信息，返回 JSON，字段包含 name, contact(phone,email), education, work_experience, skills, projects, highlights, risks。简历文本如下：\n\n{text}",
        )
        if result:
            return result
        return {
            "name": "",
            "contact": {"phone": "", "email": ""},
            "education": [],
            "work_experience": [],
            "skills": [],
            "projects": [],
            "highlights": [],
            "risks": [],
        }

    def parse_job(self, text: str, title: str) -> dict[str, Any]:
        result = self._call_llm(
            "你是招聘系统中的岗位解析器。请只输出严格 JSON，不要输出 Markdown。",
            f"岗位名称：{title}\n岗位描述：{text}\n\n请返回 JSON，字段包含 job_title, must_have_skills, nice_to_have_skills, experience_requirement, education_requirement, responsibilities, keywords, risks。",
        )
        if result:
            return result
        return {
            "job_title": title,
            "must_have_skills": [],
            "nice_to_have_skills": [],
            "experience_requirement": "",
            "education_requirement": "",
            "responsibilities": [],
            "keywords": [],
            "risks": [],
        }

    def match(self, resume_json: dict[str, Any], job_json: dict[str, Any]) -> dict[str, Any]:
        overlap = compute_skill_overlap(resume_json, job_json)
        result = self._call_llm(
            "你是招聘系统中的匹配分析器。请只输出严格 JSON，不要输出 Markdown。",
            f"请基于简历 JSON 和岗位 JSON 做匹配分析。返回 JSON，字段包含 match_score(0-100), summary, strengths, gaps, risks, recommendation。\n\n简历 JSON：{json.dumps(resume_json, ensure_ascii=False)}\n\n岗位 JSON：{json.dumps(job_json, ensure_ascii=False)}",
        )
        if result:
            return stabilize_match_result(result, overlap)
        return stabilize_match_result({
            "match_score": 75,
            "summary": "具备较强的 Python、AI 应用和工程化能力，与岗位方向匹配度较高。",
            "strengths": ["Python / FastAPI 经验", "RAG / 向量检索经验", "全栈协作能力"],
            "gaps": ["大规模生产系统经验可继续补充"],
            "risks": ["需要进一步验证真实业务落地经验"],
            "recommendation": "推荐进入下一轮",
        }, overlap)

    def generate_questions(self, resume_json: dict[str, Any], job_json: dict[str, Any], match_result: dict[str, Any]) -> list[dict[str, str]]:
        data = self._call_llm(
            "你是招聘系统中的面试问题生成器。请只输出严格 JSON 数组，不要输出 Markdown。",
            f"请基于简历 JSON、岗位 JSON 和匹配结果，生成 5 个面试问题。每个问题对象包含 question, reason, reference_answer, focus。\n\n简历 JSON：{json.dumps(resume_json, ensure_ascii=False)}\n\n岗位 JSON：{json.dumps(job_json, ensure_ascii=False)}\n\n匹配结果：{json.dumps(match_result, ensure_ascii=False)}",
        )
        if isinstance(data, list):
            return data
        if isinstance(data, dict) and data.get("questions"):
            return data.get("questions", [])
        return [
            {
                "question": "请介绍一个你主导的 AI 应用项目，并说明你负责的核心模块。",
                "reason": "验证候选人的项目主导能力和工程落地经验。",
                "reference_answer": "应结合具体项目，说明技术栈、负责模块、遇到的问题和解决方案。",
                "focus": "项目经验",
            }
        ] * 5

    def build_report(self, candidate_name: str | None, job_title: str, match_result: dict[str, Any], questions: list[dict[str, str]]) -> dict[str, Any]:
        return {
            "candidate_name": candidate_name,
            "job_title": job_title,
            "summary": match_result.get("summary"),
            "match_score": match_result.get("match_score", 0),
            "recommendation": match_result.get("recommendation"),
            "questions": questions,
        }


ai_service = AIService()
