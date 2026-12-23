"""Regression tests for generate_learning_roadmap() callers and target role handling.

Verifies:
1. Every caller in app.py passes job_title= (never target_role=).
2. Candidate resume analysis (/candidate/analyze) embeds generated roadmap cleanly.
3. Dynamic fallback roadmaps in /candidate/analysis/<id> and /candidate/roadmap work
   with DB skill_gaps rows (skill_name) and job_title.
4. Candidate improvement path preserves job_title for follow-up roadmap generation.
5. Missing, None, or whitespace-only target roles fall back cleanly.
"""

import io
from unittest.mock import patch
import pytest

from app import app
import database
import database.db
from utils.roadmap_generator import compare_resume_analyses, generate_learning_roadmap


SAMPLE_AI_RESULT = {
    "match_score": 78,
    "job_title": "Principal Cloud Engineer",
    "matched_skills": ["Python", "Flask", "Docker"],
    "missing_skills": [
        {
            "skill": "Kubernetes",
            "category": "Tools and Technologies",
            "priority": "High",
            "requirement_type": "Mandatory",
            "status": "Not demonstrated",
            "resume_evidence": "None",
            "recommendation": "Build multi-pod cluster.",
        }
    ],
    "suggestions": ["Add Kubernetes.", "Quantify metrics.", "Link repos."],
    "experience_match": "Strong.",
    "education_match": "Verified.",
    "overall_summary": "Good match.",
}


@pytest.fixture
def isolated_client(tmp_path, monkeypatch):
    """Isolated SQLite client with offline LLM fallback."""
    test_db = str(tmp_path / "roadmap_reg.db")
    database.db.init_db(test_db)
    monkeypatch.setattr(database.db, "DEFAULT_DB_PATH", test_db)
    monkeypatch.setattr(database, "DEFAULT_DB_PATH", test_db)
    monkeypatch.setenv("GROQ_API_KEY", "your_groq_api_key_here")
    monkeypatch.setitem(app.config, "TESTING", True)
    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", False)
    monkeypatch.setitem(app.config, "PUBLIC_DEMO_MODE", True)
    monkeypatch.setitem(app.config, "LOGIN_DISABLED", True)
    with app.test_client() as client:
        yield client, test_db


def test_candidate_analyze_passes_job_title_and_persists_roadmap(isolated_client):
    """Verify /candidate/analyze generates and persists roadmap using job_title."""
    client, test_db = isolated_client

    with patch("app.extract_text", return_value="Python Flask Docker experience across 5 years. " * 6), \
         patch("app.analyze_resume", return_value=dict(SAMPLE_AI_RESULT)):

        res = client.post(
            "/candidate/analyze",
            data={
                "candidate_name": "Alex",
                "job_title": "Principal Cloud Engineer",
                "job_description": "Seeking Principal Cloud Engineer with Python, Flask, Docker, Kubernetes.",
                "resume": (io.BytesIO(b"%PDF-1.4 valid"), "alex.pdf"),
            },
            follow_redirects=False,
        )
        assert res.status_code == 302
        aid = int(res.location.rstrip("/").split("/")[-1])

        saved = database.db.get_analysis(aid, db_path=test_db)
        assert saved is not None
        roadmap = saved["feedback"].get("roadmap")
        assert roadmap is not None
        assert roadmap["job_title"] == "Principal Cloud Engineer"
        assert roadmap["total_skills_to_learn"] == 1
        assert roadmap["learning_plan"][0]["skill"] == "Kubernetes"


def test_dynamic_roadmap_fallback_in_detail_and_roadmap_routes(isolated_client):
    """Verify /candidate/analysis/<id> and /candidate/roadmap generate roadmaps dynamically from DB rows."""
    client, test_db = isolated_client

    # Save analysis WITHOUT pre-generated roadmap in feedback_json
    aid = database.db.save_analysis(
        resume_name="no_roadmap.pdf",
        result=dict(SAMPLE_AI_RESULT),
        candidate_name="Casey",
        db_path=test_db,
    )

    res_detail = client.get(f"/candidate/analysis/{aid}")
    assert res_detail.status_code == 200
    assert b"Personalized Learning Roadmap" in res_detail.data
    assert b"Kubernetes" in res_detail.data

    res_roadmap = client.get(f"/candidate/roadmap?analysis_id={aid}")
    assert res_roadmap.status_code == 200
    assert b"Structured Weekly Schedule for Principal Cloud Engineer" in res_roadmap.data
    assert b"Kubernetes" in res_roadmap.data


def test_candidate_improvement_and_followup_roadmap_flow(isolated_client, monkeypatch):
    """Verify candidate improvement path and follow-up roadmap generation for remaining gaps."""
    client, test_db = isolated_client

    baseline_with_jd = {
        **SAMPLE_AI_RESULT,
        "job_description": "Seeking Principal Cloud Engineer with Python, Flask, Docker, and Kubernetes mastery.",
    }
    aid = database.db.save_analysis(
        resume_name="baseline.pdf",
        result=baseline_with_jd,
        candidate_name="Jordan",
        db_path=test_db,
    )

    # Test compare_resume_analyses -> remaining_skill_gaps -> generate_learning_roadmap
    updated_ai = {
        "match_score": 88,
        "job_title": "Principal Cloud Engineer",
        "matched_skills": ["Python", "Flask", "Docker", "Kubernetes"],
        "missing_skills": [
            {
                "skill": "Terraform",
                "category": "Tools and Technologies",
                "priority": "Medium",
            }
        ],
        "suggestions": ["Add Terraform modules.", "Quantify IaC.", "Show state locking."],
    }
    monkeypatch.setattr("utils.roadmap_generator.analyze_resume", lambda *args, **kwargs: updated_ai)

    comparison = compare_resume_analyses(
        original_analysis=SAMPLE_AI_RESULT,
        updated_resume_text="Python Flask Docker Kubernetes cluster deployments.",
        job_description="Principal Cloud Engineer requiring Kubernetes and Terraform skills.",
    )
    assert comparison["job_title"] == "Principal Cloud Engineer"
    assert "Kubernetes" in comparison["newly_demonstrated_skills"]

    followup_roadmap = generate_learning_roadmap(
        missing_skills=comparison["remaining_skill_gaps"],
        job_title=comparison["job_title"],
    )
    assert followup_roadmap["job_title"] == "Principal Cloud Engineer"
    assert followup_roadmap["learning_plan"][0]["skill"] == "Terraform"

    # Also verify POST /candidate/improvement route renders cleanly
    with patch("app.extract_text", return_value="Updated resume text with Kubernetes " * 8), \
         patch("app.compare_resume_analyses", return_value={
             "original_score": 78,
             "updated_score": 88,
             "score_change": 10,
             "newly_demonstrated_skills": ["Kubernetes"],
             "remaining_missing_skills": ["Terraform"],
             "improvement_advice": "Great progress on Kubernetes.",
         }):
        res_imp = client.post(
            "/candidate/improvement",
            data={
                "baseline_analysis_id": aid,
                "resume": (io.BytesIO(b"%PDF-1.4 updated"), "updated.pdf"),
            },
        )
        assert res_imp.status_code == 200
        assert b"88%" in res_imp.data
        assert b"Terraform" in res_imp.data


def test_missing_or_empty_target_roles_fallback(isolated_client):
    """Verify missing, None, or blank target roles default cleanly across generator and analyze route."""
    client, test_db = isolated_client

    for empty_role in ("", "   ", None):
        r_nonempty = generate_learning_roadmap([{"skill": "Docker", "priority": "High"}], job_title=empty_role)
        assert r_nonempty["job_title"] == "Target Position"
        assert len(r_nonempty["learning_plan"]) == 1

        r_empty_gaps = generate_learning_roadmap([], job_title=empty_role)
        assert r_empty_gaps["job_title"] == "Target Position"

    # When AI returns empty job_title, /candidate/analyze falls back to form's target job title
    ai_no_title = dict(SAMPLE_AI_RESULT)
    ai_no_title["job_title"] = ""

    with patch("app.extract_text", return_value="Valid resume content " * 15), \
         patch("app.analyze_resume", return_value=ai_no_title):
        res = client.post(
            "/candidate/analyze",
            data={
                "job_title": "Form Specified Architect",
                "job_description": "Seeking Form Specified Architect with Python and Kubernetes skills.",
                "resume": (io.BytesIO(b"%PDF-1.4 valid"), "resume.pdf"),
            },
            follow_redirects=False,
        )
        assert res.status_code == 302
        aid = int(res.location.rstrip("/").split("/")[-1])
        saved = database.db.get_analysis(aid, db_path=test_db)
        assert saved["feedback"]["roadmap"]["job_title"] == "Form Specified Architect"
