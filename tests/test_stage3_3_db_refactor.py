"""Stage 3.3 regression tests for shared database query helpers and PG/SQLite parity.

Verifies:
1. Shared internal helpers (_get_db_cursor, _adapt_sql, _format_timestamp).
2. SQLite CRUD, ownership, latest retrieval, deletion, and analytics aggregations.
3. PostgreSQL CRUD, ownership, analytics, and connection pool cleanup (live Supabase).
4. Transaction commit and rollback safety on both SQLite and PostgreSQL.
5. SQL injection safety via parameterized queries.
6. Identical return shapes and field types between PostgreSQL and SQLite.
"""

from datetime import datetime, timezone
import uuid
import pytest
from werkzeug.security import generate_password_hash

from database.db import (
    _adapt_sql,
    _format_timestamp,
    _get_db_cursor,
    create_user,
    delete_analysis,
    get_active_jobs_summary,
    get_all_analyses,
    get_analytics_summary,
    get_candidate_analyses,
    get_candidate_latest_analysis,
    get_database_url,
    get_high_priority_skill_gaps,
    get_latest_analysis,
    get_most_frequently_missing_skills,
    get_pg_cursor,
    get_pg_pool,
    get_pipeline_summary,
    get_recent_candidate_analyses,
    get_user_by_email,
    get_user_by_id,
    init_db,
    save_analysis,
    update_user_password,
    update_user_status,
    verify_analysis_ownership,
)


def is_live_network_available() -> bool:
    """Check if live network connectivity to Supabase PostgreSQL is available."""
    try:
        url = get_database_url()
        pool = get_pg_pool(url)
        return pool is not None and not pool.closed
    except Exception:
        return False


@pytest.fixture
def sqlite_db(tmp_path):
    """Create an initialized isolated SQLite database for Stage 3.3 tests."""
    db_file = str(tmp_path / "stage33_test.db")
    init_db(db_path=db_file)
    return db_file


def _sample_result(job_title: str, score: int, missing_skills=None):
    return {
        "job_title": job_title,
        "match_score": score,
        "overall_summary": f"Summary for {job_title}",
        "matched_skills": ["Python", "SQL"],
        "missing_skills": missing_skills if missing_skills is not None else [],
        "strengths": ["Strong backend foundations"],
        "recommendations": ["Practice cloud deployments"],
    }


def test_adapt_sql_placeholder_conversion():
    """Verify static placeholder adaptation only rewrites placeholders for SQLite."""
    pg_sql = "SELECT * FROM users WHERE LOWER(email) = LOWER(%s) AND id = %s;"
    assert _adapt_sql(pg_sql, is_sqlite=False) == pg_sql
    assert _adapt_sql(pg_sql, is_sqlite=True) == (
        "SELECT * FROM users WHERE LOWER(email) = LOWER(?) AND id = ?;"
    )


def test_format_timestamp_handles_datetime_str_and_none():
    """Verify timestamp normalization produces consistent strings across dialects."""
    dt = datetime(2026, 5, 1, 14, 30, 0, tzinfo=timezone.utc)
    assert _format_timestamp(dt) == "2026-05-01T14:30:00+00:00"
    assert _format_timestamp("2026-05-01 14:30:00") == "2026-05-01 14:30:00"
    assert _format_timestamp(None) is None


def test_sqlite_crud_ownership_and_analytics_parity(sqlite_db):
    """Verify all refactored read/write/analytics functions on SQLite."""
    uid1 = create_user(
        full_name="Alice Candidate",
        email="Alice@Example.com",
        password_hash=generate_password_hash("Secret123!"),
        role="candidate",
        db_path=sqlite_db,
    )
    uid2 = create_user(
        full_name="Bob Candidate",
        email="bob@example.com",
        password_hash=generate_password_hash("Secret123!"),
        role="candidate",
        db_path=sqlite_db,
    )

    # Case-insensitive email lookup and ID lookup
    alice = get_user_by_email("  alice@example.com  ", db_path=sqlite_db)
    assert alice is not None and alice["id"] == uid1
    assert get_user_by_id(uid1, db_path=sqlite_db)["email"] == "alice@example.com"
    assert get_user_by_email("", db_path=sqlite_db) is None
    assert get_user_by_id(0, db_path=sqlite_db) is None

    # Password and status updates
    new_hash = generate_password_hash("UpdatedPass999!")
    assert update_user_password(uid1, new_hash, db_path=sqlite_db) is True
    assert get_user_by_id(uid1, db_path=sqlite_db)["password_hash"] == new_hash
    assert update_user_password(0, new_hash, db_path=sqlite_db) is False

    assert update_user_status(uid1, 0, db_path=sqlite_db) is True
    assert get_user_by_id(uid1, db_path=sqlite_db)["is_active"] == 0
    assert update_user_status(uid1, 1, db_path=sqlite_db) is True
    assert get_user_by_id(uid1, db_path=sqlite_db)["is_active"] == 1

    # Save multiple analyses for analytics and ownership checks
    a1 = save_analysis(
        "alice_r1.pdf",
        _sample_result(
            "Backend Engineer",
            90,
            [{"skill": "Kubernetes", "category": "DevOps", "priority": "High"}],
        ),
        user_id=uid1,
        candidate_name="Alice",
        db_path=sqlite_db,
    )
    a2 = save_analysis(
        "alice_r2.pdf",
        _sample_result(
            "Backend Engineer",
            72,
            [
                {"skill": "Kubernetes", "category": "DevOps", "priority": "High"},
                {"skill": "Redis", "category": "Data", "priority": "Medium"},
            ],
        ),
        user_id=uid1,
        candidate_name="Alice",
        db_path=sqlite_db,
    )
    a3 = save_analysis(
        "bob_r1.pdf",
        _sample_result(
            "Data Analyst",
            45,
            [{"skill": "Docker", "category": "DevOps", "priority": "Low"}],
        ),
        user_id=uid2,
        candidate_name="Bob",
        db_path=sqlite_db,
    )

    # Ownership & list queries
    assert verify_analysis_ownership(a1, uid1, db_path=sqlite_db) is True
    assert verify_analysis_ownership(a1, uid2, db_path=sqlite_db) is False
    assert verify_analysis_ownership(999999, uid1, db_path=sqlite_db) is False

    all_rows = get_all_analyses(limit=10, db_path=sqlite_db)
    assert [r["id"] for r in all_rows] == [a3, a2, a1]
    assert isinstance(all_rows[0]["created_at"], str)

    alice_rows = get_candidate_analyses(uid1, limit=10, db_path=sqlite_db)
    assert [r["id"] for r in alice_rows] == [a2, a1]

    assert get_candidate_latest_analysis(uid1, db_path=sqlite_db)["id"] == a2
    assert get_candidate_latest_analysis(999999, db_path=sqlite_db) is None
    assert get_latest_analysis(db_path=sqlite_db)["id"] == a3

    # Analytics summary
    summary = get_analytics_summary(db_path=sqlite_db)
    assert summary == {"total_analyses": 3, "average_match_score": 69.0}

    # Skill gaps (all vs high priority)
    all_gaps = get_most_frequently_missing_skills(limit=5, db_path=sqlite_db)
    assert all_gaps[0] == {"skill_name": "Kubernetes", "category": "DevOps", "frequency": 2}
    high_gaps = get_high_priority_skill_gaps(limit=5, db_path=sqlite_db)
    assert high_gaps == [{"skill_name": "Kubernetes", "category": "DevOps", "frequency": 2}]

    # Recent analyses, jobs summary, pipeline summary
    recent = get_recent_candidate_analyses(limit=2, db_path=sqlite_db)
    assert len(recent) == 2
    assert recent[0]["id"] == a3
    assert isinstance(recent[0]["created_at"], str)

    jobs = get_active_jobs_summary(db_path=sqlite_db)
    assert jobs[0]["job_title"] == "Backend Engineer"
    assert jobs[0]["candidate_count"] == 2
    assert jobs[0]["avg_match_score"] == 81.0
    assert isinstance(jobs[0]["last_analyzed"], str)

    pipeline = get_pipeline_summary(db_path=sqlite_db)
    assert pipeline == {
        "total_candidates": 3,
        "shortlisted": 1,
        "interview": 1,
        "potential": 0,
        "below_threshold": 1,
    }

    # Delete cascades and updates analytics
    assert delete_analysis(a3, db_path=sqlite_db) is True
    assert delete_analysis(a3, db_path=sqlite_db) is False
    assert get_analytics_summary(db_path=sqlite_db)["total_analyses"] == 2


def test_sqlite_transaction_commit_and_rollback(sqlite_db):
    """Verify _get_db_cursor commits on success and rolls back on exception."""
    with _get_db_cursor(db_path=sqlite_db, commit=True) as (cur, is_sqlite):
        assert is_sqlite is True
        cur.execute(
            "INSERT INTO users (full_name, email, password_hash, role) VALUES (?, ?, ?, ?);",
            ("Commit User", "commit@example.com", "hash1", "candidate"),
        )
    assert get_user_by_email("commit@example.com", db_path=sqlite_db) is not None

    with pytest.raises(RuntimeError, match="forced failure"):
        with _get_db_cursor(db_path=sqlite_db, commit=True) as (cur, _):
            cur.execute(
                "INSERT INTO users (full_name, email, password_hash, role) VALUES (?, ?, ?, ?);",
                ("Rollback User", "rollback@example.com", "hash2", "candidate"),
            )
            raise RuntimeError("forced failure")

    assert get_user_by_email("rollback@example.com", db_path=sqlite_db) is None


def test_sqlite_sql_injection_attempts_safely_parameterized(sqlite_db):
    """Verify crafted SQL injection payloads do not execute or corrupt tables."""
    payload = "evil@example.com'; DROP TABLE analyses; --"
    assert get_user_by_email(payload, db_path=sqlite_db) is None

    uid = create_user(
        full_name="Safety Tester",
        email="safety@example.com",
        password_hash=generate_password_hash("Pass123!"),
        role="candidate",
        db_path=sqlite_db,
    )
    aid = save_analysis(
        "safe.pdf",
        _sample_result(
            "'; DROP TABLE skill_gaps; --",
            80,
            [{"skill": "'; DELETE FROM users; --", "category": "Backend", "priority": "High"}],
        ),
        user_id=uid,
        candidate_name="'; DROP TABLE analyses; --",
        db_path=sqlite_db,
    )
    assert aid > 0
    assert get_user_by_id(uid, db_path=sqlite_db) is not None
    assert len(get_all_analyses(limit=10, db_path=sqlite_db)) >= 1
    assert len(get_most_frequently_missing_skills(limit=5, db_path=sqlite_db)) >= 1


@pytest.mark.skipif(
    not is_live_network_available(),
    reason="Live PostgreSQL network access unavailable in current offline environment.",
)
class TestLivePostgresRefactoredQueries:
    """Verify refactored read/write/analytics functions & pool health on live Supabase."""

    @pytest.fixture
    def pg_cleanup(self):
        created = {"user_ids": [], "analysis_ids": []}
        yield created
        for aid in created["analysis_ids"]:
            try:
                delete_analysis(aid)
            except Exception:
                pass
        for uid in created["user_ids"]:
            try:
                with get_pg_cursor(commit=True) as cur:
                    cur.execute("DELETE FROM users WHERE id = %s;", (uid,))
            except Exception:
                pass

    def test_pg_crud_analytics_parity_and_pool_cleanup(self, sqlite_db, pg_cleanup):
        """Verify live PostgreSQL refactored queries match SQLite shapes and leak 0 connections."""
        tag = uuid.uuid4().hex[:8]
        pool = get_pg_pool()
        baseline_used = len(pool._used)

        email = f"stage33_{tag}@example.com"
        uid = create_user(
            full_name=f"Stage33 PG {tag}",
            email=email,
            password_hash=generate_password_hash("PgPass123!"),
            role="candidate",
        )
        pg_cleanup["user_ids"].append(uid)

        # User lookups and updates
        fetched = get_user_by_email(f"  STAGE33_{tag}@EXAMPLE.COM ")
        assert fetched is not None and fetched["id"] == uid
        assert get_user_by_id(uid)["email"] == email

        new_hash = generate_password_hash("NewPgPass456!")
        assert update_user_password(uid, new_hash) is True
        assert get_user_by_id(uid)["password_hash"] == new_hash
        assert update_user_status(uid, 0) is True
        assert bool(get_user_by_id(uid)["is_active"]) is False
        assert update_user_status(uid, 1) is True
        assert bool(get_user_by_id(uid)["is_active"]) is True

        # Save analyses & test list / ownership / latest helpers
        aid = save_analysis(
            f"pg_{tag}.pdf",
            _sample_result(
                f"PG Architect {tag}",
                87,
                [{"skill": f"Rust_{tag}", "category": "Systems", "priority": "High"}],
            ),
            user_id=uid,
            candidate_name=f"PG Cand {tag}",
        )
        pg_cleanup["analysis_ids"].append(aid)

        assert verify_analysis_ownership(aid, uid) is True
        assert verify_analysis_ownership(aid, uid + 99999) is False

        cand_list = get_candidate_analyses(uid, limit=10)
        assert len(cand_list) == 1
        assert isinstance(cand_list[0]["created_at"], str)

        cand_latest = get_candidate_latest_analysis(uid)
        assert cand_latest is not None and cand_latest["id"] == aid

        all_list = get_all_analyses(limit=5)
        assert len(all_list) >= 1 and isinstance(all_list[0]["created_at"], str)

        latest = get_latest_analysis()
        assert latest is not None and isinstance(latest["created_at"], str)

        # Analytics shape & type parity with SQLite
        pg_summary = get_analytics_summary()
        sq_summary = get_analytics_summary(db_path=sqlite_db)
        assert set(pg_summary.keys()) == set(sq_summary.keys())
        assert isinstance(pg_summary["total_analyses"], int)
        assert isinstance(pg_summary["average_match_score"], float)

        pg_pipeline = get_pipeline_summary()
        sq_pipeline = get_pipeline_summary(db_path=sqlite_db)
        assert set(pg_pipeline.keys()) == set(sq_pipeline.keys())
        assert all(isinstance(v, int) for v in pg_pipeline.values())

        pg_jobs = get_active_jobs_summary()
        matching_jobs = [j for j in pg_jobs if j["job_title"] == f"PG Architect {tag}"]
        assert len(matching_jobs) == 1
        assert isinstance(matching_jobs[0]["candidate_count"], int)
        assert isinstance(matching_jobs[0]["avg_match_score"], float)
        assert isinstance(matching_jobs[0]["last_analyzed"], str)

        recent = get_recent_candidate_analyses(limit=5)
        assert len(recent) >= 1 and isinstance(recent[0]["created_at"], str)

        all_gaps = get_most_frequently_missing_skills(limit=50)
        high_gaps = get_high_priority_skill_gaps(limit=50)
        assert all(isinstance(g["frequency"], int) for g in all_gaps)
        assert all(isinstance(g["frequency"], int) for g in high_gaps)

        # Rollback check via _get_db_cursor
        rb_email = f"rollback_pg_{tag}@example.com"
        with pytest.raises(RuntimeError, match="pg rollback test"):
            with _get_db_cursor(commit=True) as (cur, is_sqlite):
                assert is_sqlite is False
                cur.execute(
                    "INSERT INTO users (full_name, email, password_hash, role) VALUES (%s, %s, %s, %s);",
                    ("PG Rollback", rb_email, "hash", "candidate"),
                )
                raise RuntimeError("pg rollback test")
        assert get_user_by_email(rb_email) is None

        # Delete verification
        assert delete_analysis(aid) is True
        pg_cleanup["analysis_ids"].remove(aid)
        assert get_candidate_latest_analysis(uid) is None

        # Zero leaked pool connections
        assert len(pool._used) == baseline_used
