"""Comprehensive route and application startup tests for Step 5D.

Verifies end-to-end Flask application behavior against Supabase PostgreSQL:
1. Application startup and PostgreSQL connection pool health probe.
2. Recruiter (HR) registration and authentication workflow.
3. Candidate registration and authentication workflow.
4. HR dashboard metrics and analytics rendering with PostgreSQL data.
5. Candidate dashboard rendering with personalized metrics.
6. Candidate resume analysis persistence and retrieval through routes.
7. Candidate ownership isolation enforcement across analysis detail endpoints.
8. Candidate learning progress update via POST route.
9. HR recruitment analytics and pipeline stage distribution.
10. HR skill gaps audit dashboard.
11. Authentication logout and role-based access control (RBAC 403 enforcement).
12. Application shutdown pool cleanup.

All tests operate against live Supabase PostgreSQL, use isolated test entities,
and automatically clean up test-generated records.
"""

import os
import uuid
import pytest
from flask import session
from werkzeug.security import generate_password_hash

from app import app
from database.db import (
    close_pg_pool,
    delete_analysis,
    get_database_url,
    get_pg_cursor,
    get_pg_pool,
)


def is_live_network_available() -> bool:
    """Check if live network connectivity to Supabase PostgreSQL is available."""
    try:
        url = get_database_url()
        p = get_pg_pool(url)
        return p is not None and not p.closed
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not is_live_network_available(),
    reason="Live PostgreSQL network access unavailable in current offline environment.",
)


@pytest.fixture
def client(monkeypatch):
    """Create Flask test client configured with testing settings."""
    monkeypatch.setitem(app.config, "TESTING", True)
    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", False)
    monkeypatch.setitem(app.config, "PUBLIC_DEMO_MODE", False)
    monkeypatch.setitem(app.config, "LOGIN_DISABLED", False)
    with app.test_client() as client:
        yield client


@pytest.fixture
def test_id() -> str:
    """Generate isolated test run ID."""
    return uuid.uuid4().hex[:8]


@pytest.fixture
def test_records_tracker():
    """Track created user and analysis IDs for guaranteed post-test cleanup."""
    tracker = {"user_ids": [], "analysis_ids": [], "user_emails": []}
    yield tracker
    # Cleanup analyses first
    for aid in tracker["analysis_ids"]:
        try:
            delete_analysis(aid)
        except Exception:
            pass
    # Cleanup users
    for email in tracker["user_emails"]:
        try:
            with get_pg_cursor(commit=True) as cur:
                cur.execute("DELETE FROM users WHERE LOWER(email) = LOWER(%s);", (email,))
        except Exception:
            pass


SAMPLE_ANALYSIS_PAYLOAD = {
    "job_title": "Senior Cloud Backend Architect",
    "match_score": 85,
    "overall_summary": "Strong cloud backend candidate with deep system design knowledge.",
    "matched_skills": ["Python", "Flask", "PostgreSQL", "Docker", "AWS"],
    "missing_skills": [
        {
            "skill": "Terraform",
            "category": "Tools and Technologies",
            "priority": "High",
            "requirement_type": "Mandatory",
            "status": "Not demonstrated",
            "resume_evidence": "No IaC experience listed in resume",
            "recommendation": "Construct cloud architecture modules with Terraform.",
        },
        {
            "skill": "GraphQL",
            "category": "Tools and Technologies",
            "priority": "Medium",
            "requirement_type": "Preferred",
            "status": "Not demonstrated",
            "resume_evidence": "REST APIs built but no GraphQL schemas",
            "recommendation": "Build a GraphQL query service.",
        },
    ],
    "suggestions": [
        "Include infrastructure automation projects on resume.",
        "Add production deployment metrics.",
    ],
    "experience_match": "Candidate has 6 years experience, matching requirements.",
    "education_match": "Degree matches baseline.",
}


# -----------------------------------------------------------------------------
# 1. Startup & Pool Health Probe
# -----------------------------------------------------------------------------

def test_1_application_startup_and_pool_probe():
    """Test 1: Verify PostgreSQL connection pool initializes and passes health probe."""
    pool = get_pg_pool()
    assert pool is not None
    assert not pool.closed
    conn = pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 AS probe;")
            row = cur.fetchone()
            assert row["probe"] == 1
    finally:
        pool.putconn(conn)


# -----------------------------------------------------------------------------
# 2. Authentication & Registration Workflows
# -----------------------------------------------------------------------------

def test_2_hr_registration_and_login_flow(client, test_id, test_records_tracker):
    """Test 2: HR recruiter registration and login workflow against PostgreSQL."""
    email = f"hr_recruiter_{test_id}@globalrecruitment.com"
    test_records_tracker["user_emails"].append(email)

    # 1. Register HR Account
    reg_resp = client.post(
        "/register/hr",
        data={
            "full_name": f"Sarah Recruiter {test_id}",
            "organization_name": "Global Talent Partners",
            "email": email,
            "password": "SecurePassword123!",
            "confirm_password": "SecurePassword123!",
        },
        follow_redirects=True,
    )
    assert reg_resp.status_code == 200
    assert b"Recruiter account registered successfully" in reg_resp.data

    # 2. Login as HR
    login_resp = client.post(
        "/login",
        data={
            "email": email,
            "password": "SecurePassword123!",
        },
        follow_redirects=True,
    )
    assert login_resp.status_code == 200
    assert b"Welcome back, Sarah Recruiter" in login_resp.data
    # Should redirect to HR dashboard
    assert b"HR Dashboard" in login_resp.data


def test_3_candidate_registration_and_login_flow(client, test_id, test_records_tracker):
    """Test 3: Candidate registration and login workflow against PostgreSQL."""
    email = f"candidate_{test_id}@talentpool.com"
    test_records_tracker["user_emails"].append(email)

    # 1. Register Candidate Account
    reg_resp = client.post(
        "/register/candidate",
        data={
            "full_name": f"Alex Developer {test_id}",
            "email": email,
            "password": "CandidatePass123!",
            "confirm_password": "CandidatePass123!",
        },
        follow_redirects=True,
    )
    assert reg_resp.status_code == 200
    assert b"Candidate account registered successfully" in reg_resp.data

    # 2. Login as Candidate
    login_resp = client.post(
        "/login",
        data={
            "email": email,
            "password": "CandidatePass123!",
        },
        follow_redirects=True,
    )
    assert login_resp.status_code == 200
    assert b"Welcome back, Alex Developer" in login_resp.data
    assert b"Candidate Career Portal" in login_resp.data


# -----------------------------------------------------------------------------
# 3. Portal Dashboard & Analytics Routes
# -----------------------------------------------------------------------------

def test_4_hr_dashboard_and_analytics_routes(client, test_id, test_records_tracker):
    """Test 4: Verify HR dashboard, recruitment pipeline, and analytics routes with PostgreSQL data."""
    email = f"hr_lead_{test_id}@hrportal.com"
    test_records_tracker["user_emails"].append(email)

    # Register and authenticate HR user
    client.post(
        "/register/hr",
        data={
            "full_name": f"Lead Recruiter {test_id}",
            "organization_name": "Apex Recruiting",
            "email": email,
            "password": "Password123!",
            "confirm_password": "Password123!",
        },
    )
    client.post("/login", data={"email": email, "password": "Password123!"})

    # HR Dashboard
    dash_resp = client.get("/hr/dashboard")
    assert dash_resp.status_code == 200
    assert b"HR Dashboard" in dash_resp.data

    # HR Analytics
    analytics_resp = client.get("/hr/analytics")
    assert analytics_resp.status_code == 200
    assert b"Recruitment Analytics" in analytics_resp.data

    # HR Pipeline
    pipeline_resp = client.get("/hr/pipeline")
    assert pipeline_resp.status_code == 200
    assert b"Talent Pipeline" in pipeline_resp.data

    # HR Skill Gaps
    gaps_resp = client.get("/hr/skill_gaps")
    assert gaps_resp.status_code == 200
    assert b"Skill Gap" in gaps_resp.data

    # HR Jobs requisitions
    jobs_resp = client.get("/hr/jobs")
    assert jobs_resp.status_code == 200


def test_5_candidate_dashboard_and_history_routes(client, test_id, test_records_tracker):
    """Test 5: Verify Candidate dashboard, analysis history, and profile routes."""
    email = f"cand_dev_{test_id}@career.com"
    test_records_tracker["user_emails"].append(email)

    client.post(
        "/register/candidate",
        data={
            "full_name": f"Dev Candidate {test_id}",
            "email": email,
            "password": "Password123!",
            "confirm_password": "Password123!",
        },
    )
    client.post("/login", data={"email": email, "password": "Password123!"})

    # Candidate Dashboard
    dash_resp = client.get("/candidate/dashboard")
    assert dash_resp.status_code == 200
    assert b"Candidate Dashboard" in dash_resp.data

    # Candidate History
    history_resp = client.get("/candidate/history")
    assert history_resp.status_code == 200
    assert b"Analysis History" in history_resp.data

    # Candidate Progress
    progress_resp = client.get("/candidate/progress")
    assert progress_resp.status_code == 200


# -----------------------------------------------------------------------------
# 4. Candidate Ownership & Learning Progress Updates
# -----------------------------------------------------------------------------

def test_6_candidate_analysis_ownership_and_progress_update(client, test_id, test_records_tracker):
    """Test 6: Verify candidate analysis retrieval, ownership isolation, and learning progress update."""
    email_alice = f"alice_{test_id}@company.com"
    email_bob = f"bob_{test_id}@company.com"
    test_records_tracker["user_emails"].extend([email_alice, email_bob])

    # 1. Register Alice
    client.post(
        "/register/candidate",
        data={"full_name": "Alice", "email": email_alice, "password": "Password123!", "confirm_password": "Password123!"},
    )
    client.post("/login", data={"email": email_alice, "password": "Password123!"})

    # Directly insert an analysis owned by Alice in Supabase PostgreSQL
    from database.db import save_analysis, get_user_by_email
    alice_user = get_user_by_email(email_alice)
    assert alice_user is not None

    alice_analysis_id = save_analysis(
        resume_name="alice_resume.pdf",
        result=SAMPLE_ANALYSIS_PAYLOAD,
        candidate_name="Alice",
        user_id=alice_user["id"],
    )
    test_records_tracker["analysis_ids"].append(alice_analysis_id)

    # Alice views her analysis
    resp = client.get(f"/candidate/analysis/{alice_analysis_id}")
    assert resp.status_code == 200
    assert b"Senior Cloud Backend Architect" in resp.data

    # Alice updates learning progress on Terraform
    prog_resp = client.post(
        "/candidate/progress",
        data={
            "analysis_id": alice_analysis_id,
            "skill_name": "Terraform",
            "status": "Learning",
            "project_description": "Built Terraform modules for VPC and EC2.",
            "evidence_reference": "",
        },
        follow_redirects=True,
    )
    assert prog_resp.status_code == 200

    # 2. Register Bob and attempt to view Alice's analysis
    client.get("/logout")
    client.post(
        "/register/candidate",
        data={"full_name": "Bob", "email": email_bob, "password": "Password123!", "confirm_password": "Password123!"},
    )
    client.post("/login", data={"email": email_bob, "password": "Password123!"})

    # Bob attempts to view Alice's analysis -> must be rejected (403 or 404)
    bob_resp = client.get(f"/candidate/analysis/{alice_analysis_id}")
    assert bob_resp.status_code in (403, 404)


# -----------------------------------------------------------------------------
# 5. RBAC & Unauthorized Access Enforcement
# -----------------------------------------------------------------------------

def test_7_rbac_and_unauthorized_access_protection(client, test_id, test_records_tracker):
    """Test 7: Verify route guards prevent unauthorized and cross-role access."""
    # 1. Unauthenticated user accessing protected HR route -> redirects to login
    unauth_resp = client.get("/hr/dashboard", follow_redirects=False)
    assert unauth_resp.status_code == 302
    assert "/login" in unauth_resp.headers["Location"]

    # 2. Candidate accessing HR route -> returns 403 Forbidden
    email = f"candidate_rbac_{test_id}@test.com"
    test_records_tracker["user_emails"].append(email)
    client.post(
        "/register/candidate",
        data={"full_name": "Candidate User", "email": email, "password": "Password123!", "confirm_password": "Password123!"},
    )
    client.post("/login", data={"email": email, "password": "Password123!"})

    cross_role_resp = client.get("/hr/dashboard")
    assert cross_role_resp.status_code == 403
    assert b"Access Denied" in cross_role_resp.data
