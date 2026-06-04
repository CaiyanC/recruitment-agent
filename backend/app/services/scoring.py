from __future__ import annotations

import re
from typing import Any

from app.utils.json import clamp_int


def compute_skill_overlap(resume_json: dict[str, Any], job_json: dict[str, Any]) -> dict[str, Any]:
    resume_evidence = _collect_resume_evidence(resume_json)

    def extract_skills(obj: dict[str, Any], key: str) -> list[str]:
        skills: list[str] = []
        seen: set[str] = set()
        items = obj.get(key, []) if isinstance(obj, dict) else []
        if items is None:
            return skills

        def add(name: str) -> None:
            if name and name not in seen:
                skills.append(name)
                seen.add(name)

        if isinstance(items, dict):
            for skill_list in items.values():
                if isinstance(skill_list, list):
                    for item in skill_list:
                        name = _skill_name(item)
                        add(name)
            return skills

        if isinstance(items, list):
            for item in items:
                name = _skill_name(item)
                add(name)
        return skills

    resume_skills = extract_skills(resume_json, "skills")
    must_have = extract_skills(job_json, "must_have_skills")
    nice_to_have = extract_skills(job_json, "nice_to_have_skills")

    matched_must = [skill for skill in must_have if _skill_matches_resume(skill, resume_skills, resume_evidence)]
    missing_must = [skill for skill in must_have if not _skill_matches_resume(skill, resume_skills, resume_evidence)]
    matched_nice = [skill for skill in nice_to_have if _skill_matches_resume(skill, resume_skills, resume_evidence)]

    return {
        "matched_must_have": matched_must,
        "missing_must_have": missing_must,
        "matched_nice_to_have": matched_nice,
        "resume_skills_raw": resume_skills[:30],
        "resume_evidence_text": resume_evidence[:1000],
        "job_must_have_raw": must_have,
        "job_nice_to_have_raw": nice_to_have,
    }


def stabilize_match_result(
    result: dict[str, Any] | None,
    overlap: dict[str, Any],
    apply_skill_caps: bool = True,
) -> dict[str, Any]:
    result = dict(result or {})
    must_total = len(overlap.get("job_must_have_raw") or [])
    must_hit = len(overlap.get("matched_must_have") or [])
    hit_ratio = must_hit / must_total if must_total else 1

    dimensions = result.get("dimension_scores")
    if not isinstance(dimensions, dict):
        dimensions = {}

    dimensions.setdefault("skill", round(hit_ratio * 20))
    dimensions.setdefault("expertise", 12)
    dimensions.setdefault("project", 12)
    dimensions.setdefault("potential", 12)
    dimensions.setdefault("stability", 12)
    dimensions = {key: clamp_int(value, 0, 20, 0) for key, value in dimensions.items()}

    heuristic_score = clamp_int(sum(dimensions.values()))
    score = clamp_int(result.get("match_score"), default=heuristic_score)

    if apply_skill_caps:
        if must_total and hit_ratio < 0.5:
            score = min(score, 69)
        elif must_total and overlap.get("missing_must_have") and score > 84:
            score = 84

    gaps = result.get("gaps")
    if not isinstance(gaps, list):
        gaps = []
    matched_skills = overlap.get("matched_must_have") or []
    gaps = [
        gap for gap in gaps
        if not any(_mentions_missing_skill(str(gap), skill) for skill in matched_skills)
    ]
    for skill in overlap.get("missing_must_have") or []:
        gap = f"缺少岗位必须技能：{skill}"
        if gap not in gaps:
            gaps.append(gap)

    result["match_score"] = score
    result["dimension_scores"] = dimensions
    result["missing_must_have"] = overlap.get("missing_must_have", [])
    result["skill_overlap"] = overlap
    result["gaps"] = gaps
    result.setdefault("strengths", [])
    result.setdefault("risks", [])
    result.setdefault("summary", "")
    result.setdefault("recommendation", _recommendation_for_score(score))
    return result


def extract_score_from_report(text: str) -> int:
    patterns = [
        r"综合分数[^\d]{0,10}(\d{1,3})",
        r"综合分[^\d]{0,10}(\d{1,3})",
        r"最终分数[^\d]{0,10}(\d{1,3})",
        r"匹配分数[^\d]{0,10}(\d{1,3})",
        r"match\s*score[^\d]{0,10}(\d{1,3})",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return clamp_int(match.group(1))
    loose_matches = re.findall(r"(\d{1,3})\s*/\s*100", text, re.IGNORECASE)
    if loose_matches:
        return clamp_int(loose_matches[-1])
    return 0


def _skill_name(item: Any) -> str:
    if isinstance(item, dict):
        raw = item.get("name") or item.get("skill") or item.get("title") or ""
    elif isinstance(item, str):
        raw = item
    else:
        raw = ""
    return raw.lower().strip()


def _normalize_skill(value: str) -> str:
    return (
        value.lower()
        .strip()
        .replace(".js", "")
        .replace(".", "")
        .replace(" ", "")
        .replace("-", "")
        .replace("/", "")
        .replace("_", "")
    )


def _collect_resume_evidence(value: Any) -> str:
    parts: list[str] = []

    def walk(item: Any) -> None:
        if item is None:
            return
        if isinstance(item, str):
            parts.append(item)
            return
        if isinstance(item, dict):
            for child in item.values():
                walk(child)
            return
        if isinstance(item, list):
            for child in item:
                walk(child)

    walk(value)
    return "\n".join(parts).lower()


def _skill_matches_resume(job_skill: str, resume_skills: list[str], resume_evidence: str) -> bool:
    if _fuzzy_match(job_skill, resume_skills):
        return True

    normalized_job = _normalize_skill(job_skill)
    normalized_evidence = _normalize_skill(resume_evidence)
    if normalized_job and normalized_job in normalized_evidence:
        return True

    aliases = {
        "python": ["python", "py"],
        "django": ["django"],
        "flask": ["flask"],
        "djangoflask": ["django", "flask"],
        "fastapi": ["fastapi"],
        "mysql": ["mysql"],
        "mysql索引优化": ["mysql", "索引", "sql优化", "查询优化"],
        "redis": ["redis"],
        "redis缓存": ["redis", "缓存"],
        "linux": ["linux"],
        "linux基础运维命令": ["linux", "shell", "运维", "部署"],
        "git": ["git"],
        "git版本管理": ["git", "版本管理"],
        "pandas": ["pandas"],
        "numpy": ["numpy"],
        "celery": ["celery"],
    }
    candidates = aliases.get(normalized_job, [])
    return any(_normalize_skill(alias) in normalized_evidence for alias in candidates)


def _fuzzy_match(job_skill: str, resume_skills: list[str]) -> bool:
    normalized_job = _normalize_skill(job_skill)
    if not normalized_job:
        return False
    for resume_skill in resume_skills:
        normalized_resume = _normalize_skill(resume_skill)
        if normalized_job in normalized_resume or normalized_resume in normalized_job:
            return True
    return False


def _mentions_missing_skill(gap: str, skill: str) -> bool:
    normalized_gap = _normalize_skill(gap)
    normalized_skill = _normalize_skill(skill)
    return bool(normalized_skill and "缺少" in gap and normalized_skill in normalized_gap)


def _recommendation_for_score(score: int) -> str:
    if score >= 90:
        return "强烈推荐"
    if score >= 75:
        return "推荐"
    if score >= 60:
        return "待定"
    return "不推荐"
