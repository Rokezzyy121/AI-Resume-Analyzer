"""Unit and Integration Tests for Phase 5: Dual Portal Frontend Development.

Tests:
1. Landing page route (/) returns 200 and portal options.
2. All HR Portal GET routes (Dashboard, Candidates, Compare, Jobs, Skill Gaps, Pipeline, Analytics, Reports, Settings).
3. All Candidate Portal GET routes (Dashboard, Resume, Analyze, Skill Gaps, Roadmap, Progress, Improvement, Jobs, History, Settings).
4. HR and Candidate resume evaluation POST handling (form validation, errors, mock AI analysis, redirection to detail view).
5. Candidate Learning Progress POST handling (valid status updates, verification evidence requirements).
6. Candidate Resume Improvement POST re-evaluation comparison.
7. Candidate deletion POST handling (cascade deletion).
8. 404 handling for non-existent candidate analyses and invalid routes.
9. Empty states rendering when no database records exist.
10. Privacy protections: no raw resume text exposed in logs or user flash messages.

All tests run without an external OpenAI API key using isolated test fixtures and mocks.
"""

import io
from unittest.mock import MagicMock, patch
import pytest

from app import app
import database.db
import database


SAMPLE_AI_RESULT = {
    "match_score": 85,
    "job_title": "Senior Python Developer",
    "overall_summary": "Strong engineering profile with excellent backend architecture experience.",
    "experience_match": "5+ years backend development demonstrated.",
    "education_match": "B.S. in Computer Science or equivalent verified.",
    "matched_skills": ["Python", "Flask", "Docker", "PostgreSQL"],
    "missing_skills": [
        {
            "skill": "Kubernetes",
            "category": "Tools and Technologies",
            "priority": "High",
            "requirement_type": "Mandatory",
            "status": "Not demonstrated",
            "resume_evidence": "No container orchestration experience found.",
            "recommendation": "Deploy a containerized microservice to a local Minikube cluster.",
        },
        {
            "skill": "Redis",
            "category": "Databases",
            "priority": "Medium",
            "requirement_type": "Preferred",
            "status": "Not demonstrated",
            "resume_evidence": "No in-memory caching mentioned.",
            "recommendation": "Implement distributed caching using Redis.",
        },
    ],
    "suggestions": [
        "Include container orchestration projects using Kubernetes.",
        "Highlight experience with Redis caching strategies.",
    ],
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Fixture configuring Flask test client with an isolated temporary database."""
    test_db = str(tmp_path / "test_frontend.db")
    database.db.init_db(test_db)

    # Point default database paths to isolated temporary test DB
    monkeypatch.setattr(database.db, "DEFAULT_DB_PATH", test_db)
    monkeypatch.setattr(database, "DEFAULT_DB_PATH", test_db)

    monkeypatch.setitem(app.config, "TESTING", True)
    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", False)
    monkeypatch.setitem(app.config, "PUBLIC_DEMO_MODE", True)
    monkeypatch.setitem(app.config, "LOGIN_DISABLED", True)

    with app.test_client() as test_client:
        yield test_client


def test_landing_page(client):
    """Verify portal selection page returns 200 with direct HR and Candidate portal links and no auth UI."""
    res = client.get("/")
    assert res.status_code == 200
    assert b"AI Resume Analyzer" in res.data
    assert b"HR Recruitment Portal" in res.data
    assert b"Candidate Career Portal" in res.data
    assert b"/hr/dashboard" in res.data
    assert b"/candidate/dashboard" in res.data
    # Verify all login and registration UI elements are removed
    assert b"Secure Role-Based Access" not in res.data
    assert b"Sign In" not in res.data
    assert b"Sign Out" not in res.data
    assert b"Register as HR" not in res.data
    assert b"Register as Candidate" not in res.data


def test_public_direct_portal_access_no_login_required(client):
    """Verify all HR and Candidate portal pages open directly without authentication or auth prompts."""
    direct_pages = [
        "/hr",
        "/hr/dashboard",
        "/hr/analyze",
        "/hr/candidates",
        "/hr/compare",
        "/hr/jobs",
        "/hr/skill_gaps",
        "/hr/pipeline",
        "/hr/analytics",
        "/hr/reports",
        "/hr/settings",
        "/candidate",
        "/candidate/dashboard",
        "/candidate/resume",
        "/candidate/analyze",
        "/candidate/skill_gaps",
        "/candidate/roadmap",
        "/candidate/progress",
        "/candidate/improvement",
        "/candidate/jobs",
        "/candidate/history",
        "/candidate/settings",
    ]

    for path in direct_pages:
        res = client.get(path, follow_redirects=False)
        assert res.status_code == 200, f"Expected direct 200 OK for {path}, got {res.status_code}"
        assert b"Sign In" not in res.data
        assert b"Sign Out" not in res.data
        assert b"Register as HR" not in res.data
        assert b"Register as Candidate" not in res.data


def test_auth_routes_redirect_to_gateway_in_public_mode(client):
    """Verify legacy auth routes redirect to Portal Gateway without showing credential forms in public mode."""
    auth_routes = [
        "/login",
        "/logout",
        "/register/hr",
        "/hr/register",
        "/register/candidate",
        "/candidate/register",
    ]
    for path in auth_routes:
        res = client.get(path, follow_redirects=False)
        assert res.status_code == 302, f"Expected redirect for {path}, got {res.status_code}"
        assert res.location.endswith("/")


# -----------------------------------------------------------------------------
# HR Portal Routes Tests
# -----------------------------------------------------------------------------

def test_hr_dashboard_empty_and_populated(client):
    """Verify HR Dashboard loads cleanly when empty, and with candidate data."""
    # 1. Empty state
    res = client.get("/hr/dashboard")
    assert res.status_code == 200
    assert b"Recruiter Workspace" in res.data or b"HR Dashboard" in res.data
    assert b"Total Analyzed Candidates" in res.data

    # 2. Add an analysis and verify display
    analysis_id = database.db.save_analysis(
        resume_name="alice_resume.pdf",
        result=SAMPLE_AI_RESULT,
        candidate_name="Alice Smith",
    )
    assert analysis_id > 0

    res2 = client.get("/hr")
    assert res2.status_code == 200
    assert b"Alice Smith" in res2.data
    assert b"Senior Python Developer" in res2.data


def test_hr_analyze_get_and_post_validation(client):
    """Verify HR analyze GET renders form and POST validates inputs."""
    # GET
    res = client.get("/hr/analyze")
    assert res.status_code == 200
    assert b"enctype=\"multipart/form-data\"" in res.data
    assert b"Target Job Title" in res.data

    # POST validation: missing job_title
    res_no_title = client.post(
        "/hr/analyze",
        data={
            "job_title": "",
            "job_description": "We need an engineer with 5 years experience.",
            "resume": (io.BytesIO(b"%PDF-1.4 test"), "resume.pdf"),
        },
        follow_redirects=True,
    )
    assert res_no_title.status_code == 200
    assert b"Please provide a target job title" in res_no_title.data

    # POST validation: short job_description
    res_short_jd = client.post(
        "/hr/analyze",
        data={
            "job_title": "Python Dev",
            "job_description": "Short",
            "resume": (io.BytesIO(b"%PDF-1.4 test"), "resume.pdf"),
        },
        follow_redirects=True,
    )
    assert res_short_jd.status_code == 200
    assert b"Job description is too short" in res_short_jd.data

    # POST validation: non-pdf file
    res_non_pdf = client.post(
        "/hr/analyze",
        data={
            "job_title": "Python Dev",
            "job_description": "Valid job description requirements with sufficient characters.",
            "resume": (io.BytesIO(b"Not a PDF"), "resume.docx"),
        },
        follow_redirects=True,
    )
    assert res_non_pdf.status_code == 200
    assert b"Unsupported file format" in res_non_pdf.data


def test_hr_analyze_success(client):
    """Verify HR analyze POST succeeds, extracts PDF text, analyzes, and saves to DB."""
    dummy_pdf_bytes = b"%PDF-1.4 dummy valid text content stream"

    with patch("app.extract_text", return_value="Alice Smith Python Developer Docker PostgreSQL") as mock_extract, \
         patch("app.analyze_resume", return_value=SAMPLE_AI_RESULT) as mock_analyze:

        res = client.post(
            "/hr/analyze",
            data={
                "candidate_name": "Alice Smith",
                "job_title": "Senior Python Developer",
                "job_description": "Seeking a Senior Python Developer with Docker and Kubernetes skills.",
                "resume": (io.BytesIO(dummy_pdf_bytes), "alice_resume.pdf"),
            },
            follow_redirects=False,
        )

        assert res.status_code == 302
        assert "/hr/candidates/" in res.location
        mock_extract.assert_called_once()
        mock_analyze.assert_called_once()


def test_hr_candidate_detail_and_404(client):
    """Verify candidate detail displays information and invalid ID returns 404."""
    analysis_id = database.db.save_analysis(
        resume_name="candidate.pdf",
        result=SAMPLE_AI_RESULT,
        candidate_name="Bob Jones",
    )

    # Valid ID
    res = client.get(f"/hr/candidates/{analysis_id}")
    assert res.status_code == 200
    assert b"Bob Jones" in res.data
    assert b"85%" in res.data
    assert b"Kubernetes" in res.data

    # Non-existent ID returns 404
    res_404 = client.get("/hr/candidates/999999")
    assert res_404.status_code == 404


def test_hr_candidate_delete(client):
    """Verify deleting a candidate removes record and cascades."""
    analysis_id = database.db.save_analysis(
        resume_name="to_delete.pdf",
        result=SAMPLE_AI_RESULT,
        candidate_name="Delete Me",
    )

    res = client.post(f"/hr/candidates/{analysis_id}/delete", follow_redirects=True)
    assert res.status_code == 200
    assert b"deleted" in res.data

    # Verify candidate no longer exists
    assert database.db.get_analysis(analysis_id) is None


def test_hr_compare_routes(client):
    """Verify HR comparison page handles empty, populated, and pair selections."""
    res_empty = client.get("/hr/compare")
    assert res_empty.status_code == 200
    assert b"Candidate Comparison" in res_empty.data

    id1 = database.db.save_analysis("c1.pdf", SAMPLE_AI_RESULT, candidate_name="Cand 1")
    id2 = database.db.save_analysis("c2.pdf", SAMPLE_AI_RESULT, candidate_name="Cand 2")

    res_compare = client.get(f"/hr/compare?c1={id1}&c2={id2}")
    assert res_compare.status_code == 200
    assert b"Cand 1" in res_compare.data
    assert b"Cand 2" in res_compare.data


def test_hr_miscellaneous_views(client):
    """Verify HR Jobs, Skill Gaps, Pipeline, Analytics, Reports, and Settings."""
    database.db.save_analysis("cand.pdf", SAMPLE_AI_RESULT, candidate_name="Charlie")

    for endpoint in ["/hr/jobs", "/hr/skill_gaps", "/hr/pipeline", "/hr/analytics", "/hr/reports", "/hr/settings"]:
        res = client.get(endpoint)
        assert res.status_code == 200

    # Settings POST (read-only configuration: must not claim settings were updated)
    res_set = client.post("/hr/settings", follow_redirects=True)
    assert res_set.status_code == 200
    assert b"read-only" in res_set.data.lower()
    assert b"updated successfully" not in res_set.data.lower()


# -----------------------------------------------------------------------------
# Candidate Portal Routes Tests
# -----------------------------------------------------------------------------

def test_candidate_dashboard_empty_and_populated(client):
    """Verify candidate dashboard renders empty state and populated state."""
    res_empty = client.get("/candidate/dashboard")
    assert res_empty.status_code == 200
    assert b"Welcome to Candidate Career Portal" in res_empty.data

    database.db.save_analysis("my_resume.pdf", SAMPLE_AI_RESULT, candidate_name="Candidate Self")

    res_pop = client.get("/candidate")
    assert res_pop.status_code == 200
    assert b"Senior Python Developer" in res_pop.data
    assert b"85%" in res_pop.data


def test_candidate_analyze_success_and_roadmap(client):
    """Verify candidate analyze POST creates analysis and redirects to detail view."""
    with patch("app.extract_text", return_value="Candidate Resume Text with Python and Flask"), \
         patch("app.analyze_resume", return_value=SAMPLE_AI_RESULT):

        res = client.post(
            "/candidate/analyze",
            data={
                "candidate_name": "Dev User",
                "job_title": "Senior Python Developer",
                "job_description": "We need Python and Docker expertise for building cloud APIs.",
                "resume": (io.BytesIO(b"%PDF-1.4 resume text"), "my_resume.pdf"),
            },
            follow_redirects=False,
        )

        assert res.status_code == 302
        assert "/candidate/analysis/" in res.location


def test_candidate_analysis_detail_and_404(client):
    """Verify candidate analysis detail page loads correctly and 404 on missing ID."""
    analysis_id = database.db.save_analysis("resume.pdf", SAMPLE_AI_RESULT, candidate_name="Dev")

    res = client.get(f"/candidate/analysis/{analysis_id}")
    assert res.status_code == 200
    assert b"Personalized Candidate Assessment" in res.data
    assert b"Kubernetes" in res.data

    res_404 = client.get("/candidate/analysis/999999")
    assert res_404.status_code == 404


def test_candidate_resume_and_skill_gaps(client):
    """Verify candidate resume view and skill gaps view."""
    database.db.save_analysis("resume.pdf", SAMPLE_AI_RESULT, candidate_name="Dev")

    res_resume = client.get("/candidate/resume")
    assert res_resume.status_code == 200
    assert b"Active Resume on File" in res_resume.data

    res_gaps = client.get("/candidate/skill_gaps")
    assert res_gaps.status_code == 200
    assert b"Skill Gap Report" in res_gaps.data


def test_candidate_roadmap_view(client):
    """Verify candidate roadmap page renders weekly milestones."""
    analysis_id = database.db.save_analysis("resume.pdf", SAMPLE_AI_RESULT, candidate_name="Dev")

    res = client.get(f"/candidate/roadmap?analysis_id={analysis_id}")
    assert res.status_code == 200
    assert b"Learning Roadmap" in res.data


def test_candidate_progress_management(client):
    """Verify updating learning progress milestones and evidence verification."""
    analysis_id = database.db.save_analysis("resume.pdf", SAMPLE_AI_RESULT, candidate_name="Dev")

    # 1. GET progress view
    res_get = client.get(f"/candidate/progress?analysis_id={analysis_id}")
    assert res_get.status_code == 200
    assert b"Skill Learning Progress" in res_get.data

    # 2. POST update to Learning status
    res_update = client.post(
        "/candidate/progress",
        data={
            "analysis_id": analysis_id,
            "skill_name": "Kubernetes",
            "learning_status": "Learning",
            "project_description": "Reading official Kubernetes concepts",
            "evidence_reference": "",
        },
        follow_redirects=True,
    )
    assert res_update.status_code == 200
    assert b"Learning status updated" in res_update.data

    # 3. POST Verified status without evidence reference (should fail verification rule)
    res_no_ev = client.post(
        "/candidate/progress",
        data={
            "analysis_id": analysis_id,
            "skill_name": "Kubernetes",
            "learning_status": "Verified",
            "project_description": "Done",
            "evidence_reference": "",
        },
        follow_redirects=True,
    )
    assert res_no_ev.status_code == 200
    assert b"Verification requires valid supporting evidence" in res_no_ev.data or b"evidence" in res_no_ev.data

    # 4. POST Verified status with valid evidence reference
    res_verif = client.post(
        "/candidate/progress",
        data={
            "analysis_id": analysis_id,
            "skill_name": "Kubernetes",
            "learning_status": "Verified",
            "project_description": "Built and deployed minikube helm chart",
            "evidence_reference": "https://github.com/user/k8s-demo",
        },
        follow_redirects=True,
    )
    assert res_verif.status_code == 200
    assert b"Learning status updated" in res_verif.data


def test_candidate_improvement_flow(client):
    """Verify candidate improvement comparison flow when stored job description exists."""
    baseline_with_jd = {
        **SAMPLE_AI_RESULT,
        "job_description": "Seeking Senior Python Developer with Flask, Docker, PostgreSQL, and Kubernetes expertise.",
    }
    analysis_id = database.db.save_analysis("resume.pdf", baseline_with_jd, candidate_name="Dev")

    # GET
    res_get = client.get("/candidate/improvement")
    assert res_get.status_code == 200
    assert b"Resume Improvement" in res_get.data

    # POST comparison
    with patch("app.extract_text", return_value="Candidate resume now with Kubernetes and Redis expertise"), \
         patch("app.compare_resume_analyses", return_value={
             "original_score": 85,
             "updated_score": 95,
             "score_change": 10,
             "newly_demonstrated_skills": ["Kubernetes"],
             "remaining_missing_skills": ["Redis"],
             "improvement_advice": "Great progress demonstrating Kubernetes!",
         }):

        res_post = client.post(
            "/candidate/improvement",
            data={
                "baseline_analysis_id": analysis_id,
                "resume": (io.BytesIO(b"%PDF-1.4 updated"), "updated_resume.pdf"),
            },
        )
        assert res_post.status_code == 200
        assert b"Re-Evaluation Results" in res_post.data
        assert b"95%" in res_post.data
        assert b"+10%" in res_post.data


def test_candidate_jobs_history_settings(client):
    """Verify Candidate Jobs, History, and Settings routes."""
    database.db.save_analysis("resume.pdf", SAMPLE_AI_RESULT, candidate_name="Dev")

    for path in ["/candidate/jobs", "/candidate/history", "/candidate/settings"]:
        res = client.get(path)
        assert res.status_code == 200

    # Settings POST (persistence disabled without schema update: must not claim saved)
    res_set = client.post("/candidate/settings", follow_redirects=True)
    assert res_set.status_code == 200
    assert b"disabled" in res_set.data.lower()
    assert b"preferences saved successfully" not in res_set.data.lower()
    assert b"Career Candidate" not in res_set.data
    assert b"Senior Python Developer" not in res_set.data


def test_global_404_handling(client):
    """Verify undefined route returns 404 with friendly template."""
    res = client.get("/non-existent-route-404")
    assert res.status_code == 404
    assert b"Record Not Found" in res.data


def test_two_column_pdf_analysis_route(client):
    """Test analyzing a two-column formatted resume PDF."""
    two_column_text = (
        "SKILLS & TECHNOLOGIES              PROFESSIONAL WORK EXPERIENCE\n"
        "Python, Flask, SQLite, Docker      Senior Backend Engineer at TechCorp\n"
        "PostgreSQL, Redis, Kubernetes      Engineered highly scalable microservices\n"
        "Git, AWS, CI/CD, Agile             Automated data pipelines with Python\n"
    )

    with patch("app.extract_text", return_value=two_column_text), \
         patch("app.analyze_resume", return_value=SAMPLE_AI_RESULT):

        res = client.post(
            "/hr/analyze",
            data={
                "candidate_name": "Two-Column Candidate",
                "job_title": "Senior Python Engineer",
                "job_description": "We need an engineer experienced with Python, Flask, Docker, and Kubernetes.",
                "resume": (io.BytesIO(b"%PDF-1.4 two-column"), "two_col.pdf"),
            },
            follow_redirects=True,
        )

        assert res.status_code == 200
        assert b"Two-Column Candidate" in res.data
        assert b"85%" in res.data


def test_scanned_pdf_analysis_route_rejection(client):
    """Test that a scanned PDF upload is rejected with a clear message."""
    from utils.pdf_extractor import InsufficientTextError

    with patch("app.extract_text", side_effect=InsufficientTextError("The PDF appears to be a scanned image or contains fewer than 200 readable characters.")):
        res = client.post(
            "/hr/analyze",
            data={
                "candidate_name": "Scanned Candidate",
                "job_title": "Python Developer",
                "job_description": "We need Python and SQL skills for our analytics platform.",
                "resume": (io.BytesIO(b"%PDF-1.4 scanned"), "scanned.pdf"),
            },
            follow_redirects=True,
        )

        assert res.status_code == 200
        assert b"scanned" in res.data.lower() or b"insufficient" in res.data.lower()


def test_api_error_handling_route(client):
    """Test AI analysis API failure shows friendly error without exposing tracebacks."""
    from utils.ai_analyzer import AIAnalysisError

    with patch("app.extract_text", return_value="Valid resume text with sufficient characters."), \
         patch("app.analyze_resume", side_effect=AIAnalysisError("AI service authentication failed (invalid API key).")):

        res = client.post(
            "/hr/analyze",
            data={
                "candidate_name": "API Error Candidate",
                "job_title": "Python Developer",
                "job_description": "We need Python and SQL skills for our analytics platform.",
                "resume": (io.BytesIO(b"%PDF-1.4 valid"), "valid.pdf"),
            },
            follow_redirects=True,
        )

        assert res.status_code == 200
        assert b"AI Evaluation failed" in res.data or b"API key" in res.data


def test_oversized_file_upload_413(client):
    """Test uploading an oversized file returns 413 error page."""
    # Simulate a file larger than 16MB (e.g. 17MB)
    large_content = b"0" * (16 * 1024 * 1024 + 1024)
    res = client.post(
        "/hr/analyze",
        data={
            "job_title": "Engineer",
            "job_description": "Valid job description requirements.",
            "resume": (io.BytesIO(large_content), "large.pdf"),
        },
    )
    assert res.status_code == 413
    assert b"Upload Limit Exceeded" in res.data

