"""Stage 2 Centralized Configuration & Magic Number Cleanup Tests.

Covers:
1. Configurable PDF upload limits (MAX_UPLOAD_MB / MAX_CONTENT_LENGTH) across routes and templates.
2. Session lifetime configuration (SESSION_LIFETIME_HOURS / PERMANENT_SESSION_LIFETIME).
3. Password (min 8) and email (max 120) boundary validation and template consistency.
4. PostgreSQL connection pool configuration and invalid environment value handling.
5. Centralized pagination/query limit constants and route wiring.
6. Centralized Groq AI model, base URL, and temperature configuration.
"""

from datetime import timedelta
import io
import json
from unittest.mock import MagicMock, patch
import pytest

import app as app_module
from app import (
    CANDIDATE_DASHBOARD_HISTORY_LIMIT,
    CANDIDATE_FULL_HISTORY_LIMIT,
    CANDIDATE_WORKSPACE_ANALYSES_LIMIT,
    DEFAULT_MAX_UPLOAD_MB,
    DEFAULT_SESSION_LIFETIME_HOURS,
    HR_ANALYTICS_TOP_GAPS_LIMIT,
    HR_CANDIDATES_PAGE_LIMIT,
    HR_COMPARE_CANDIDATES_LIMIT,
    HR_DASHBOARD_GAP_LIMIT,
    HR_DASHBOARD_RECENT_LIMIT,
    HR_REPORTS_LIMIT,
    HR_SKILL_GAPS_HIGH_LIMIT,
    HR_SKILL_GAPS_TOTAL_LIMIT,
    MAX_EMAIL_LENGTH,
    MIN_PASSWORD_LENGTH,
    app,
    is_valid_email,
    is_valid_password,
    resolve_max_upload_mb,
    resolve_session_lifetime_hours,
)
import database
import database.db
from database.db import (
    DEFAULT_PG_CONNECT_TIMEOUT,
    DEFAULT_PG_POOL_MAX_CONN,
    DEFAULT_PG_POOL_MIN_CONN,
    PG_SSL_MODE,
    resolve_pg_pool_config,
)
from utils.ai_analyzer import (
    DEFAULT_MODEL,
    DEFAULT_TEMPERATURE,
    GROQ_BASE_URL,
    analyze_resume,
    get_groq_base_url,
    get_model_name,
    get_temperature,
)
from utils.roadmap_generator import generate_learning_roadmap


@pytest.fixture
def isolated_client(tmp_path, monkeypatch):
    """Isolated SQLite test client with clean config restoration."""
    test_db = str(tmp_path / "stage2_test.db")
    database.db.init_db(test_db)
    monkeypatch.setattr(database.db, "DEFAULT_DB_PATH", test_db)
    monkeypatch.setattr(database, "DEFAULT_DB_PATH", test_db)
    monkeypatch.setitem(app.config, "TESTING", True)
    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", False)
    monkeypatch.setitem(app.config, "PUBLIC_DEMO_MODE", True)
    monkeypatch.setitem(app.config, "LOGIN_DISABLED", True)
    with app.test_client() as client:
        yield client


# -----------------------------------------------------------------------------
# 1. Upload Configuration Tests (Task 2.1)
# -----------------------------------------------------------------------------

def test_upload_limit_resolution_and_validation():
    """Verify MAX_UPLOAD_MB defaults to 16 and safely handles invalid values."""
    assert DEFAULT_MAX_UPLOAD_MB == 16
    assert resolve_max_upload_mb({}) == 16
    assert resolve_max_upload_mb({"MAX_UPLOAD_MB": "25"}) == 25
    assert resolve_max_upload_mb({"MAX_UPLOAD_MB": "0"}) == 16
    assert resolve_max_upload_mb({"MAX_UPLOAD_MB": "-4"}) == 16
    assert resolve_max_upload_mb({"MAX_UPLOAD_MB": "abc"}) == 16


def test_upload_limit_reflected_across_templates_and_413(isolated_client, monkeypatch):
    """Verify templates and 413 handler reflect active MAX_CONTENT_LENGTH dynamically."""
    client = isolated_client
    monkeypatch.setitem(app.config, "MAX_CONTENT_LENGTH", 5 * 1024 * 1024)

    for path in ["/hr/analyze", "/candidate/analyze", "/candidate/improvement", "/hr/settings"]:
        res = client.get(path)
        assert res.status_code == 200
        assert b"5MB" in res.data or b"5 Megabytes" in res.data

    # Uploading 6MB against 5MB limit returns 413 displaying dynamic 5MB limit
    oversized = b"0" * (6 * 1024 * 1024)
    res_413 = client.post(
        "/hr/analyze",
        data={
            "job_title": "Engineer",
            "job_description": "x" * 60,
            "resume": (io.BytesIO(oversized), "too_big.pdf"),
        },
    )
    assert res_413.status_code == 413
    assert b"5MB" in res_413.data


# -----------------------------------------------------------------------------
# 2. Session Configuration Tests (Task 2.2)
# -----------------------------------------------------------------------------

def test_session_lifetime_configuration():
    """Verify SESSION_LIFETIME_HOURS defaults to 24 and rejects invalid inputs safely."""
    assert DEFAULT_SESSION_LIFETIME_HOURS == 24
    assert app.config["PERMANENT_SESSION_LIFETIME"] == timedelta(hours=24)
    assert resolve_session_lifetime_hours({}) == 24
    assert resolve_session_lifetime_hours({"SESSION_LIFETIME_HOURS": "12"}) == 12
    assert resolve_session_lifetime_hours({"SESSION_LIFETIME_HOURS": "0"}) == 24
    assert resolve_session_lifetime_hours({"SESSION_LIFETIME_HOURS": "-8"}) == 24
    assert resolve_session_lifetime_hours({"SESSION_LIFETIME_HOURS": "invalid"}) == 24


# -----------------------------------------------------------------------------
# 3. Authentication Validation Boundary Tests (Task 2.3)
# -----------------------------------------------------------------------------

def test_password_and_email_validation_boundaries(isolated_client, monkeypatch):
    """Verify password min length (8) and email max length (120) boundaries and template sync."""
    assert MIN_PASSWORD_LENGTH == 8
    assert MAX_EMAIL_LENGTH == 120

    # Password boundaries: 7 chars invalid, 8 chars with letter+digit valid
    assert is_valid_password("abc1234") is False
    assert is_valid_password("abc12345") is True
    assert is_valid_password("abcdefgh") is False  # Missing digit
    assert is_valid_password("12345678") is False  # Missing letter

    # Email length boundaries: 120 chars valid, 121 chars invalid
    domain = "@example.com"
    valid_120 = ("a" * (120 - len(domain))) + domain
    invalid_121 = ("a" * (121 - len(domain))) + domain
    assert len(valid_120) == 120
    assert len(invalid_121) == 121
    assert is_valid_email(valid_120) is True
    assert is_valid_email(invalid_121) is False

    # Templates display matching minlength="8" and maxlength="120" when auth enabled
    monkeypatch.setitem(app.config, "PUBLIC_DEMO_MODE", False)
    for reg_path in ["/register/hr", "/register/candidate"]:
        res = isolated_client.get(reg_path)
        assert res.status_code == 200
        assert b'minlength="8"' in res.data
        assert b'maxlength="120"' in res.data


# -----------------------------------------------------------------------------
# 4. PostgreSQL Pool Configuration Tests (Task 2.4)
# -----------------------------------------------------------------------------

def test_postgres_pool_config_defaults_and_validation():
    """Verify PostgreSQL pool settings resolve from env and safely handle invalid values."""
    assert PG_SSL_MODE == "require"
    assert resolve_pg_pool_config({}) == {
        "minconn": DEFAULT_PG_POOL_MIN_CONN,
        "maxconn": DEFAULT_PG_POOL_MAX_CONN,
        "connect_timeout": DEFAULT_PG_CONNECT_TIMEOUT,
    }

    # Custom valid config
    assert resolve_pg_pool_config(
        {"PG_POOL_MIN_CONN": "2", "PG_POOL_MAX_CONN": "20", "PG_CONNECT_TIMEOUT": "15"}
    ) == {"minconn": 2, "maxconn": 20, "connect_timeout": 15}

    # Invalid / non-numeric / out-of-range values fall back safely
    assert resolve_pg_pool_config(
        {"PG_POOL_MIN_CONN": "abc", "PG_POOL_MAX_CONN": "-5", "PG_CONNECT_TIMEOUT": "0"}
    ) == {"minconn": 1, "maxconn": 10, "connect_timeout": 10}

    # Inverted min > max clamps minconn down to maxconn safely
    assert resolve_pg_pool_config(
        {"PG_POOL_MIN_CONN": "15", "PG_POOL_MAX_CONN": "5"}
    ) == {"minconn": 5, "maxconn": 5, "connect_timeout": 10}


# -----------------------------------------------------------------------------
# 5. Pagination & Query Limit Constants Tests (Task 2.5)
# -----------------------------------------------------------------------------

def test_pagination_constants_retained_and_applied(isolated_client):
    """Verify centralized pagination limits preserve original defaults and route calls."""
    assert HR_DASHBOARD_RECENT_LIMIT == 6
    assert HR_DASHBOARD_GAP_LIMIT == 5
    assert HR_CANDIDATES_PAGE_LIMIT == 100
    assert HR_COMPARE_CANDIDATES_LIMIT == 100
    assert HR_SKILL_GAPS_HIGH_LIMIT == 15
    assert HR_SKILL_GAPS_TOTAL_LIMIT == 30
    assert HR_ANALYTICS_TOP_GAPS_LIMIT == 10
    assert HR_REPORTS_LIMIT == 50
    assert CANDIDATE_DASHBOARD_HISTORY_LIMIT == 20
    assert CANDIDATE_WORKSPACE_ANALYSES_LIMIT == 25
    assert CANDIDATE_FULL_HISTORY_LIMIT == 50

    with patch("app.get_recent_candidate_analyses", return_value=[]) as m_recent, \
         patch("app.get_high_priority_skill_gaps", return_value=[]) as m_gaps:
        assert isolated_client.get("/hr/dashboard").status_code == 200
        m_recent.assert_called_with(limit=HR_DASHBOARD_RECENT_LIMIT)
        m_gaps.assert_called_with(limit=HR_DASHBOARD_GAP_LIMIT)

    with patch("app.get_all_analyses", return_value=[]) as m_all:
        assert isolated_client.get("/hr/candidates").status_code == 200
        m_all.assert_called_with(limit=HR_CANDIDATES_PAGE_LIMIT)

        assert isolated_client.get("/candidate/history").status_code == 200
        m_all.assert_called_with(limit=CANDIDATE_FULL_HISTORY_LIMIT)


# -----------------------------------------------------------------------------
# 6. Groq AI Configuration Tests (Task 2.6)
# -----------------------------------------------------------------------------

def test_groq_model_and_temperature_configuration(monkeypatch):
    """Verify centralized Groq model, base URL, and temperature resolvers."""
    assert DEFAULT_MODEL == "openai/gpt-oss-120b"
    assert DEFAULT_TEMPERATURE == 0.0
    assert GROQ_BASE_URL == "https://api.groq.com/openai/v1"

    assert get_model_name({}) == DEFAULT_MODEL
    assert get_model_name({"MODEL_NAME": "qwen/qwen3.8-27b"}) == "qwen/qwen3.8-27b"
    assert get_groq_base_url({}) == GROQ_BASE_URL
    assert get_groq_base_url({"GROQ_BASE_URL": "https://custom.groq.local/v1"}) == "https://custom.groq.local/v1"

    assert get_temperature({}) == 0.0
    assert get_temperature({"AI_TEMPERATURE": "0.2"}) == 0.2
    assert get_temperature({"AI_TEMPERATURE": "2.5"}) == 0.0
    assert get_temperature({"AI_TEMPERATURE": "-0.1"}) == 0.0
    assert get_temperature({"AI_TEMPERATURE": "bad"}) == 0.0

    # Verify both analyze_resume and generate_learning_roadmap pass configured Groq model/temp
    monkeypatch.setenv("MODEL_NAME", "openai/gpt-oss-20b")
    monkeypatch.setenv("AI_TEMPERATURE", "0.1")

    mock_client = MagicMock()
    mock_choice = MagicMock()
    mock_choice.message.content = json.dumps({
        "match_score": 80,
        "job_title": "Engineer",
        "matched_skills": ["Python"],
        "missing_skills": [],
        "suggestions": ["Add metrics.", "Quantify work.", "Show tests."],
        "learning_plan": [],
    })
    mock_resp = MagicMock()
    mock_resp.choices = [mock_choice]
    mock_client.chat.completions.create.return_value = mock_resp

    analyze_resume(
        "Python developer with 5 years backend experience.",
        "Need Senior Python backend developer experienced with Flask, Docker, and SQL.",
        client=mock_client,
    )
    call_kwargs = mock_client.chat.completions.create.call_args.kwargs
    assert call_kwargs["model"] == "openai/gpt-oss-20b"
    assert call_kwargs["temperature"] == 0.1

    generate_learning_roadmap([{"skill": "Docker", "priority": "High"}], job_title="Engineer", client=mock_client)
    roadmap_kwargs = mock_client.chat.completions.create.call_args.kwargs
    assert roadmap_kwargs["model"] == "openai/gpt-oss-20b"
    assert roadmap_kwargs["temperature"] == 0.1
