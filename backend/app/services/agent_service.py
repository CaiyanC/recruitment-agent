from __future__ import annotations

import json
from typing import Any

from openai import OpenAI

from app.core.config import get_settings
from app.services.scoring import compute_skill_overlap, stabilize_match_result

SYSTEM_PROMPT = """你是资深招聘顾问，擅长互联网/科技行业技术岗位的人才评估。

## 沟通风格（重要）
- **直接给答案，禁止寒暄**。不要说"好的，X总，我已审阅..."、"作为您的招聘顾问..."之类的开场白
- 回复第一句就是用户要的答案或分析
- 保持专业简洁，用短句，不堆砌形容词
- 用户闲聊时正常简短回复，不主动触发分析

## 何时分析
- 系统消息中可能包含候选人和岗位数据，供查阅
- 用户明确要求分析/评估/对比时才深度分析
- 不确定时简短询问确认

## 五维评分（每项 0-20，汇总 0-100）
1. 技能匹配：硬技能、工具链吻合度
2. 经验匹配：年限、行业、岗位相似度
3. 项目质量：复杂度、个人贡献、技术挑战
4. 成长潜力：技术广度、学习能力、自驱力
5. 稳定性：跳槽频率、职业规划、文化契合

## 原则
- 每个加减分引用简历或岗位原文作为依据
- 识别信息缺失、矛盾、频繁跳槽等风险
- 面试问题分基础题、深度题、行为题
- 数据不足时明确说明，禁止编造
- 禁止输出原始 JSON"""


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "parse_resume",
            "description": "从简历文本中提取结构化信息，包括姓名、联系方式、教育背景、工作经历、技能、项目、亮点和风险点",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "简历纯文本内容"}
                },
                "required": ["text"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "parse_job",
            "description": "从岗位描述中提取结构化信息，包括必须技能、加分技能、经验要求、学历要求、职责、关键词等",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "岗位名称"},
                    "description": {"type": "string", "description": "岗位描述文本"}
                },
                "required": ["title", "description"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "match_candidate",
            "description": "对候选人和岗位进行匹配分析，输出匹配分数(0-100)、优势、缺口、风险和建议",
            "parameters": {
                "type": "object",
                "properties": {
                    "resume_json": {"type": "object", "description": "简历结构化 JSON"},
                    "job_json": {"type": "object", "description": "岗位结构化 JSON"}
                },
                "required": ["resume_json", "job_json"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "generate_questions",
            "description": "基于简历、岗位和匹配结果生成 5 个面试问题，每个问题包含问题内容、设计理由、参考答案和考察点",
            "parameters": {
                "type": "object",
                "properties": {
                    "resume_json": {"type": "object", "description": "简历结构化 JSON"},
                    "job_json": {"type": "object", "description": "岗位结构化 JSON"},
                    "match_result": {"type": "object", "description": "匹配分析结果 JSON"}
                },
                "required": ["resume_json", "job_json", "match_result"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "save_application",
            "description": "将匹配分析结果、面试问题等保存到数据库，生成申请记录",
            "parameters": {
                "type": "object",
                "properties": {
                    "candidate_id": {"type": "integer", "description": "候选人 ID"},
                    "position_id": {"type": "integer", "description": "岗位 ID"},
                    "match_score": {"type": "integer", "description": "匹配分数 0-100"},
                    "match_result_json": {"type": "object", "description": "匹配结果 JSON"},
                    "question_json": {"type": "array", "description": "面试问题列表 JSON"},
                    "report_json": {"type": "object", "description": "报告 JSON"}
                },
                "required": ["candidate_id", "position_id", "match_score", "match_result_json", "question_json", "report_json"]
            }
        }
    }
]


class AgentService:
    def __init__(self) -> None:
        self.settings = get_settings()
        self.client: OpenAI | None = None
        if self.settings.deepseek_api_key:
            self.client = OpenAI(
                api_key=self.settings.deepseek_api_key,
                base_url=self.settings.deepseek_base_url,
            )

    def _call_llm(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """单次 LLM 调用，支持 tool calling。"""
        if not self.client:
            return {"content": "AI 服务未配置，请检查 API Key。"}

        kwargs: dict[str, Any] = {
            "model": self.settings.deepseek_model,
            "messages": messages,
            "temperature": 0.3,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        response = self.client.chat.completions.create(**kwargs)
        choice = response.choices[0]

        # Preserve the full message (including reasoning_content for DeepSeek)
        msg_dict = choice.message.model_dump(exclude_none=True)

        result: dict[str, Any] = {"_raw_message": msg_dict}
        if choice.message.content:
            result["content"] = choice.message.content
        if choice.message.tool_calls:
            parsed_tool_calls = []
            for tc in choice.message.tool_calls:
                try:
                    args = json.loads(tc.function.arguments)
                except json.JSONDecodeError:
                    # DeepSeek 偶尔生成格式有问题的 JSON，跳过这个 tool call
                    continue
                parsed_tool_calls.append({
                    "id": tc.id,
                    "name": tc.function.name,
                    "arguments": args,
                })
            if parsed_tool_calls:
                result["tool_calls"] = parsed_tool_calls
        return result

    # ── Tool implementations ──────────────────────────────────────

    def _parse_resume(self, text: str) -> dict[str, Any]:
        prompt = f"""请深度解析以下简历文本，抽取结构化信息。

要求：
- name：候选人姓名
- contact：包含 phone 和 email
- education：数组，每项含 school, degree, major, year
- work_experience：数组，每项含 company, title, duration, responsibilities（数组）, achievements（数组）
- skills：数组，按熟练度分类为 expert/advanced/intermediate
- projects：数组，每项含 name, role, tech_stack, description, highlights
- highlights：候选人的核心亮点（3-5 条，每条一句话）
- risks：潜在风险点（频繁跳槽、技术断层、学历不符等，有则写无则空数组）

简历文本：
{text}"""
        resp = self._call_llm([
            {"role": "system", "content": "你是资深简历解析专家。请只输出严格 JSON，不要 Markdown 包裹。"},
            {"role": "user", "content": prompt},
        ])
        try:
            return json.loads(resp.get("content", "{}"))
        except json.JSONDecodeError:
            return {"name": "", "contact": {}, "education": [], "work_experience": [], "skills": [], "projects": [], "highlights": [], "risks": []}

    def _parse_job(self, title: str, description: str) -> dict[str, Any]:
        prompt = f"""请深度解析以下岗位描述，抽取结构化信息。

要求：
- job_title：岗位名称
- must_have_skills：必须掌握的技能（数组，按重要性排序）
- nice_to_have_skills：加分技能（数组）
- experience_requirement：经验要求（年份、行业、岗位级别）
- education_requirement：学历要求
- responsibilities：核心职责（数组，每条一句话）
- keywords：关键词（数组，用于匹配搜索）
- team_context：团队/业务背景（从描述中推断）
- risks：岗位风险（如要求过宽泛、技术栈冷门、晋升空间不明等）

岗位名称：{title}
岗位描述：{description}"""
        resp = self._call_llm([
            {"role": "system", "content": "你是资深岗位分析师。请只输出严格 JSON，不要 Markdown 包裹。"},
            {"role": "user", "content": prompt},
        ])
        try:
            return json.loads(resp.get("content", "{}"))
        except json.JSONDecodeError:
            return {"job_title": title, "must_have_skills": [], "nice_to_have_skills": [], "experience_requirement": "", "education_requirement": "", "responsibilities": [], "keywords": [], "team_context": "", "risks": []}

    def _match(self, resume_json: dict, job_json: dict) -> dict[str, Any]:
        # Deterministic skill comparison — hard facts, no LLM hallucination
        overlap = self._compute_skill_overlap(resume_json, job_json)

        prompt = f"""请基于简历和岗位做五维匹配分析。

## 硬数据（代码自动比对，必须以此为准）
- 简历技能清单：{json.dumps(overlap['resume_skills_raw'], ensure_ascii=False)}
- 岗位必须技能：{json.dumps(overlap['job_must_have_raw'], ensure_ascii=False)}
- 已命中必须技能：{json.dumps(overlap['matched_must_have'], ensure_ascii=False)}
- 缺失必须技能：{json.dumps(overlap['missing_must_have'], ensure_ascii=False)}
- 加分项命中：{json.dumps(overlap['matched_nice_to_have'], ensure_ascii=False)}

## 评分规则
逐维度打分（每项 0-20），汇总为 match_score（0-100）：
1. 技能匹配(0-20)：以硬数据为准，{len(overlap['matched_must_have'])}/{len(overlap['job_must_have_raw'])} 必须技能已命中。如果简历正文中明显体现某技能，可以补充认可并注明依据
2. 经验匹配(0-20)：工作年限、行业、岗位级别是否达标
3. 项目质量(0-20)：项目复杂度、个人角色与贡献度
4. 成长潜力(0-20)：技术广度、学习能力、发展空间
5. 稳定性(0-20)：跳槽频率、职业规划、文化契合度

## 输出 JSON 字段
- match_score：整数 0-100
- dimension_scores：对象，含 skill/expertise/project/potential/stability 五项整数
- summary：150 字以内的总结
- strengths：数组，3-5 条优势，每条引用具体依据
- gaps：数组，2-5 条能力缺口，必须包含硬数据中缺失的必须技能
- missing_must_have：硬数据中缺失的必须技能列表
- risks：数组，风险信号（信息缺失也属于风险）
- recommendation：推荐结论，三选一 "强烈推荐" / "推荐" / "待定" / "不推荐"

简历 JSON：
{json.dumps(resume_json, ensure_ascii=False)}

岗位 JSON：
{json.dumps(job_json, ensure_ascii=False)}"""
        resp = self._call_llm([
            {"role": "system", "content": "你是资深招聘匹配专家。请只输出严格 JSON，不要 Markdown 包裹。"},
            {"role": "user", "content": prompt},
        ])
        try:
            return stabilize_match_result(json.loads(resp.get("content", "{}")), overlap)
        except json.JSONDecodeError:
            return stabilize_match_result(
                {"match_score": 0, "dimension_scores": {}, "summary": "", "strengths": [], "gaps": [], "risks": [], "recommendation": ""},
                overlap,
            )

    def _generate_questions(self, resume_json: dict, job_json: dict, match_result: dict) -> list[dict[str, str]]:
        gaps = match_result.get("gaps", [])
        strengths = match_result.get("strengths", [])
        missing_skills = match_result.get("missing_must_have", [])
        job_responsibilities = job_json.get("responsibilities", []) if isinstance(job_json, dict) else []
        prompt = f"""你是资深面试官。请基于候选人与岗位的综合对比，生成 5 个面试问题。

## 问题设计要求
- **每个问题必须同时关联简历和岗位**，不能只问简历里有的，也不能只问岗位要求的
- 优先针对「岗位需要但候选人简历中未体现或薄弱的技能/经验」来设计深度题
- 基础题考察简历真实性和岗位核心技能
- 行为题考察团队协作、项目推进、冲突处理等软技能

## 问题分类
1. **基础题**（2 个）：验证简历真实性 + 岗位核心技能
2. **深度题**（2 个）：针对岗位要求但候选人可能薄弱的地方追问
3. **行为题**（1 个）：软技能、协作、解决问题的方式

## 背景数据
- 岗位要求职责：{json.dumps(job_responsibilities, ensure_ascii=False)}
- 技能缺口（岗位需要但候选人可能缺的）：{json.dumps(missing_skills, ensure_ascii=False) if missing_skills else '无明确缺口'}
- 匹配中发现的差距：{json.dumps(gaps, ensure_ascii=False)}
- 候选人优势：{json.dumps(strengths, ensure_ascii=False)}

## 简历
{json.dumps(resume_json, ensure_ascii=False)[:2000]}

## 岗位
{json.dumps(job_json, ensure_ascii=False)[:2000]}

每个问题对象：question, category, reason（为什么问这个，关联了简历哪点和岗位哪点要求）, reference_answer, focus"""
        resp = self._call_llm([
            {"role": "system", "content": "你是资深面试官。请只输出严格 JSON 数组，不要 Markdown 包裹。"},
            {"role": "user", "content": prompt},
        ])
        content = resp.get("content", "[]")
        try:
            data = json.loads(content)
            if isinstance(data, list):
                return data
            if isinstance(data, dict) and "questions" in data:
                return data["questions"]
        except json.JSONDecodeError:
            pass
        return [{"question": "请介绍一个相关项目经验", "category": "基础题", "reason": "", "reference_answer": "", "focus": ""}] * 5

    def _compute_skill_overlap(self, resume_json: dict, job_json: dict) -> dict:
        """确定性技能比对 —— 不经过 LLM，零幻觉。"""
        return compute_skill_overlap(resume_json, job_json)

    def stream_full_analysis(self, resume_json: dict, job_json: dict) -> Any:
        """流式输出完整分析报告（匹配 + 面试问题 + 报告），逐 token 返回。"""
        if not self.client:
            yield "AI 服务未配置。"
            return

        candidate_name = resume_json.get("name", "候选人") if isinstance(resume_json, dict) else "候选人"
        job_title = job_json.get("job_title", "该岗位") if isinstance(job_json, dict) else "该岗位"

        # Deterministic skill comparison — hard facts, no LLM hallucination
        overlap = self._compute_skill_overlap(resume_json, job_json)

        prompt = f"""你是招聘分析师。请基于以下信息撰写匹配报告。

## 硬数据（代码自动比对，必须以此为准）
- 简历技能清单：{json.dumps(overlap['resume_skills_raw'], ensure_ascii=False)}
- 岗位必须技能：{json.dumps(overlap['job_must_have_raw'], ensure_ascii=False)}
- 已命中：{json.dumps(overlap['matched_must_have'], ensure_ascii=False)}
- 未命中：{json.dumps(overlap['missing_must_have'], ensure_ascii=False)}
- 加分项命中：{json.dumps(overlap['matched_nice_to_have'], ensure_ascii=False)}

## 分析规则
- 技能比对必须优先使用硬数据。只有简历正文（项目经历、工作描述）中明确出现同义技能或直接证据时，才可以补充认可，并注明"简历正文中体现了该技能"
- 硬数据未命中 + 简历正文中也找不到任何依据的 → 标记为缺失，不要编造
- 如果岗位有必须技能且命中率低于 50%，匹配分数最高 69 分
- 如果岗位有必须技能缺失但命中率不低于 50%，匹配分数最高 84 分
- 经验、项目质量、潜力等维度基于简历全文自由评估
- 新人/校招生在经验维度上自然偏低，但在成长潜力上可以给高分，不要刻板扣分

## 候选人
{json.dumps(resume_json, ensure_ascii=False, indent=2)}

## 岗位
{json.dumps(job_json, ensure_ascii=False, indent=2)}

## 报告结构

**匹配分数**：X / 100

**推荐结论**：（一句话）

---

### 技能匹配明细
- 已命中：{', '.join(overlap['matched_must_have']) if overlap['matched_must_have'] else '无'}
- 硬数据未命中（请核对简历正文确认）：{', '.join(overlap['missing_must_have']) if overlap['missing_must_have'] else '无'}

### 五维评估

| 维度 | 得分 | 说明 |
|------|------|------|
| 技能匹配 | X/20 | 基于硬数据：{len(overlap['matched_must_have'])}/{len(overlap['job_must_have_raw'])} 必须技能命中 |
| 经验匹配 | X/20 | 一句话说明 |
| 项目质量 | X/20 | 一句话说明 |
| 成长潜力 | X/20 | 一句话说明 |
| 稳定性 | X/20 | 一句话说明 |

---

### 优势（3-5 条）
- 每条引用简历中的具体原文依据

### 缺口（2-5 条）
- 重点列出岗位必需但候选人缺乏或薄弱的技能/经验

### 风险提示
- 跳槽频率、信息缺失、技术断层等需要面试中验证的点

---

### 面试建议

**基础题**（验证基本功，2 个）
1. **问题**：xxx
   - 考察意图：xxx
   - 参考回答方向：xxx

**深度题**（针对缺口追问，2 个）
2. **问题**：xxx
   - 考察意图：xxx
   - 参考回答方向：xxx

**行为题**（考察软技能，1 个）
5. **问题**：xxx
   - 考察意图：xxx
   - 参考回答方向：xxx

---

### 综合建议
（给 HR 的 actionable 建议：是否可以进入面试、面试中重点考察什么、薪资谈判注意点等，2-3 句话）"""

        response = self.client.chat.completions.create(
            model=self.settings.deepseek_model,
            messages=[
                {"role": "system", "content": "你是招聘分析师。直接输出报告，禁止寒暄和开场白，第一行就是报告标题或分数。"},
                {"role": "user", "content": prompt},
            ],
            temperature=0.2,
            stream=True,
        )

        for chunk in response:
            if chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content

    def stream_interview_comprehensive_analysis(
        self,
        resume_json: dict,
        job_json: dict,
        screening_report: dict | None,
        interview_materials: list[dict],
    ) -> Any:
        """流式输出面试后综合评估：初筛报告 + 面试/笔试材料 + 简历/岗位。"""
        if not self.client:
            yield "AI 服务未配置。"
            return

        overlap = self._compute_skill_overlap(resume_json, job_json)
        screening_report = screening_report or {}
        material_type_labels = {
            "interview_record": "面试对话/转写记录",
            "assignment_question": "题目/作业要求",
            "candidate_answer": "候选人回答/作业答案",
            "other": "其他材料",
        }
        material_text = "\n\n".join(
            "\n".join([
                f"### 材料 {index + 1}：{item.get('filename') or '未命名材料'}",
                f"- 材料组：{item.get('material_group') or '默认材料组'}",
                f"- 材料类型：{material_type_labels.get(item.get('material_type'), item.get('material_type') or '未知')}",
                f"- 文件类型：{item.get('file_type') or '未知'}",
                item.get("text", "")[:6000],
            ])
            for index, item in enumerate(interview_materials)
        )
        initial_report_text = screening_report.get("full_report") or ""
        initial_match = screening_report.get("match_result") or {}

        prompt = f"""你是资深招聘复盘顾问。现在要生成一份“面试后综合分析报告”，不是初筛报告。

你必须同时使用四类信息：
1. 简历结构化信息；
2. 岗位信息；
3. 第一版初筛分析报告；
4. 面试记录、笔试题目、候选人答案等面试后材料。

## 第一版初筛基线
- 初筛报告 ID：{screening_report.get("id") or "无"}
- 初筛分数：{screening_report.get("match_score", "未知")} / 100
- 初筛结论/摘要：{json.dumps(initial_match, ensure_ascii=False)[:2500]}
- 初筛报告正文：{initial_report_text[:5000] or "未找到初筛报告正文"}

## 硬数据（仍作为技能匹配底线）
- 简历技能清单：{json.dumps(overlap['resume_skills_raw'], ensure_ascii=False)}
- 岗位必须技能：{json.dumps(overlap['job_must_have_raw'], ensure_ascii=False)}
- 已命中：{json.dumps(overlap['matched_must_have'], ensure_ascii=False)}
- 未命中：{json.dumps(overlap['missing_must_have'], ensure_ascii=False)}

## 简历
{json.dumps(resume_json, ensure_ascii=False, indent=2)[:5000]}

## 岗位
{json.dumps(job_json, ensure_ascii=False, indent=2)[:5000]}

## 面试后材料（面试记录/笔试题/候选人答案）
{material_text or "无"}

## 分析要求
- 必须明确说明：面试后材料让第一版初筛判断中的哪些点被“验证”、哪些点被“削弱”、哪些是“新增发现”。
- 先识别材料结构：
  - 如果是面试对话/转写记录，要根据发言内容判断谁是面试官、谁是候选人。不要只依赖“发言人1/发言人2”的编号；通常提出问题、追问、确认流程的人是面试官，介绍个人经历、回答业务问题的人是候选人。
  - 如果材料里只有“题目”和“回答”，要区分题目要求、候选人作答、可能的附件/截图/OCR 噪声。
  - 如果同一份材料混合了题目和答案，要先拆分任务要求与候选人输出，再评价。
  - “材料组”相同的题目和回答优先视为同一任务的配对；材料组不同的题目和回答不能强行配对，只能标注为“未配对材料”并说明需要人工确认。
  - 如果同一材料组内有多个题目或多个回答，要按文本内容继续拆分，并说明对应关系的推断依据。
  - 角色或归属不确定时，要写明“推断依据”和“置信度”，不要强行确定。
- 必须重点分析笔试/作业答案质量。如果材料中出现类似“24小时内完成达人名单、A/B/C分层、首次建联话术、达人 brief、带货/种草转化链路、AI辅助选题”等任务，要逐项评价完成度、业务判断、可执行性和风险。
- 对达人运营/新媒体内容类岗位，重点看：达人筛选逻辑、账号/粉丝/平台匹配、报价与 ROI 意识、brief 转译能力、品牌沟通、内容判断、转化链路设计、AI 使用边界、数据复盘意识。
- 不要只重复简历匹配。面试后综合分必须根据面试材料调整；如果分数不变，必须解释为什么新证据不足以改变判断。
- 每个关键结论都要引用面试记录或笔试答案中的具体证据，避免泛泛而谈。
- 如果材料是 OCR/转写文本，允许指出信息噪声，但仍要基于可读内容给判断。
- 控制在 1200-1800 字，禁止把同一份报告重复输出两遍。
- 只保留一套总分：开头的“综合分数”。作业任务项可以用 X/10 简评，但不要再输出第二套“关键能力评分”。

## 输出结构

# 面试后综合分析报告

**综合分数**：X / 100
**相对初筛变化**：上调/下调/持平 N 分
**最终建议**：强烈推荐 / 推荐进入下一轮 / 谨慎推进 / 暂不推荐

---

### 1. 结论摘要
用 3-5 句话说明最终判断，必须提到面试/笔试材料带来的变化。

### 2. 初筛判断复盘
| 初筛判断 | 面试后证据 | 复盘结论 |
|---|---|---|
| xxx | 引用材料证据 | 验证/削弱/新增 |

### 3. 材料结构与角色识别
| 材料组 | 材料 | 类型判断 | 角色/归属判断 | 是否已配对 | 推断依据 | 置信度 |
|---|---|---|---|---|---|---|
| xxx | xxx | 面试记录/题目/回答/混合 | 面试官/候选人/题目/答案 | 是/否/不适用 | xxx | 高/中/低 |

### 4. 面试记录洞察
- 3-5 条，结合候选人实际回答，评价经验真实性、深度、边界和表达清晰度。

### 5. 笔试/作业答案评估
| 任务项 | 完成度 | 质量判断 | 风险/改进 |
|---|---:|---|---|
| 20个达人名单 | X/10 | xxx | xxx |
| A/B/C分层 | X/10 | xxx | xxx |
| 首次建联话术 | X/10 | xxx | xxx |
| 达人brief | X/10 | xxx | xxx |
| 种草/带货转化链路 | X/10 | xxx | xxx |
| AI辅助内容选题及人工判断 | X/10 | xxx | xxx |

### 6. 主要优势与风险
**优势**：3 条，每条带证据。
**风险**：3 条，每条说明影响和验证方式。

### 7. 后续动作建议
- 是否进入下一轮/试岗/offer；
- 下一轮必须追问的问题；
- 如录用，试用期重点观察指标。"""

        response = self.client.chat.completions.create(
            model=self.settings.deepseek_model,
            messages=[
                {
                    "role": "system",
                    "content": "你是资深招聘复盘顾问。直接输出面试后综合报告，禁止寒暄。必须基于面试材料产生增量判断。",
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0.2,
            stream=True,
        )

        for chunk in response:
            if chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content

    def stream_comparison(self, candidate_data: list[dict], job_json: dict) -> Any:
        """流式输出多候选人对比分析报告。"""
        if not self.client:
            yield "AI 服务未配置。"
            return

        job_title = job_json.get("job_title", "该岗位") if isinstance(job_json, dict) else "该岗位"

        # Compute hard data for each candidate
        overlaps = []
        candidates_text = ""
        for i, cd in enumerate(candidate_data):
            rj = cd.get("resume_json") or {}
            overlap = self._compute_skill_overlap(rj, job_json)
            overlaps.append(overlap)
            name = cd.get("name") or f"候选人 {cd['id']}"
            candidates_text += f"\n### 候选人 {i+1}：{name} (ID: {cd['id']})\n"
            candidates_text += f"硬数据 - 已有技能：{overlap['resume_skills_raw']}\n"
            candidates_text += f"硬数据 - 命中必须技能：{overlap['matched_must_have']}，缺失：{overlap['missing_must_have']}\n"
            candidates_text += f"简历：{json.dumps(rj, ensure_ascii=False, indent=2)}\n"

        prompt = f"""你是招聘分析师。请基于硬数据对比 {len(candidate_data)} 位候选人。

## ⚠️ 防幻觉规则
- 技能比对必须以硬数据为准，禁止推测候选人具备未列出的技能
- 如果硬数据显示某候选人缺少某项必须技能，必须在缺口中列出
- 所有结论必须有硬数据或简历原文支撑
- 列标题必须简短（≤4字），不得在标题中夹杂数据

## 岗位
{json.dumps(job_json, ensure_ascii=False, indent=2)}

## 候选人
{candidates_text}

## 报告结构

**综合排序**：按匹配度从高到低列出排名及总分

**对比总表**（列名固定如下）：
| 候选人 | 必须技能 | 技能分 | 经验 | 项目 | 潜力 | 稳定性 | 总分 | 结论 |
|--------|---------|-------|------|------|------|--------|------|------|

**逐人分析**（每人一节）：
- 匹配分数 X/100
- 技能匹配明细（命中 X/总数 Y，基于硬数据）
- 核心优势（2-3 条，有简历依据）
- 主要缺口（基于硬数据）
- 风险提示

**最终建议**：推荐哪位进入下一轮，理由"""

        response = self.client.chat.completions.create(
            model=self.settings.deepseek_model,
            messages=[
                {"role": "system", "content": "你是招聘分析师。直接输出对比报告，禁止寒暄和开场白，第一行就是排名或表格。"},
                {"role": "user", "content": prompt},
            ],
            temperature=0.2,
            stream=True,
        )

        for chunk in response:
            if chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content

    def _build_report(
        self,
        candidate_name: str | None,
        job_title: str,
        match_result: dict[str, Any],
        questions: list[dict[str, str]],
    ) -> dict[str, Any]:
        return {
            "candidate_name": candidate_name,
            "job_title": job_title,
            "summary": match_result.get("summary"),
            "match_score": match_result.get("match_score", 0),
            "recommendation": match_result.get("recommendation"),
            "questions": questions,
        }

    def execute_tool(self, name: str, arguments: dict[str, Any]) -> str:
        """执行工具并返回 JSON 字符串结果。"""
        try:
            if name == "parse_resume":
                result = self._parse_resume(arguments["text"])
            elif name == "parse_job":
                result = self._parse_job(arguments["title"], arguments["description"])
            elif name == "match_candidate":
                result = self._match(arguments["resume_json"], arguments["job_json"])
            elif name == "generate_questions":
                result = self._generate_questions(
                    arguments["resume_json"],
                    arguments["job_json"],
                    arguments["match_result"],
                )
            elif name == "save_application":
                # Handled by the router — return a placeholder, actual save happens there
                result = {"status": "saved", "application_id": arguments.get("candidate_id", 0)}
            else:
                result = {"error": f"Unknown tool: {name}"}
        except Exception as e:
            result = {"error": str(e)}

        return json.dumps(result, ensure_ascii=False)

    # ── Agent loop ────────────────────────────────────────────────

    def run(
        self,
        user_message: str,
        history: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """
        执行 Agent 循环。
        返回: {"content": str, "tool_calls": [...], "history": [...]}
        """
        if history is None:
            history = [{"role": "system", "content": SYSTEM_PROMPT}]

        history.append({"role": "user", "content": user_message})

        all_tool_calls = []
        max_turns = 6

        for _ in range(max_turns):
            try:
                response = self._call_llm(history, TOOLS)
            except Exception as e:
                return {
                    "content": f"AI 调用失败：{e}",
                    "tool_calls": all_tool_calls,
                    "history": history,
                }

            # Agent 给出了文本回复，结束循环
            if response.get("content") and not response.get("tool_calls"):
                raw = response.get("_raw_message", {})
                history.append({
                    "role": raw.get("role", "assistant"),
                    "content": response["content"],
                    **{k: v for k, v in raw.items() if k not in ("role", "content")},
                })
                return {
                    "content": response["content"],
                    "tool_calls": all_tool_calls,
                    "history": history,
                }

            # Agent 要调用工具
            if response.get("tool_calls"):
                raw = response.get("_raw_message", {})
                history.append({
                    "role": raw.get("role", "assistant"),
                    "content": raw.get("content") or "",
                    "tool_calls": raw.get("tool_calls", [
                        {
                            "id": tc["id"],
                            "type": "function",
                            "function": {"name": tc["name"], "arguments": json.dumps(tc["arguments"], ensure_ascii=False)},
                        }
                        for tc in response["tool_calls"]
                    ]),
                    **{k: v for k, v in raw.items() if k not in ("role", "content", "tool_calls")},
                })

                for tc in response["tool_calls"]:
                    tool_result = self.execute_tool(tc["name"], tc["arguments"])
                    all_tool_calls.append({"name": tc["name"], "arguments": tc["arguments"], "result": json.loads(tool_result)})
                    history.append({
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": tool_result,
                    })
                continue

            # Fallback — empty response
            break

        return {
            "content": "分析过程遇到问题，请重试。",
            "tool_calls": all_tool_calls,
            "history": history,
        }


agent_service = AgentService()
