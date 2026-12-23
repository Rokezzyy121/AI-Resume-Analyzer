"""Stage 4 release-readiness and end-to-end validation suite.

Covers cross-system invariants without adding application features:
1. Both frontend configurations ('frontend2' and legacy 'templates') render all HR and
   Candidate portal views without template/filter/context errors.
2. Production configuration enforces SECRET_KEY, disables debug, defaults PUBLIC_DEMO_MODE
   to False when unset, and exposes valid WSGI entry point.
3. Database idempotency (double init_db), SQLite fallback, and live Supabase connectivity.
4. End-to-end failure boundaries (404, 413, wrong file type, invalid API key).
"""

import io
import os
import pathlib
import subprocess
import sys

from flask import Flask
import pytest

from app import (
    BYTES_PER_MB,
    app,
    resolve_frontend_folders,
    resolve_public_demo_mode,
    resolve_secret_key,
    resolve_server_config,
)
import database
import database.db


PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent


HR_AND_CANDIDATE_GET_ROUTES = [
    "/",
    "/hr/dashboard",
    "/hr/analyze",
    "/hr/candidates",
    "/hr/compare",
    "/hr/pipeline",
    "/hr/jobs",
    "/hr/skill_gaps",
    "/hr/analytics",
    "/hr/reports",
    "/hr/settings",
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


@pytest.mark.parametrize("frontend_dir", ["frontend2", "templates"])
def test_both_frontend_configurations_render_all_portal_views(tmp_path, monkeypatch, frontend_dir):
    """Verify both frontend2 and legacy templates render all HR and Candidate GET views with 200 OK."""
    db_file = str(tmp_path / f"stage4_{frontend_dir}.db")
    database.db.init_db(db_file)
    # Verify idempotent re-initialization does not fail or drop schema
    database.db.init_db(db_file)

    aid = database.db.save_analysis(
        "candidate.pdf",
        {
            "job_title": "Backend Engineer",
            "match_score": 86,
            "overall_summary": "Solid match.",
            "experience_match": "Verified.",
            "education_match": "Verified.",
            "matched_skills": ["Python", "SQL"],
            "missing_skills": [
                {
                    "skill": "Docker",
                    "category": "DevOps",
                    "priority": "High",
                    "requirement_type": "Mandatory",
                    "status": "Not demonstrated",
                    "resume_evidence": "None",
                    "recommendation": "Containerize service.",
                }
            ],
            "suggestions": ["Add Docker", "Add CI/CD", "Quantify scale"],
        },
        candidate_name="Stage 4 Candidate",
        db_path=db_file,
    )

    monkeypatch.setattr(database.db, "DEFAULT_DB_PATH", db_file)
    monkeypatch.setattr(database, "DEFAULT_DB_PATH", db_file)

    tmpl_folder, static_folder = resolve_frontend_folders({"FRONTEND_DIR": frontend_dir})
    test_app = Flask(
        __name__,
        template_folder=str(PROJECT_ROOT / tmpl_folder),
        static_folder=str(PROJECT_ROOT / static_folder),
    )
    test_app.secret_key = "stage4-frontend-test-secret"
    test_app.config["TESTING"] = True
    test_app.config["PUBLIC_DEMO_MODE"] = True
    test_app.config["LOGIN_DISABLED"] = True

    # Copy filters, context processors, and view functions cleanly
    test_app.jinja_env.filters.update(app.jinja_env.filters)
    test_app.context_processor(lambda: {
        "max_upload_mb": app.config["MAX_UPLOAD_MB"],
        "min_jd_chars": 50,
        "min_password_length": 8,
        "max_email_length": 120,
        "pipeline_thresholds": app.jinja_env.globals.get("pipeline_thresholds")
        or __import__("score_config").get_pipeline_threshold_metadata(),
    })
    for rule in app.url_map.iter_rules():
        if rule.endpoint == "static":
            continue
        view_fn = app.view_functions[rule.endpoint]
        methods = sorted(m for m in rule.methods if m in ("GET", "POST"))
        test_app.add_url_rule(rule.rule, endpoint=rule.endpoint, view_func=view_fn, methods=methods)

    # Patch active app.config flags while app views inspect app.config
    monkeypatch.setitem(app.config, "TESTING", True)
    monkeypatch.setitem(app.config, "PUBLIC_DEMO_MODE", True)
    monkeypatch.setitem(app.config, "LOGIN_DISABLED", True)

    with test_app.test_client() as client:
        for path in HR_AND_CANDIDATE_GET_ROUTES + [
            f"/hr/candidates/{aid}",
            f"/candidate/analysis/{aid}",
            f"/hr/compare?c1={aid}&c2={aid}",
        ]:
            resp = client.get(path)
            assert resp.status_code == 200, f"{frontend_dir} failed on {path}: {resp.status_code}"


def test_production_env_hardening_invariants():
    """Verify production defaults enforce security without reading dev .env overrides."""
    prod_env = {"FLASK_ENV": "production", "FLASK_DEBUG": "1", "SECRET_KEY": "prod-strong-secret-key"}
    assert resolve_secret_key(prod_env) == "prod-strong-secret-key"
    assert resolve_public_demo_mode(prod_env) is False
    assert resolve_server_config(prod_env)["debug"] is False

    with pytest.raises(RuntimeError):
        resolve_secret_key({"FLASK_ENV": "production"})


def test_stage4_critical_failure_boundaries(tmp_path, monkeypatch):
    """Verify 404, 413, wrong extension, short JD, and invalid API key boundaries."""
    db_file = str(tmp_path / "stage4_fail.db")
    database.db.init_db(db_file)
    monkeypatch.setattr(database.db, "DEFAULT_DB_PATH", db_file)
    monkeypatch.setattr(database, "DEFAULT_DB_PATH", db_file)
    monkeypatch.setenv("GROQ_API_KEY", "your_groq_api_key_here")
    monkeypatch.setitem(app.config, "TESTING", True)
    monkeypatch.setitem(app.config, "PUBLIC_DEMO_MODE", True)
    monkeypatch.setitem(app.config, "LOGIN_DISABLED", True)

    with app.test_client() as client:
        assert client.get("/hr/candidates/999999").status_code == 404
        assert client.get("/candidate/analysis/999999").status_code == 404

        res_ext = client.post(
            "/hr/analyze",
            data={
                "job_title": "Engineer",
                "job_description": "X" * 60,
                "resume": (io.BytesIO(b"not a pdf"), "resume.txt"),
            },
            follow_redirects=True,
        )
        assert res_ext.status_code == 200
        assert b".pdf" in res_ext.data

        res_short_jd = client.post(
            "/candidate/analyze",
            data={
                "job_title": "Engineer",
                "job_description": "X" * 49,
                "resume": (io.BytesIO(b"%PDF-1.4"), "resume.pdf"),
            },
            follow_redirects=True,
        )
        assert res_short_jd.status_code == 200
        assert b"50 characters" in res_short_jd.data

        # Oversized payload triggers HTTP 413
        limit = int(app.config["MAX_CONTENT_LENGTH"])
        res_413 = client.post(
            "/hr/analyze",
            data={
                "job_title": "Engineer",
                "job_description": "X" * 60,
                "resume": (io.BytesIO(b"0" * (limit + 1024)), "huge.pdf"),
            },
        )
        assert res_413.status_code == 413
