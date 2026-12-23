"""Stage 3.1 Centralized Score Thresholds & Classification Tests.

Covers:
1. Boundary verification for scores 49, 50, 59, 60, 69, 70, 79, 80, 84, and 85.
2. Identical pipeline classifications across SQLite and live Supabase PostgreSQL.
3. Score badge/pill/color rendering across all affected HR and Candidate templates.
"""

import uuid
import pytest

from app import app
import database
import database.db
from database.db import (
    delete_analysis,
    get_database_url,
    get_pg_pool,
    get_pipeline_summary,
    save_analysis,
)
from score_config import (
    PIPELINE_POTENTIAL_MAX,
    PIPELINE_POTENTIAL_MIN,
    PIPELINE_REVIEW_MAX,
    PIPELINE_REVIEW_MIN,
    PIPELINE_SHORTLIST_MIN,
    SCORE_COLOR_HIGH,
    SCORE_COLOR_LOW,
    SCORE_COLOR_MEDIUM,
    SCORE_HIGH_MIN,
    SCORE_MEDIUM_MIN,
    classify_pipeline_stage,
    get_pipeline_threshold_metadata,
    get_score_badge_class,
    get_score_color,
    get_score_pill_class,
    get_score_tier,
)

BOUNDARY_SCORES = [49, 50, 59, 60, 69, 70, 79, 80, 84, 85]


def _make_result(score: int, job_title: str = "Boundary Engineer") -> dict:
    return {
        "match_score": score,
        "job_title": job_title,
        "matched_skills": ["Python"],
        "missing_skills": [],
        "suggestions": ["Add metrics.", "Quantify work.", "Highlight architecture."],
        "experience_match": "Verified.",
        "education_match": "Verified.",
        "overall_summary": f"Score {score} assessment.",
    }


def is_live_pg_available() -> bool:
    """Return True if live Supabase PostgreSQL is reachable."""
    try:
        url = get_database_url()
        p = get_pg_pool(url)
        return p is not None and not p.closed
    except Exception:
        return False


# -----------------------------------------------------------------------------
# 1. Centralized Threshold Constants & Boundary Helper Tests
# -----------------------------------------------------------------------------

@pytest.mark.parametrize(
    "score,expected_stage,expected_tier,expected_pill,expected_badge,expected_color",
    [
        (49, "below_threshold", "low", "score-low", "badge-low", SCORE_COLOR_LOW),
        (50, "potential", "low", "score-low", "badge-low", SCORE_COLOR_LOW),
        (59, "potential", "low", "score-low", "badge-low", SCORE_COLOR_LOW),
        (60, "potential", "medium", "score-mid", "badge-medium", SCORE_COLOR_MEDIUM),
        (69, "potential", "medium", "score-mid", "badge-medium", SCORE_COLOR_MEDIUM),
        (70, "interview", "medium", "score-mid", "badge-medium", SCORE_COLOR_MEDIUM),
        (79, "interview", "medium", "score-mid", "badge-medium", SCORE_COLOR_MEDIUM),
        (80, "interview", "high", "score-high", "badge-high", SCORE_COLOR_HIGH),
        (84, "interview", "high", "score-high", "badge-high", SCORE_COLOR_HIGH),
        (85, "shortlisted", "high", "score-high", "badge-high", SCORE_COLOR_HIGH),
    ],
)
def test_score_threshold_boundaries(
    score, expected_stage, expected_tier, expected_pill, expected_badge, expected_color
):
    """Verify exact behavior at every pipeline and display badge threshold boundary."""
    assert PIPELINE_SHORTLIST_MIN == 85
    assert PIPELINE_REVIEW_MIN == 70
    assert PIPELINE_REVIEW_MAX == 84
    assert PIPELINE_POTENTIAL_MIN == 50
    assert PIPELINE_POTENTIAL_MAX == 69
    assert SCORE_HIGH_MIN == 80
    assert SCORE_MEDIUM_MIN == 60

    assert classify_pipeline_stage(score) == expected_stage
    assert get_score_tier(score) == expected_tier
    assert get_score_pill_class(score) == expected_pill
    assert get_score_badge_class(score) == expected_badge
    assert get_score_color(score) == expected_color

    meta = get_pipeline_threshold_metadata()
    assert meta == {
        "shortlisted_min": 85,
        "review_min": 70,
        "review_max": 84,
        "potential_min": 50,
        "potential_max": 69,
    }


# -----------------------------------------------------------------------------
# 2. SQLite & PostgreSQL Pipeline Classification Parity Tests
# -----------------------------------------------------------------------------

def test_sqlite_pipeline_boundary_classifications(tmp_path):
    """Verify SQLite parameterized get_pipeline_summary matches boundary rules."""
    db_file = str(tmp_path / "pipeline_boundaries.db")
    database.db.init_db(db_file)

    for score in BOUNDARY_SCORES:
        save_analysis(f"r_{score}.pdf", _make_result(score), candidate_name=f"Cand {score}", db_path=db_file)

    summary = get_pipeline_summary(db_path=db_file)
    # 49 -> below (1); 50,59,60,69 -> potential (4); 70,79,80,84 -> interview (4); 85 -> shortlisted (1)
    assert summary == {
        "total_candidates": 10,
        "shortlisted": 1,
        "interview": 4,
        "potential": 4,
        "below_threshold": 1,
    }


@pytest.mark.skipif(
    not is_live_pg_available(),
    reason="Live Supabase PostgreSQL network access unavailable.",
)
def test_postgres_pipeline_boundary_classifications():
    """Verify live Supabase PostgreSQL get_pipeline_summary matches SQLite boundaries identically."""
    run_id = uuid.uuid4().hex[:8]
    created_ids = []
    before = get_pipeline_summary()

    try:
        for score in BOUNDARY_SCORES:
            aid = save_analysis(
                f"pg_bound_{run_id}_{score}.pdf",
                _make_result(score, job_title=f"PG Bound {run_id}"),
                candidate_name=f"PG Cand {score}",
            )
            created_ids.append(aid)

        after = get_pipeline_summary()
        assert after["total_candidates"] - before["total_candidates"] == 10
        assert after["shortlisted"] - before["shortlisted"] == 1
        assert after["interview"] - before["interview"] == 4
        assert after["potential"] - before["potential"] == 4
        assert after["below_threshold"] - before["below_threshold"] == 1
    finally:
        for aid in created_ids:
            try:
                delete_analysis(aid)
            except Exception:
                pass


# -----------------------------------------------------------------------------
# 3. Template Rendering Tests Across Affected HR & Candidate Views
# -----------------------------------------------------------------------------

def test_all_affected_templates_use_centralized_score_thresholds(tmp_path, monkeypatch):
    """Verify all HR and Candidate templates apply centralized pill/badge/color and pipeline rules."""
    test_db = str(tmp_path / "templates_stage3_1.db")
    database.db.init_db(test_db)
    monkeypatch.setattr(database.db, "DEFAULT_DB_PATH", test_db)
    monkeypatch.setattr(database, "DEFAULT_DB_PATH", test_db)
    monkeypatch.setitem(app.config, "TESTING", True)
    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", False)
    monkeypatch.setitem(app.config, "PUBLIC_DEMO_MODE", True)
    monkeypatch.setitem(app.config, "LOGIN_DISABLED", True)

    # Create 3 boundary records: 80 (High badge), 60 (Medium badge), 59 (Low badge)
    id_high = save_analysis("high.pdf", _make_result(80, job_title="High Role"), candidate_name="Cand High")
    id_mid = save_analysis("mid.pdf", _make_result(60, job_title="Mid Role"), candidate_name="Cand Mid")
    id_low = save_analysis("low.pdf", _make_result(59, job_title="Low Role"), candidate_name="Cand Low")

    with app.test_client() as client:
        # HR Dashboard (score pills + pipeline thresholds)
        res_hr_dash = client.get("/hr/dashboard")
        assert res_hr_dash.status_code == 200
        assert b"score-high" in res_hr_dash.data
        assert b"score-mid" in res_hr_dash.data
        assert b"score-low" in res_hr_dash.data
        assert b"85%" in res_hr_dash.data
        assert b"70-84%" in res_hr_dash.data
        assert b"50-69%" in res_hr_dash.data

        # HR Pipeline
        res_pipeline = client.get("/hr/pipeline")
        assert res_pipeline.status_code == 200
        assert b"85%" in res_pipeline.data
        assert b"70%" in res_pipeline.data and b"84%" in res_pipeline.data
        assert b"50%" in res_pipeline.data and b"69%" in res_pipeline.data

        # HR Candidates, Jobs, Reports
        for path in ["/hr/candidates", "/hr/jobs", "/hr/reports"]:
            res = client.get(path)
            assert res.status_code == 200
            assert b"score-high" in res.data
            assert b"score-mid" in res.data
            assert b"score-low" in res.data

        # HR Compare
        res_cmp = client.get(f"/hr/compare?c1={id_high}&c2={id_mid}")
        assert res_cmp.status_code == 200
        assert b"score-high" in res_cmp.data
        assert b"score-mid" in res_cmp.data

        # HR Candidate Detail + Candidate Analysis Detail (hex colors)
        for aid, color in [(id_high, SCORE_COLOR_HIGH), (id_mid, SCORE_COLOR_MEDIUM), (id_low, SCORE_COLOR_LOW)]:
            res_hr_det = client.get(f"/hr/candidates/{aid}")
            assert res_hr_det.status_code == 200
            assert color.encode() in res_hr_det.data

            res_cand_det = client.get(f"/candidate/analysis/{aid}")
            assert res_cand_det.status_code == 200
            assert color.encode() in res_cand_det.data

        # Candidate Dashboard (uses latest = id_low = 59 -> SCORE_COLOR_LOW)
        res_cand_dash = client.get("/candidate/dashboard")
        assert res_cand_dash.status_code == 200
        assert SCORE_COLOR_LOW.encode() in res_cand_dash.data

        # Candidate History (badge-high, badge-medium, badge-low)
        res_hist = client.get("/candidate/history")
        assert res_hist.status_code == 200
        assert b"badge-high" in res_hist.data
        assert b"badge-medium" in res_hist.data
        assert b"badge-low" in res_hist.data
