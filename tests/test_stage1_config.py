"""Stage 1 Configuration, Security, Settings & Validation Tests.

Covers all Stage 1 requirements:
1. Secret key resolution (strict production requirement, non-static dev fallback).
2. PUBLIC_DEMO_MODE resolution (defaults False in production, True in dev).
3. Direct HR & Candidate portal access when PUBLIC_DEMO_MODE is enabled.
4. Login redirect and RBAC 403 enforcement when PUBLIC_DEMO_MODE is disabled.
5. Honest HR & Candidate settings behavior and accurate database backend display.
6. Job description validation at exact 49-char and 50-char boundaries.
"""

import io
from unittest.mock import patch
import pytest

from app import (
    app,
    resolve_public_demo_mode,
    resolve_secret_key,
)
import database
import database.db
from utils.ai_analyzer import MIN_JOB_DESCRIPTION_CHARS


SAMPLE_RESULT = {
    "match_score": 82,
    "job_title": "Backend Engineer",
    "matched_skills": ["Python", "Flask"],
    "missing_skills": [],
    "suggestions": ["Add metrics.", "Quantify impact.", "Show architecture."],
    "experience_match": "Good fit.",
    "education_match": "Verified.",
    "overall_summary": "Solid candidate.",
}


@pytest.fixture
def isolated_client(tmp_path, monkeypatch):
    """Isolated SQLite test client with clean config restoration."""
    test_db = str(tmp_path / "stage1_test.db")
    database.db.init_db(test_db)
    monkeypatch.setattr(database.db, "DEFAULT_DB_PATH", test_db)
    monkeypatch.setattr(database, "DEFAULT_DB_PATH", test_db)
    monkeypatch.setitem(app.config, "TESTING", True)
    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", False)
    with app.test_client() as client:
        yield client, test_db


# -----------------------------------------------------------------------------
# 1. Secret Key Configuration Tests
# -----------------------------------------------------------------------------

def test_secret_key_required_in_production():
    """Verify production refuses missing or placeholder SECRET_KEY values."""
    with pytest.raises(RuntimeError):
        resolve_secret_key({"FLASK_ENV": "production"})

    with pytest.raises(RuntimeError):
        resolve_secret_key({"FLASK_ENV": "production", "SECRET_KEY": "dev-secret-key-change-in-prod"})

    with pytest.raises(RuntimeError):
        resolve_secret_key({"FLASK_ENV": "production", "SECRET_KEY": "your_secret_key_here"})

    prod_key = "a" * 64
    assert resolve_secret_key({"FLASK_ENV": "production", "SECRET_KEY": prod_key}) == prod_key


def test_secret_key_dev_fallback_is_random_and_not_predictable():
    """Verify local dev generates ephemeral random keys instead of static literal."""
    key1 = resolve_secret_key({"FLASK_ENV": "development"})
    key2 = resolve_secret_key({})
    assert key1 != "dev-secret-key-change-in-prod"
    assert len(key1) >= 32
    assert key1 != key2


# -----------------------------------------------------------------------------
# 2. PUBLIC_DEMO_MODE Configuration & Enforcement Tests
# -----------------------------------------------------------------------------

def test_public_demo_mode_resolution():
    """Verify PUBLIC_DEMO_MODE defaults to False in production and True in local dev."""
    assert resolve_public_demo_mode({"FLASK_ENV": "production"}) is False
    assert resolve_public_demo_mode({"FLASK_ENV": "production", "PUBLIC_DEMO_MODE": "false"}) is False
    assert resolve_public_demo_mode({"FLASK_ENV": "production", "PUBLIC_DEMO_MODE": "true"}) is True
    # Production must not accidentally disable auth via legacy LOGIN_DISABLED alone
    assert resolve_public_demo_mode({"FLASK_ENV": "production", "LOGIN_DISABLED": "true"}) is False

    # Local development defaults
    assert resolve_public_demo_mode({}) is True
    assert resolve_public_demo_mode({"PUBLIC_DEMO_MODE": "false"}) is False
    assert resolve_public_demo_mode({"PUBLIC_DEMO_MODE": "true"}) is True


def test_direct_portal_access_when_demo_mode_enabled(isolated_client, monkeypatch):
    """Verify HR and Candidate portals open directly when PUBLIC_DEMO_MODE is enabled."""
    client, _ = isolated_client
    monkeypatch.setitem(app.config, "PUBLIC_DEMO_MODE", True)

    assert client.get("/hr/dashboard", follow_redirects=False).status_code == 200
    assert client.get("/candidate/dashboard", follow_redirects=False).status_code == 200


def test_auth_and_rbac_enforced_when_demo_mode_disabled(isolated_client, monkeypatch):
    """Verify login redirect and role enforcement are restored when PUBLIC_DEMO_MODE is False."""
    client, _ = isolated_client
    monkeypatch.setitem(app.config, "PUBLIC_DEMO_MODE", False)

    # Unauthenticated requests redirect to /login
    hr_res = client.get("/hr/dashboard", follow_redirects=False)
    assert hr_res.status_code == 302
    assert "/login" in hr_res.location

    cand_res = client.get("/candidate/dashboard", follow_redirects=False)
    assert cand_res.status_code == 302
    assert "/login" in cand_res.location

    # Register and sign in as Candidate -> HR routes return 403
    client.post(
        "/register/candidate",
        data={
            "full_name": "Demo Disabled Candidate",
            "email": "cand_rbac@test.com",
            "password": "Password123!",
            "confirm_password": "Password123!",
        },
    )
    client.post("/login", data={"email": "cand_rbac@test.com", "password": "Password123!"})
    assert client.get("/candidate/dashboard").status_code == 200
    assert client.get("/hr/dashboard").status_code == 403

    # Sign out, register and sign in as HR -> Candidate routes return 403
    client.get("/logout")
    client.post(
        "/register/hr",
        data={
            "full_name": "Demo Disabled HR",
            "organization_name": "Org Inc",
            "email": "hr_rbac@test.com",
            "password": "Password123!",
            "confirm_password": "Password123!",
        },
    )
    client.post("/login", data={"email": "hr_rbac@test.com", "password": "Password123!"})
    assert client.get("/hr/dashboard").status_code == 200
    assert client.get("/candidate/dashboard").status_code == 403


# -----------------------------------------------------------------------------
# 3. Settings & Database Display Tests
# -----------------------------------------------------------------------------

def test_hr_and_candidate_settings_honest_behavior_and_db_display(isolated_client, monkeypatch):
    """Verify settings display accurate runtime backend and never fake persistence."""
    client, _ = isolated_client
    monkeypatch.setitem(app.config, "PUBLIC_DEMO_MODE", True)
    monkeypatch.setenv("MODEL_NAME", "openai/gpt-oss-120b")

    # With isolated SQLite test fixture
    hr_get = client.get("/hr/settings")
    assert hr_get.status_code == 200
    assert b"openai/gpt-oss-120b" in hr_get.data
    assert b"SQLite 3" in hr_get.data
    assert b"16 Megabytes" in hr_get.data

    hr_post = client.post("/hr/settings", follow_redirects=True)
    assert hr_post.status_code == 200
    assert b"read-only" in hr_post.data.lower()
    assert b"updated successfully" not in hr_post.data.lower()

    cand_get = client.get("/candidate/settings")
    assert cand_get.status_code == 200
    assert b"Preference Saving Disabled" in cand_get.data
    assert b"Career Candidate" not in cand_get.data
    assert b"Senior Python Developer" not in cand_get.data

    cand_post = client.post("/candidate/settings", follow_redirects=True)
    assert cand_post.status_code == 200
    assert b"disabled" in cand_post.data.lower()
    assert b"preferences saved successfully" not in cand_post.data.lower()

    # Simulate active PostgreSQL mode -> no stale SQLite wording on settings/gateway
    with patch("app._should_use_sqlite", return_value=False):
        gateway = client.get("/")
        assert gateway.status_code == 200
        assert b"Supabase PostgreSQL Persistence" in gateway.data
        assert b"Local SQLite Persistence" not in gateway.data

        hr_pg = client.get("/hr/settings")
        assert b"PostgreSQL (Supabase Managed, SSL Enforced)" in hr_pg.data
        assert b"database/resume_analyzer.db" not in hr_pg.data

        cand_pg = client.get("/candidate/settings")
        assert b"PostgreSQL (Supabase Managed, SSL Enforced)" in cand_pg.data
        assert b"private local SQLite database" not in cand_pg.data.lower()


# -----------------------------------------------------------------------------
# 4. Job Description Boundary Validation (49 vs 50 chars)
# -----------------------------------------------------------------------------

@pytest.mark.parametrize("route_path", ["/hr/analyze", "/candidate/analyze"])
def test_job_description_validation_49_vs_50_chars(isolated_client, monkeypatch, route_path):
    """Verify route validation enforces exact MIN_JOB_DESCRIPTION_CHARS (50)."""
    client, _ = isolated_client
    monkeypatch.setitem(app.config, "PUBLIC_DEMO_MODE", True)
    assert MIN_JOB_DESCRIPTION_CHARS == 50

    jd_49 = "x" * 49
    jd_50 = "x" * 50

    with patch("app.extract_text", return_value="Valid resume text exceeding 200 characters " * 6) as mock_ext, \
         patch("app.analyze_resume", return_value=SAMPLE_RESULT) as mock_ai:

        # 49 chars must be rejected cleanly before calling PDF/AI
        res_49 = client.post(
            route_path,
            data={
                "job_title": "Backend Engineer",
                "job_description": jd_49,
                "resume": (io.BytesIO(b"%PDF-1.4 resume"), "resume.pdf"),
            },
            follow_redirects=True,
        )
        assert res_49.status_code == 200
        assert b"minimum 50 characters required" in res_49.data.lower()
        assert mock_ext.call_count == 0
        assert mock_ai.call_count == 0

        # 50 chars must be accepted and invoke extraction + AI analysis
        res_50 = client.post(
            route_path,
            data={
                "job_title": "Backend Engineer",
                "job_description": jd_50,
                "resume": (io.BytesIO(b"%PDF-1.4 resume"), "resume.pdf"),
            },
            follow_redirects=False,
        )
        assert res_50.status_code == 302
        assert mock_ext.call_count == 1
        assert mock_ai.call_count == 1
