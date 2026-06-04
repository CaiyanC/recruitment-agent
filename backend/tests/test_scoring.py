from app.services.scoring import compute_skill_overlap, extract_score_from_report, stabilize_match_result


def test_compute_skill_overlap_handles_skill_categories():
    resume = {"skills": {"expert": ["Python", {"name": "React.js"}]}}
    job = {"must_have_skills": ["python", "react"], "nice_to_have_skills": ["fastapi"]}

    overlap = compute_skill_overlap(resume, job)

    assert overlap["matched_must_have"] == ["python", "react"]
    assert overlap["missing_must_have"] == []


def test_compute_skill_overlap_uses_resume_project_evidence_when_skills_are_incomplete():
    resume = {
        "skills": [],
        "projects": [
            {
                "name": "招聘 Agent",
                "tech_stack": ["Python", "FastAPI", "RAG"],
                "description": "使用 Git 管理代码，并在 Linux 环境部署调试。",
            }
        ],
    }
    job = {
        "must_have_skills": ["python", "fastapi", "git版本管理", "linux基础运维命令"],
        "nice_to_have_skills": [],
    }

    overlap = compute_skill_overlap(resume, job)

    assert overlap["matched_must_have"] == ["python", "fastapi", "git版本管理", "linux基础运维命令"]
    assert overlap["missing_must_have"] == []


def test_stabilize_match_result_caps_low_required_skill_match():
    overlap = {
        "matched_must_have": ["python"],
        "missing_must_have": ["fastapi", "react"],
        "matched_nice_to_have": [],
        "resume_skills_raw": ["python"],
        "job_must_have_raw": ["python", "fastapi", "react"],
        "job_nice_to_have_raw": [],
    }

    result = stabilize_match_result({"match_score": 95, "gaps": []}, overlap)

    assert result["match_score"] == 69
    assert "缺少岗位必须技能：fastapi" in result["gaps"]
    assert result["missing_must_have"] == ["fastapi", "react"]


def test_stabilize_match_result_can_skip_skill_caps_for_generated_reports():
    overlap = {
        "matched_must_have": ["python"],
        "missing_must_have": ["fastapi", "react"],
        "matched_nice_to_have": [],
        "resume_skills_raw": ["python"],
        "job_must_have_raw": ["python", "fastapi", "react"],
        "job_nice_to_have_raw": [],
    }

    result = stabilize_match_result({"match_score": 95, "gaps": []}, overlap, apply_skill_caps=False)

    assert result["match_score"] == 95


def test_stabilize_match_result_removes_contradictory_missing_gap_for_matched_skill():
    overlap = {
        "matched_must_have": ["python"],
        "missing_must_have": [],
        "matched_nice_to_have": [],
        "resume_skills_raw": [],
        "resume_evidence_text": "python 项目经验",
        "job_must_have_raw": ["python"],
        "job_nice_to_have_raw": [],
    }

    result = stabilize_match_result({"match_score": 80, "gaps": ["缺少岗位必须技能：python"]}, overlap)

    assert result["gaps"] == []


def test_extract_score_from_report_supports_cn_and_fraction_formats():
    assert extract_score_from_report("匹配分数：82 / 100") == 82
    assert extract_score_from_report("**综合分数**：88 / 100") == 88
    assert extract_score_from_report("Overall result: 76/100") == 76


def test_stream_report_score_can_be_stabilized_after_text_extraction():
    resume = {"skills": ["python"]}
    job = {"must_have_skills": ["python", "fastapi", "react"], "nice_to_have_skills": []}
    raw_score = extract_score_from_report("**匹配分数**：90 / 100")

    result = stabilize_match_result({"match_score": raw_score}, compute_skill_overlap(resume, job))

    assert result["match_score"] == 69
