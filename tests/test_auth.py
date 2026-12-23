"""Authentication & Role-Based Access Control (RBAC) Test Suite - Phase 6.

Covers all 15 required verification scenarios:
1. HR registration.
2. Candidate registration.
3. Duplicate email rejection (case-insensitive).
4. Invalid email rejection.
5. Password hashing (no plaintext storage).
6. Successful login (HR & Candidate).
7. Invalid login (non-existent email & wrong password).
8. Logout workflow & session invalidation.
9. Session handling & secure cookie attributes.
10. Unauthenticated route protection (redirects to /login).
11. HR route authorization (Candidate blocked from HR routes with 403).
12. Candidate route authorization (HR blocked from Candidate routes with 403).
13. Candidate ownership verification (Candidate A blocked from Candidate B analysis).
14. Unauthorized role modification prevention (server enforces role strictly).
15. Existing database data preservation across schema migration.

All tests run in isolated test databases without an external OpenAI API key.
"""

import io
import pytest
from werkzeug.security import check_password_hash

from app import app
import database.db
import database


SAMPLE_AI_RESULT = {
    "match_score": 88,
    "job_title": "Python Architect",
    "overall_summary": "Exceptional system design and Python expertise.",
    "experience_match": "7+ years demonstrated.",
    "education_match": "Verified.",
    "matched_skills": ["Python", "Flask", "Docker", "PostgreSQL"],
    "missing_skills": [
        {
            "skill": "Kubernetes",
            "category": "Tools",
            "priority": "High",
            "requirement_type": "Mandatory",
            "status": "Not demonstrated",
            "resume_evidence": "None",
            "recommendation": "Study k8s",
        }
    ],
    "suggestions": ["Add k8s project"],
}


@pytest.fixture
def auth_client(tmp_path, monkeypatch):
    """Fixture providing an isolated database and client with LOGIN_DISABLED = False."""
    test_db = str(tmp_path / "test_auth.db")
    database.db.init_db(test_db)

    # Re-route database connection to isolated temporary test DB
    monkeypatch.setattr(database.db, "DEFAULT_DB_PATH", test_db)
    monkeypatch.setattr(database, "DEFAULT_DB_PATH", test_db)

    monkeypatch.setitem(app.config, "TESTING", True)
    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", False)
    monkeypatch.setitem(app.config, "PUBLIC_DEMO_MODE", False)
    monkeypatch.setitem(app.config, "LOGIN_DISABLED", False)

    with app.test_client() as client:
        yield client, test_db


# -----------------------------------------------------------------------------
# 1. HR Registration
# -----------------------------------------------------------------------------

def test_hr_registration(auth_client):
    """Verify HR registration creates a valid user with role='hr' and organization."""
    client, test_db = auth_client

    res = client.post(
        "/register/hr",
        data={
            "full_name": "Sarah Recruiter",
            "organization_name": "TalentCorp Global",
            "email": "sarah@talentcorp.com",
            "password": "Password123!",
            "confirm_password": "Password123!",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"Recruiter account registered successfully" in res.data or b"Please sign in" in res.data

    user = database.db.get_user_by_email("sarah@talentcorp.com", db_path=test_db)
    assert user is not None
    assert user["full_name"] == "Sarah Recruiter"
    assert user["role"] == "hr"
    assert user["organization_name"] == "TalentCorp Global"
    assert user["is_active"] == 1


# -----------------------------------------------------------------------------
# 2. Candidate Registration
# -----------------------------------------------------------------------------

def test_candidate_registration(auth_client):
    """Verify Candidate registration creates a valid user with role='candidate'."""
    client, test_db = auth_client

    res = client.post(
        "/register/candidate",
        data={
            "full_name": "David Candidate",
            "email": "david@example.com",
            "password": "Password123!",
            "confirm_password": "Password123!",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"Candidate account registered successfully" in res.data or b"Please sign in" in res.data

    user = database.db.get_user_by_email("david@example.com", db_path=test_db)
    assert user is not None
    assert user["full_name"] == "David Candidate"
    assert user["role"] == "candidate"
    assert user["is_active"] == 1


# -----------------------------------------------------------------------------
# 3. Duplicate Email Rejection
# -----------------------------------------------------------------------------

def test_duplicate_email_rejection(auth_client):
    """Verify that registering with an existing email (case-insensitive) is rejected."""
    client, test_db = auth_client

    # First registration
    client.post(
        "/register/candidate",
        data={
            "full_name": "Original User",
            "email": "Duplicate@Example.com",
            "password": "Password123!",
            "confirm_password": "Password123!",
        },
    )

    # Second registration with lowercased email
    res2 = client.post(
        "/register/candidate",
        data={
            "full_name": "Copycat User",
            "email": "duplicate@example.com",
            "password": "Password123!",
            "confirm_password": "Password123!",
        },
        follow_redirects=True,
    )
    assert res2.status_code == 200
    assert b"already exists" in res2.data.lower()


# -----------------------------------------------------------------------------
# 4. Invalid Email Rejection
# -----------------------------------------------------------------------------

def test_invalid_email_rejection(auth_client):
    """Verify invalid email formats are caught and rejected."""
    client, _ = auth_client

    invalid_emails = ["not-an-email", "missing-domain@", "@no-user.com", "spaces in@mail.com"]
    for bad_email in invalid_emails:
        res = client.post(
            "/register/candidate",
            data={
                "full_name": "Test User",
                "email": bad_email,
                "password": "Password123!",
                "confirm_password": "Password123!",
            },
            follow_redirects=True,
        )
        assert res.status_code == 200
        assert b"valid email" in res.data.lower()


# -----------------------------------------------------------------------------
# 5. Password Hashing (No Plaintext)
# -----------------------------------------------------------------------------

def test_password_hashing_security(auth_client):
    """Verify passwords are never stored in plaintext and verify with check_password_hash."""
    client, test_db = auth_client

    raw_password = "SecretPassword987!"
    client.post(
        "/register/candidate",
        data={
            "full_name": "Security Tester",
            "email": "secure@example.com",
            "password": raw_password,
            "confirm_password": raw_password,
        },
    )

    user = database.db.get_user_by_email("secure@example.com", db_path=test_db)
    assert user is not None
    assert user["password_hash"] != raw_password
    assert raw_password not in user["password_hash"]
    # Must correctly verify with check_password_hash
    assert check_password_hash(user["password_hash"], raw_password)
    assert not check_password_hash(user["password_hash"], "WrongPassword")


# -----------------------------------------------------------------------------
# 6. Successful Login (HR & Candidate)
# -----------------------------------------------------------------------------

def test_successful_login_hr_and_candidate(auth_client):
    """Verify successful login for HR redirects to HR dashboard, Candidate to Candidate dashboard."""
    client, _ = auth_client

    # Create HR & Candidate accounts
    client.post(
        "/register/hr",
        data={
            "full_name": "Recruiter One",
            "organization_name": "Acme Inc",
            "email": "hr1@acme.com",
            "password": "Password123!",
            "confirm_password": "Password123!",
        },
    )
    client.post(
        "/register/candidate",
        data={
            "full_name": "Candidate One",
            "email": "cand1@gmail.com",
            "password": "Password123!",
            "confirm_password": "Password123!",
        },
    )

    # 1. Login HR -> redirects to /hr/dashboard
    res_hr = client.post(
        "/login",
        data={"email": "hr1@acme.com", "password": "Password123!"},
        follow_redirects=False,
    )
    assert res_hr.status_code == 302
    assert "/hr/dashboard" in res_hr.location

    # Verify session has HR role
    with client.session_transaction() as sess:
        assert sess.get("user_role") == "hr"
        assert sess.get("user_email") == "hr1@acme.com"

    # 2. Login Candidate -> redirects to /candidate/dashboard
    res_cand = client.post(
        "/login",
        data={"email": "cand1@gmail.com", "password": "Password123!"},
        follow_redirects=False,
    )
    assert res_cand.status_code == 302
    assert "/candidate/dashboard" in res_cand.location

    with client.session_transaction() as sess:
        assert sess.get("user_role") == "candidate"
        assert sess.get("user_email") == "cand1@gmail.com"


# -----------------------------------------------------------------------------
# 7. Invalid Login (Generic Error, No Enumeration)
# -----------------------------------------------------------------------------

def test_invalid_login_handling(auth_client):
    """Verify invalid email or password produces generic error message."""
    client, _ = auth_client

    # Registered user
    client.post(
        "/register/candidate",
        data={
            "full_name": "Real User",
            "email": "real@example.com",
            "password": "Password123!",
            "confirm_password": "Password123!",
        },
    )

    # 1. Non-existent email
    res1 = client.post(
        "/login",
        data={"email": "ghost@example.com", "password": "Password123!"},
        follow_redirects=True,
    )
    assert res1.status_code == 200
    assert b"Invalid email or password" in res1.data

    # 2. Real email with wrong password
    res2 = client.post(
        "/login",
        data={"email": "real@example.com", "password": "WrongPassword999!"},
        follow_redirects=True,
    )
    assert res2.status_code == 200
    assert b"Invalid email or password" in res2.data


# -----------------------------------------------------------------------------
# 8. Logout Workflow
# -----------------------------------------------------------------------------

def test_logout_workflow(auth_client):
    """Verify logging out invalidates session and redirects to login."""
    client, _ = auth_client

    client.post(
        "/register/candidate",
        data={
            "full_name": "Logout Tester",
            "email": "logout@test.com",
            "password": "Password123!",
            "confirm_password": "Password123!",
        },
    )
    client.post("/login", data={"email": "logout@test.com", "password": "Password123!"})

    # Verify session active
    with client.session_transaction() as sess:
        assert sess.get("user_id") is not None

    # Call logout
    res_logout = client.get("/logout", follow_redirects=True)
    assert res_logout.status_code == 200
    assert b"signed out successfully" in res_logout.data.lower() or b"logged out" in res_logout.data.lower()

    # Session must be completely empty
    with client.session_transaction() as sess:
        assert sess.get("user_id") is None
        assert sess.get("user_role") is None


# -----------------------------------------------------------------------------
# 9. Session Handling & Cookie Security
# -----------------------------------------------------------------------------

def test_session_handling_and_cookies(auth_client):
    """Verify session attributes and cookie settings."""
    client, _ = auth_client

    assert app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert app.config["SESSION_COOKIE_SAMESITE"] == "Lax"

    client.post(
        "/register/candidate",
        data={
            "full_name": "Cookie Tester",
            "email": "cookie@test.com",
            "password": "Password123!",
            "confirm_password": "Password123!",
        },
    )
    client.post("/login", data={"email": "cookie@test.com", "password": "Password123!"})

    with client.session_transaction() as sess:
        assert sess["user_name"] == "Cookie Tester"
        assert sess["user_email"] == "cookie@test.com"
        assert sess["user_role"] == "candidate"
        assert sess.permanent is True


# -----------------------------------------------------------------------------
# 10. Unauthenticated Route Protection
# -----------------------------------------------------------------------------

def test_unauthenticated_route_protection(auth_client):
    """Verify unauthenticated requests to protected HR and Candidate routes redirect to /login."""
    client, _ = auth_client

    protected_routes = [
        "/hr/dashboard",
        "/hr/analyze",
        "/hr/candidates",
        "/hr/compare",
        "/hr/jobs",
        "/candidate/dashboard",
        "/candidate/resume",
        "/candidate/analyze",
        "/candidate/roadmap",
        "/candidate/progress",
        "/candidate/history",
    ]

    for route in protected_routes:
        res = client.get(route, follow_redirects=False)
        assert res.status_code == 302
        assert "/login" in res.location


# -----------------------------------------------------------------------------
# 11. HR Route Authorization (Candidate Blocked from HR Routes)
# -----------------------------------------------------------------------------

def test_candidate_cannot_access_hr_routes(auth_client):
    """Verify Candidate user cannot access HR routes (returns 403 Forbidden)."""
    client, _ = auth_client

    # Register and log in as candidate
    client.post(
        "/register/candidate",
        data={
            "full_name": "Candidate Attacker",
            "email": "cand_attack@test.com",
            "password": "Password123!",
            "confirm_password": "Password123!",
        },
    )
    client.post("/login", data={"email": "cand_attack@test.com", "password": "Password123!"})

    hr_endpoints = [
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
    ]

    for endpoint in hr_endpoints:
        res = client.get(endpoint)
        assert res.status_code == 403
        assert b"Access Denied" in res.data or b"403" in res.data


# -----------------------------------------------------------------------------
# 12. Candidate Route Authorization (HR Blocked from Candidate Routes)
# -----------------------------------------------------------------------------

def test_hr_cannot_access_candidate_personal_routes(auth_client):
    """Verify HR user cannot access Candidate personal routes (returns 403 Forbidden)."""
    client, _ = auth_client

    # Register and log in as HR
    client.post(
        "/register/hr",
        data={
            "full_name": "HR Recruiter",
            "organization_name": "Corporate Inc",
            "email": "hr_user@corp.com",
            "password": "Password123!",
            "confirm_password": "Password123!",
        },
    )
    client.post("/login", data={"email": "hr_user@corp.com", "password": "Password123!"})

    candidate_endpoints = [
        "/candidate/dashboard",
        "/candidate/resume",
        "/candidate/analyze",
        "/candidate/roadmap",
        "/candidate/progress",
        "/candidate/improvement",
        "/candidate/history",
        "/candidate/settings",
    ]

    for endpoint in candidate_endpoints:
        res = client.get(endpoint)
        assert res.status_code == 403
        assert b"Access Denied" in res.data or b"403" in res.data


# -----------------------------------------------------------------------------
# 13. Candidate Record Ownership Verification
# -----------------------------------------------------------------------------

def test_candidate_record_ownership_verification(auth_client):
    """Verify Candidate A cannot view or manipulate Candidate B's analysis."""
    client, test_db = auth_client

    # 1. Candidate A registration
    id_a = database.db.create_user("Candidate A", "cand_a@test.com", "hash", role="candidate", db_path=test_db)
    # 2. Candidate B registration
    id_b = database.db.create_user("Candidate B", "cand_b@test.com", "hash", role="candidate", db_path=test_db)

    # 3. Create analysis belonging to Candidate B
    analysis_b_id = database.db.save_analysis(
        resume_name="cand_b_resume.pdf",
        result=SAMPLE_AI_RESULT,
        candidate_name="Candidate B",
        user_id=id_b,
        db_path=test_db,
    )

    # 4. Log in as Candidate A via session
    with client.session_transaction() as sess:
        sess["user_id"] = id_a
        sess["user_name"] = "Candidate A"
        sess["user_email"] = "cand_a@test.com"
        sess["user_role"] = "candidate"

    # Candidate A attempts to access Candidate B's analysis
    res_b = client.get(f"/candidate/analysis/{analysis_b_id}")
    assert res_b.status_code == 403
    assert b"Access Denied" in res_b.data or b"403" in res_b.data

    # Candidate A attempts to update Candidate B's progress
    res_update_b = client.post(
        "/candidate/progress",
        data={
            "analysis_id": analysis_b_id,
            "skill_name": "Kubernetes",
            "learning_status": "Learning",
        },
    )
    assert res_update_b.status_code == 403


# -----------------------------------------------------------------------------
# 14. Unauthorized Role Modification Prevention
# -----------------------------------------------------------------------------

def test_unauthorized_role_modification_prevention(auth_client):
    """Verify server enforces role strictly and user cannot spoof role in request."""
    client, test_db = auth_client

    # Candidate attempts to inject role="hr" during candidate registration
    client.post(
        "/register/candidate",
        data={
            "full_name": "Spoofer User",
            "email": "spoofer@test.com",
            "password": "Password123!",
            "confirm_password": "Password123!",
            "role": "hr",  # Maliciously injected field
        },
    )

    user = database.db.get_user_by_email("spoofer@test.com", db_path=test_db)
    assert user is not None
    # Must strictly be 'candidate'
    assert user["role"] == "candidate"


# -----------------------------------------------------------------------------
# 15. Existing Database Data Preservation
# -----------------------------------------------------------------------------

def test_existing_database_data_preservation(tmp_path):
    """Verify existing database analyses and skill gaps are preserved across schema migration."""
    db_file = str(tmp_path / "legacy_migration.db")

    # 1. Initialize DB with existing tables and records
    database.db.init_db(db_file)
    analysis_id = database.db.save_analysis(
        resume_name="legacy_candidate.pdf",
        result=SAMPLE_AI_RESULT,
        candidate_name="Legacy Candidate",
        db_path=db_file,
    )

    # 2. Run init_db again (safe migration)
    database.db.init_db(db_file)

    # 3. Verify records still exist intact
    retrieved = database.db.get_analysis(analysis_id, db_path=db_file)
    assert retrieved is not None
    assert retrieved["candidate_name"] == "Legacy Candidate"
    assert retrieved["match_score"] == 88
    assert len(retrieved["skill_gaps"]) == 1
    assert retrieved["skill_gaps"][0]["skill_name"] == "Kubernetes"
    assert retrieved.get("user_id") is None  # Safe nullable backward compatibility
