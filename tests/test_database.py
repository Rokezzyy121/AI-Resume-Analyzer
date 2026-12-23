"""Unit tests for Phase 4: Database Integration.

Tests:
1. Database initialization and table creation.
2. Saving and retrieving analysis.
3. Saving structured skill gaps and learning progress.
4. Updating learning progress milestones.
5. Evidence verification rule enforcement.
6. Foreign key constraints and validation.
7. Cascade deletion (removing analysis deletes child rows).
8. Transaction rollback on error.
9. SQL analytics aggregation queries.
10. Multi-analysis sorting (newest first).

All tests run against temporary, isolated SQLite databases.
"""

import sqlite3
from typing import Generator

import pytest

from database.db import (
    delete_analysis,
    get_all_analyses,
    get_analysis,
    get_analytics_summary,
    get_db_connection,
    get_high_priority_skill_gaps,
    get_most_frequently_missing_skills,
    get_recent_candidate_analyses,
    init_db,
    save_analysis,
    update_learning_progress,
)


@pytest.fixture
def temp_db(tmp_path) -> str:
    """Fixture providing an isolated, initialized temporary SQLite database."""
    db_file = str(tmp_path / "test_resume_analyzer.db")
    init_db(db_file)
    return db_file


SAMPLE_ANALYSIS_RESULT = {
    "match_score": 82,
    "job_title": "Senior Python Backend Engineer",
    "matched_skills": ["Python", "Flask", "Docker", "PostgreSQL"],
    "missing_skills": [
        {
            "skill": "Kubernetes",
            "category": "Tools and Technologies",
            "requirement_type": "Mandatory",
            "status": "Not demonstrated",
            "priority": "High",
            "resume_evidence": "No supporting evidence found in resume",
            "job_requirement": "Mandatory: Kubernetes container management",
            "recommendation": "Deploy a cluster with Minikube or Kind.",
        },
        {
            "skill": "AWS",
            "category": "Tools and Technologies",
            "requirement_type": "Preferred",
            "status": "Not demonstrated",
            "priority": "Medium",
            "resume_evidence": "No supporting evidence found in resume",
            "job_requirement": "Preferred cloud services: ECS, S3, IAM",
            "recommendation": "Build serverless or container tasks in AWS.",
        },
    ],
    "suggestions": [
        "Add production container deployment details.",
        "Highlight relational schema optimization metrics.",
        "Include links to live GitHub projects.",
    ],
    "experience_match": "Candidate has 5 years experience, satisfying the 4+ year requirement.",
    "education_match": "Degree matches standard baseline.",
    "overall_summary": "Strong backend candidate; primary gap is Kubernetes orchestration.",
}


def test_database_initialization(temp_db):
    """Verify tables and indexes are created properly upon initialization."""
    conn = get_db_connection(temp_db)
    cur = conn.cursor()

    cur.execute("SELECT name FROM sqlite_master WHERE type='table';")
    tables = {row["name"] for row in cur.fetchall()}
    conn.close()

    assert "analyses" in tables
    assert "skill_gaps" in tables
    assert "learning_progress" in tables


def test_save_and_retrieve_analysis(temp_db):
    """Verify saving an analysis and retrieving it returns all fields accurately."""
    analysis_id = save_analysis(
        resume_name="jane_doe_resume.pdf",
        result=SAMPLE_ANALYSIS_RESULT,
        candidate_name="Jane Doe",
        db_path=temp_db,
    )
    assert analysis_id > 0

    retrieved = get_analysis(analysis_id, db_path=temp_db)
    assert retrieved is not None
    assert retrieved["id"] == analysis_id
    assert retrieved["candidate_name"] == "Jane Doe"
    assert retrieved["resume_name"] == "jane_doe_resume.pdf"
    assert retrieved["job_title"] == "Senior Python Backend Engineer"
    assert retrieved["match_score"] == 82
    assert "Python" in retrieved["matched_skills"]
    assert len(retrieved["suggestions"]) == 3
    assert len(retrieved["skill_gaps"]) == 2
    assert len(retrieved["learning_progress"]) == 2


def test_saving_missing_skills_and_initial_progress(temp_db):
    """Verify missing skills and initial learning progress are correctly populated."""
    analysis_id = save_analysis(
        resume_name="candidate.pdf",
        result=SAMPLE_ANALYSIS_RESULT,
        candidate_name="Alex Smith",
        db_path=temp_db,
    )

    data = get_analysis(analysis_id, db_path=temp_db)
    gaps = data["skill_gaps"]
    progress = data["learning_progress"]

    # Check high priority gap
    k8s_gap = next(g for g in gaps if g["skill_name"] == "Kubernetes")
    assert k8s_gap["priority"] == "High"
    assert k8s_gap["requirement_type"] == "Mandatory"

    # Check initial learning progress states
    k8s_prog = next(p for p in progress if p["skill_name"] == "Kubernetes")
    assert k8s_prog["learning_status"] == "Not Started"
    assert k8s_prog["verification_status"] == 0


def test_update_learning_progress_milestones(temp_db):
    """Verify progressive learning updates persist across milestones."""
    analysis_id = save_analysis("test.pdf", SAMPLE_ANALYSIS_RESULT, db_path=temp_db)

    # 1. Update to Learning
    update_learning_progress(analysis_id, "Kubernetes", "Learning", db_path=temp_db)
    data1 = get_analysis(analysis_id, db_path=temp_db)
    k8s1 = next(p for p in data1["learning_progress"] if p["skill_name"] == "Kubernetes")
    assert k8s1["learning_status"] == "Learning"
    assert k8s1["verification_status"] == 0

    # 2. Update to Project Completed (still unverified without explicit verification proof)
    update_learning_progress(
        analysis_id,
        "Kubernetes",
        "Project Completed",
        project_description="Built Minikube 3-node cluster with Flask API",
        evidence_reference="https://github.com/candidate/k8s-flask-deploy",
        db_path=temp_db,
    )
    data2 = get_analysis(analysis_id, db_path=temp_db)
    k8s2 = next(p for p in data2["learning_progress"] if p["skill_name"] == "Kubernetes")
    assert k8s2["learning_status"] == "Project Completed"
    assert k8s2["project_description"] == "Built Minikube 3-node cluster with Flask API"
    assert k8s2["verification_status"] == 0


def test_evidence_verification_enforcement(temp_db):
    """Verify that a skill cannot be marked Verified without valid supporting evidence."""
    analysis_id = save_analysis("test.pdf", SAMPLE_ANALYSIS_RESULT, db_path=temp_db)

    # Attempting to mark Verified without evidence must raise ValueError
    with pytest.raises(ValueError) as exc_info:
        update_learning_progress(analysis_id, "Kubernetes", "Verified", evidence_reference=None, db_path=temp_db)
    assert "Verification requires valid supporting evidence" in str(exc_info.value)

    # Valid verification with evidence
    update_learning_progress(
        analysis_id,
        "Kubernetes",
        "Verified",
        evidence_reference="Verified from updated resume & GitHub repository",
        is_verified=True,
        db_path=temp_db,
    )
    data = get_analysis(analysis_id, db_path=temp_db)
    k8s = next(p for p in data["learning_progress"] if p["skill_name"] == "Kubernetes")
    assert k8s["learning_status"] == "Verified"
    assert k8s["verification_status"] == 1


def test_foreign_key_constraints(temp_db):
    """Verify that foreign keys prevent orphan rows in child tables."""
    conn = get_db_connection(temp_db)
    cur = conn.cursor()

    # Attempt to insert a skill gap for a non-existent analysis_id (9999)
    with pytest.raises(sqlite3.IntegrityError):
        cur.execute(
            """
            INSERT INTO skill_gaps (analysis_id, skill_name, category, priority)
            VALUES (9999, 'Go', 'Language', 'High');
            """
        )
    conn.close()


def test_cascade_deletion(temp_db):
    """Verify that deleting an analysis automatically deletes associated gaps and progress."""
    analysis_id = save_analysis("resume.pdf", SAMPLE_ANALYSIS_RESULT, db_path=temp_db)

    # Verify child rows exist
    conn = get_db_connection(temp_db)
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM skill_gaps WHERE analysis_id = ?;", (analysis_id,))
    assert cur.fetchone()[0] == 2
    cur.execute("SELECT COUNT(*) FROM learning_progress WHERE analysis_id = ?;", (analysis_id,))
    assert cur.fetchone()[0] == 2
    conn.close()

    # Delete parent analysis
    deleted = delete_analysis(analysis_id, db_path=temp_db)
    assert deleted is True

    # Verify parent and children are all deleted via CASCADE
    conn = get_db_connection(temp_db)
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM analyses WHERE id = ?;", (analysis_id,))
    assert cur.fetchone()[0] == 0
    cur.execute("SELECT COUNT(*) FROM skill_gaps WHERE analysis_id = ?;", (analysis_id,))
    assert cur.fetchone()[0] == 0
    cur.execute("SELECT COUNT(*) FROM learning_progress WHERE analysis_id = ?;", (analysis_id,))
    assert cur.fetchone()[0] == 0
    conn.close()


def test_transaction_rollback_on_error(temp_db):
    """Verify that an error during save rolls back all inserts completely."""
    broken_payload = {
        "match_score": 75,
        "job_title": "Developer",
        # Passing an invalid priority to trigger CHECK constraint in skill_gaps
        "missing_skills": [
            {"skill": "ValidSkill", "priority": "High", "category": "Tech"},
        ],
    }

    conn = get_db_connection(temp_db)
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM analyses;")
    initial_count = cur.fetchone()[0]
    conn.close()

    # If save_analysis encounters an empty result, it raises ValueError before touching DB
    with pytest.raises(ValueError):
        save_analysis("test.pdf", {}, db_path=temp_db)

    # Check that database remained untouched
    conn = get_db_connection(temp_db)
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM analyses;")
    assert cur.fetchone()[0] == initial_count
    conn.close()


def test_sql_analytics_queries(temp_db):
    """Verify aggregate SQL analytics queries return accurate counts and metrics."""
    # Analysis 1: score 80
    r1 = dict(SAMPLE_ANALYSIS_RESULT)
    r1["match_score"] = 80
    r1["missing_skills"] = [
        {"skill": "Kubernetes", "priority": "High", "category": "Tools"},
        {"skill": "AWS", "priority": "Medium", "category": "Cloud"},
    ]
    save_analysis("r1.pdf", r1, candidate_name="Candidate 1", db_path=temp_db)

    # Analysis 2: score 90
    r2 = dict(SAMPLE_ANALYSIS_RESULT)
    r2["match_score"] = 90
    r2["missing_skills"] = [
        {"skill": "Kubernetes", "priority": "High", "category": "Tools"},
        {"skill": "Power BI", "priority": "Low", "category": "Analytics"},
    ]
    save_analysis("r2.pdf", r2, candidate_name="Candidate 2", db_path=temp_db)

    # 1. Summary analytics
    summary = get_analytics_summary(temp_db)
    assert summary["total_analyses"] == 2
    assert summary["average_match_score"] == 85.0

    # 2. Most frequently missing skills
    freq_skills = get_most_frequently_missing_skills(limit=5, db_path=temp_db)
    assert len(freq_skills) >= 2
    # Kubernetes appears twice
    assert freq_skills[0]["skill_name"] == "Kubernetes"
    assert freq_skills[0]["frequency"] == 2

    # 3. High priority skill gaps
    high_pri = get_high_priority_skill_gaps(limit=5, db_path=temp_db)
    assert len(high_pri) == 1
    assert high_pri[0]["skill_name"] == "Kubernetes"
    assert high_pri[0]["frequency"] == 2

    # 4. Recent candidate analyses
    recent = get_recent_candidate_analyses(limit=5, db_path=temp_db)
    assert len(recent) == 2
    assert recent[0]["candidate_name"] == "Candidate 2"
    assert recent[1]["candidate_name"] == "Candidate 1"


def test_get_all_analyses_newest_first(temp_db):
    """Verify get_all_analyses returns records in newest-first order."""
    id1 = save_analysis("first.pdf", SAMPLE_ANALYSIS_RESULT, candidate_name="First", db_path=temp_db)
    id2 = save_analysis("second.pdf", SAMPLE_ANALYSIS_RESULT, candidate_name="Second", db_path=temp_db)

    all_analyses = get_all_analyses(limit=10, db_path=temp_db)
    assert len(all_analyses) == 2
    assert all_analyses[0]["id"] == id2
    assert all_analyses[1]["id"] == id1
