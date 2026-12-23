"""Stage 3.5 regression tests for functional consistency fixes.

Verifies:
1. candidate_improvement() never substitutes job_title for job_description.
2. Missing stored job_description fails cleanly with an informative warning flash (SQLite & PostgreSQL).
3. Stored job_description (when available) is passed verbatim to compare_resume_analyses(),
   and real compare_resume_analyses() outputs render cleanly in candidate/improvement.html.
4. Both 'skill' and 'skill_name' keys work in _generate_fallback_skill_plan(), SkillProgressTracker,
   and compare_resume_analyses().
5. Whitespace-only AI job_title falls back to the form's job_title in generated roadmaps.
6. HR and Candidate settings POST/GET never claim unsupported persistence.
7. /candidate/analyze?job_title=... pre-fills Target Role Title in both frontend template sets.
"""

import io
import os
import uuid
from unittest.mock import patch

from jinja2 import Environment, FileSystemLoader
import pytest

from app import app
import database
import database.db
from utils.roadmap_generator import (
    SkillProgressTracker,
    _generate_fallback_skill_plan,
    compare_resume_analyses,
)


SAMPLE_BASELINE = {
    "match_score": 72,
    "job_title": "Platform Engineer",
    "overall_summary": "Solid engineering background with Python and Docker.",
    "experience_match": "4 years backend.",
    "education_match": "B.S. CS.",
    "matched_skills": ["Python", "Docker"],
    "missing_skills": [
        {
            "skill": "Kubernetes",
            "category": "DevOps",
            "priority": "High",
            "requirement_type": "Mandatory",
            "status": "Not demonstrated",
            "resume_evidence": "None",
            "recommendation": "Build multi-pod cluster.",
        },
        {
            "skill": "Terraform",
            "category": "DevOps",
            "priority": "Medium",
            "requirement_type": "Preferred",
            "status": "Not demonstrated",
            "resume_evidence": "None",
            "recommendation": "Write modular IaC stacks.",
        },
    ],
    "suggestions": ["Add Kubernetes projects.", "Add Terraform.", "Quantify metrics."],
}


def is_live_network_available() -> bool:
    """Check if live Supabase PostgreSQL is reachable."""
    try:
        pool = database.db.get_pg_pool(database.db.get_database_url())
        return pool is not None and not pool.closed
    except Exception:
        return False


@pytest.fixture
def sqlite_client(tmp_path, monkeypatch):
    """Isolated SQLite client with demo mode enabled and offline LLM."""
    test_db = str(tmp_path / "stage35_test.db")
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


def test_improvement_does_not_substitute_job_title_when_jd_missing(sqlite_client):
    """Baseline analysis without stored job_description must not pass job_title to compare."""
    client, test_db = sqlite_client
    aid = database.db.save_analysis("base.pdf", dict(SAMPLE_BASELINE), candidate_name="Sam", db_path=test_db)

    with patch("app.extract_text", return_value="Updated resume text with Kubernetes expertise " * 6), \
         patch("app.compare_resume_analyses") as mock_compare:
        res = client.post(
            "/candidate/improvement",
            data={
                "baseline_analysis_id": aid,
                "resume": (io.BytesIO(b"%PDF-1.4 valid"), "updated.pdf"),
            },
            follow_redirects=True,
        )
        assert res.status_code == 200
        mock_compare.assert_not_called()
        assert b"original job description is not stored" in res.data


def test_improvement_uses_stored_jd_and_renders_real_compare_output(sqlite_client):
    """When stored job_description exists, pass it verbatim and render real compare_resume_analyses output."""
    client, test_db = sqlite_client
    real_jd = (
        "Seeking a Platform Engineer with hands-on Kubernetes orchestration, Docker containers, "
        "Python automation, and Terraform infrastructure-as-code workflows."
    )
    baseline = {**SAMPLE_BASELINE, "job_description": real_jd}
    aid = database.db.save_analysis("base.pdf", baseline, candidate_name="Sam", db_path=test_db)

    updated_ai_response = {
        "match_score": 88,
        "job_title": "Platform Engineer",
        "matched_skills": ["Python", "Docker", "Kubernetes"],
        "missing_skills": [
            {
                "skill": "Terraform",
                "category": "DevOps",
                "priority": "Medium",
                "requirement_type": "Preferred",
                "status": "Not demonstrated",
                "resume_evidence": "None",
                "recommendation": "Add Terraform modules.",
            }
        ],
        "suggestions": ["Add Terraform modules.", "Document CI/CD.", "Include uptime SLA."],
        "experience_match": "Strong.",
        "education_match": "Verified.",
        "overall_summary": "Improved match.",
    }

    with patch("app.extract_text", return_value="Python Docker Kubernetes cluster administration. " * 6), \
         patch("utils.roadmap_generator.analyze_resume", return_value=updated_ai_response) as spy_analyze:
        res = client.post(
            "/candidate/improvement",
            data={
                "baseline_analysis_id": aid,
                "resume": (io.BytesIO(b"%PDF-1.4 valid"), "updated.pdf"),
            },
        )
        assert res.status_code == 200
        # Verify real job_description passed (NOT short job_title)
        spy_analyze.assert_called_once()
        passed_jd = spy_analyze.call_args.args[1]
        assert passed_jd == real_jd
        assert passed_jd != "Platform Engineer"

        # Verify template renders real compare_resume_analyses() keys cleanly
        assert b"72%" in res.data
        assert b"88%" in res.data
        assert b"+16%" in res.data
        assert b"Kubernetes" in res.data
        assert b"Terraform" in res.data
        assert b"Successfully verified 1 skill(s)" in res.data


def test_skill_and_skill_name_compatibility_in_roadmap_helpers(monkeypatch):
    """Verify _generate_fallback_skill_plan, SkillProgressTracker, and compare support both skill and skill_name."""
    plan = _generate_fallback_skill_plan({"skill_name": "Docker", "priority": "High", "category": "DevOps"})
    assert plan["skill"] == "Docker"
    assert plan["estimated_duration"] == "1-2 weeks (10-12 hours)"

    tracker = SkillProgressTracker([{"skill_name": "Kubernetes", "priority": "High", "category": "DevOps"}])
    assert "kubernetes" in tracker.skills
    assert tracker.skills["kubernetes"]["skill"] == "Kubernetes"

    orig_with_skill_name = {
        "match_score": 65,
        "job_title": "Backend Engineer",
        "matched_skills": ["Python"],
        "missing_skills": [{"skill_name": "Docker", "priority": "High"}],
    }
    upd_result = {
        "match_score": 82,
        "job_title": "Backend Engineer",
        "matched_skills": ["Python", "Docker"],
        "missing_skills": [],
    }
    monkeypatch.setattr("utils.roadmap_generator.analyze_resume", lambda *args, **kwargs: upd_result)
    comp = compare_resume_analyses(
        original_analysis=orig_with_skill_name,
        updated_resume_text="Built Python services deployed cleanly in Docker containers across teams.",
        job_description="Backend Engineer with Python and Docker expertise across microservices deployments.",
    )
    assert comp["newly_demonstrated_skills"] == ["Docker"]
    assert comp["score_improvement"] == 17


def test_whitespace_ai_job_title_uses_form_title_in_roadmap(sqlite_client):
    """When AI returns whitespace-only job_title, roadmap preserves user's submitted job_title."""
    client, test_db = sqlite_client
    ai_blank_title = {**SAMPLE_BASELINE, "job_title": "   "}

    with patch("app.extract_text", return_value="Python Docker experience spanning several production apps. " * 4), \
         patch("app.analyze_resume", return_value=ai_blank_title):
        res = client.post(
            "/candidate/analyze",
            data={
                "candidate_name": "Taylor",
                "job_title": "Site Reliability Lead",
                "job_description": "Seeking Site Reliability Lead with Python, Docker, Kubernetes, and monitoring.",
                "resume": (io.BytesIO(b"%PDF-1.4 valid"), "taylor.pdf"),
            },
            follow_redirects=False,
        )
        assert res.status_code == 302
        aid = int(res.location.rstrip("/").split("/")[-1])
        saved = database.db.get_analysis(aid, db_path=test_db)
        assert saved["feedback"]["roadmap"]["job_title"] == "Site Reliability Lead"


def test_settings_post_never_claims_persistence(sqlite_client):
    """HR and Candidate settings POST requests must warn that persistence is disabled/read-only."""
    client, _ = sqlite_client

    hr_post = client.post("/hr/settings", data={"model_name": "fake-model"}, follow_redirects=True)
    assert hr_post.status_code == 200
    assert b"No changes were saved" in hr_post.data

    cand_post = client.post("/candidate/settings", data={"target_role": "SRE"}, follow_redirects=True)
    assert cand_post.status_code == 200
    assert b"disabled" in cand_post.data.lower()
    assert b"schema update" in cand_post.data.lower()


def test_candidate_analyze_prefills_default_job_title(sqlite_client):
    """Verify /candidate/analyze?job_title=... pre-fills the Target Role Title input cleanly."""
    client, _ = sqlite_client
    res = client.get("/candidate/analyze?job_title=Data+Architect")
    assert res.status_code == 200
    assert b'value="Data Architect"' in res.data

    # Verify legacy templates/candidate/analyze.html also binds default_job_title cleanly
    legacy_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates")
    env = Environment(loader=FileSystemLoader(legacy_dir))
    tmpl = env.get_template("candidate/analyze.html")
    rendered = tmpl.render(
        default_job_title="Data Architect",
        min_jd_chars=50,
        max_upload_mb=16,
        active_page="analyze",
        url_for=lambda endpoint, **kw: f"/{endpoint}",
        get_flashed_messages=lambda **kw: [],
        session={},
        config={},
    )
    assert 'value="Data Architect"' in rendered


@pytest.mark.skipif(
    not is_live_network_available(),
    reason="Live PostgreSQL network access unavailable in current offline environment.",
)
def test_postgres_improvement_missing_jd_fails_cleanly_without_title_fallback(monkeypatch):
    """Verify live PostgreSQL baseline without stored job_description fails cleanly and rolls back nothing."""
    monkeypatch.setenv("FORCE_SQLITE", "0")
    monkeypatch.setitem(app.config, "TESTING", True)
    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", False)
    monkeypatch.setitem(app.config, "PUBLIC_DEMO_MODE", True)
    monkeypatch.setitem(app.config, "LOGIN_DISABLED", True)

    tag = uuid.uuid4().hex[:8]
    aid = database.db.save_analysis(f"stage35_{tag}.pdf", dict(SAMPLE_BASELINE), candidate_name=f"PG Cand {tag}")
    try:
        with app.test_client() as client, \
             patch("app.extract_text", return_value="Updated resume text " * 10), \
             patch("app.compare_resume_analyses") as mock_compare:
            res = client.post(
                "/candidate/improvement",
                data={
                    "baseline_analysis_id": aid,
                    "resume": (io.BytesIO(b"%PDF-1.4 valid"), "updated.pdf"),
                },
                follow_redirects=True,
            )
            assert res.status_code == 200
            mock_compare.assert_not_called()
            assert b"original job description is not stored" in res.data
    finally:
        database.db.delete_analysis(aid)
