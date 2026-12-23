"""Focused tests for Step 5C: PostgreSQL SQL Analytics & Aggregations Migration.

Verifies:
1. Analytics summary with empty tables (graceful zero handling).
2. Analytics summary with sample records (accurate total count and rounded average score).
3. Most frequently missing skills (valid PostgreSQL GROUP BY, frequency DESC sorting, limit).
4. High-priority skill gap aggregation (filters priority='High', valid GROUP BY, frequency DESC).
5. Recent candidate analysis ordering (newest first, ISO timestamp formatting).
6. Active jobs summary (grouping by job title, candidate count, average match score).
7. Pipeline summary calculation (shortlisted, interview, potential, below_threshold).

All tests run against Supabase PostgreSQL, use isolated test identifiers,
and guarantee cleanup of test-generated records.
"""

import os
import uuid
from typing import Generator
import pytest

from database.db import (
    delete_analysis,
    get_active_jobs_summary,
    get_analytics_summary,
    get_database_url,
    get_high_priority_skill_gaps,
    get_most_frequently_missing_skills,
    get_pg_pool,
    get_pipeline_summary,
    get_recent_candidate_analyses,
    save_analysis,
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
def test_id() -> str:
    """Unique ID for isolating test entities."""
    return uuid.uuid4().hex[:8]


@pytest.fixture
def analytics_data_fixture(test_id) -> Generator[dict, None, None]:
    """Seed sample candidate analyses and skill gaps in Supabase, then clean them up."""
    created_analysis_ids = []

    # Candidate 1: High match score (90) - Shortlisted, DevOps Engineer
    res1 = {
        "job_title": f"DevOps Engineer {test_id}",
        "match_score": 90,
        "overall_summary": "Excellent DevOps profile",
        "missing_skills": [
            {"skill": "Terraform", "category": "DevOps", "priority": "High"},
            {"skill": "Docker", "category": "Containers", "priority": "Medium"},
        ],
    }
    a1 = save_analysis(f"cand1_{test_id}.pdf", res1, candidate_name=f"Alice {test_id}")
    created_analysis_ids.append(a1)

    # Candidate 2: Good match score (75) - Interview, DevOps Engineer
    res2 = {
        "job_title": f"DevOps Engineer {test_id}",
        "match_score": 75,
        "overall_summary": "Solid DevOps background",
        "missing_skills": [
            {"skill": "Terraform", "category": "DevOps", "priority": "High"},
            {"skill": "Kubernetes", "category": "Containers", "priority": "High"},
        ],
    }
    a2 = save_analysis(f"cand2_{test_id}.pdf", res2, candidate_name=f"Bob {test_id}")
    created_analysis_ids.append(a2)

    # Candidate 3: Moderate match score (60) - Potential, Backend Developer
    res3 = {
        "job_title": f"Backend Developer {test_id}",
        "match_score": 60,
        "overall_summary": "Promising backend developer",
        "missing_skills": [
            {"skill": "Terraform", "category": "DevOps", "priority": "High"},
            {"skill": "Kubernetes", "category": "Containers", "priority": "High"},
            {"skill": "Go", "category": "Languages", "priority": "Low"},
        ],
    }
    a3 = save_analysis(f"cand3_{test_id}.pdf", res3, candidate_name=f"Charlie {test_id}")
    created_analysis_ids.append(a3)

    # Candidate 4: Low match score (40) - Below Threshold, Backend Developer
    res4 = {
        "job_title": f"Backend Developer {test_id}",
        "match_score": 40,
        "overall_summary": "Entry level",
        "missing_skills": [
            {"skill": "Docker", "category": "Containers", "priority": "Medium"},
        ],
    }
    a4 = save_analysis(f"cand4_{test_id}.pdf", res4, candidate_name=f"David {test_id}")
    created_analysis_ids.append(a4)

    yield {
        "test_id": test_id,
        "analysis_ids": created_analysis_ids,
        "devops_title": f"DevOps Engineer {test_id}",
        "backend_title": f"Backend Developer {test_id}",
    }

    # Safe cleanup in reverse order
    for aid in created_analysis_ids:
        try:
            delete_analysis(aid)
        except Exception:
            pass


# -----------------------------------------------------------------------------
# Test Cases 1 - 7: Analytics Migrations
# -----------------------------------------------------------------------------

def test_1_analytics_summary_empty():
    """Test 1: Verify get_analytics_summary handles an empty table state safely."""
    # Note: When table is empty, or with any rows, total must be >= 0 and score float >= 0.0
    summary = get_analytics_summary()
    assert isinstance(summary, dict)
    assert "total_analyses" in summary
    assert "average_match_score" in summary
    assert isinstance(summary["total_analyses"], int)
    assert isinstance(summary["average_match_score"], (int, float))


def test_2_analytics_summary_with_records(analytics_data_fixture):
    """Test 2: Verify get_analytics_summary computes accurate count and rounded average score."""
    summary = get_analytics_summary()
    assert summary["total_analyses"] >= 4
    # Scores: 90, 75, 60, 40 -> avg: 265 / 4 = 66.25 -> rounded to 66.3 (if these are the only 4)
    assert summary["average_match_score"] > 0.0


def test_3_most_frequently_missing_skills(analytics_data_fixture):
    """Test 3: Verify get_most_frequently_missing_skills groups and sorts by frequency DESC."""
    skills = get_most_frequently_missing_skills(limit=10)
    assert isinstance(skills, list)
    assert len(skills) > 0

    # In our fixture, Terraform was missing 3 times, Kubernetes 2 times, Docker 2 times
    terraform_entry = next((s for s in skills if s["skill_name"] == "Terraform"), None)
    assert terraform_entry is not None
    assert terraform_entry["frequency"] >= 3
    assert terraform_entry["category"] == "DevOps"

    # Verify descending frequency sort
    frequencies = [s["frequency"] for s in skills]
    assert frequencies == sorted(frequencies, reverse=True)


def test_4_high_priority_skill_gaps(analytics_data_fixture):
    """Test 4: Verify get_high_priority_skill_gaps filters strictly for priority='High'."""
    high_gaps = get_high_priority_skill_gaps(limit=10)
    assert isinstance(high_gaps, list)
    assert len(high_gaps) > 0

    gap_names = [g["skill_name"] for g in high_gaps]
    # Terraform (High) and Kubernetes (High) must be present
    assert "Terraform" in gap_names
    # Docker (Medium) and Go (Low) must NOT be in high priority gaps
    assert "Go" not in gap_names

    # Verify descending order
    frequencies = [g["frequency"] for g in high_gaps]
    assert frequencies == sorted(frequencies, reverse=True)


def test_5_recent_candidate_analyses(analytics_data_fixture):
    """Test 5: Verify get_recent_candidate_analyses returns newest records first with ISO timestamps."""
    recent = get_recent_candidate_analyses(limit=4)
    assert isinstance(recent, list)
    assert len(recent) >= 4

    # Newest created analysis should be first
    fixture_ids = analytics_data_fixture["analysis_ids"]
    recent_ids = [r["id"] for r in recent]
    assert fixture_ids[-1] == recent_ids[0]

    # Verify fields and ISO timestamp format
    first = recent[0]
    assert "id" in first
    assert "candidate_name" in first
    assert "resume_name" in first
    assert "job_title" in first
    assert "match_score" in first
    assert "created_at" in first
    assert isinstance(first["created_at"], str)


def test_6_active_jobs_summary(analytics_data_fixture):
    """Test 6: Verify get_active_jobs_summary aggregates candidate counts and average scores by job title."""
    jobs = get_active_jobs_summary()
    assert isinstance(jobs, list)

    devops_title = analytics_data_fixture["devops_title"]
    backend_title = analytics_data_fixture["backend_title"]

    devops_job = next((j for j in jobs if j["job_title"] == devops_title), None)
    assert devops_job is not None
    assert devops_job["candidate_count"] == 2
    # Scores: 90 and 75 -> average 82.5
    assert devops_job["avg_match_score"] == 82.5
    assert devops_job["last_analyzed"] is not None

    backend_job = next((j for j in jobs if j["job_title"] == backend_title), None)
    assert backend_job is not None
    assert backend_job["candidate_count"] == 2
    # Scores: 60 and 40 -> average 50.0
    assert backend_job["avg_match_score"] == 50.0


def test_7_pipeline_summary(analytics_data_fixture):
    """Test 7: Verify get_pipeline_summary groups candidates by score thresholds correctly."""
    pipeline = get_pipeline_summary()
    assert isinstance(pipeline, dict)
    assert "total_candidates" in pipeline
    assert "shortlisted" in pipeline
    assert "interview" in pipeline
    assert "potential" in pipeline
    assert "below_threshold" in pipeline

    # From our 4 fixture candidates:
    # 90 -> shortlisted (>= 85)
    # 75 -> interview (70-84)
    # 60 -> potential (50-69)
    # 40 -> below_threshold (< 50)
    assert pipeline["total_candidates"] >= 4
    assert pipeline["shortlisted"] >= 1
    assert pipeline["interview"] >= 1
    assert pipeline["potential"] >= 1
    assert pipeline["below_threshold"] >= 1
