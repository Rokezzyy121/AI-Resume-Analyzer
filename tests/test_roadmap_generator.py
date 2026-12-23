"""Unit tests for AI Skill Gap Reduction & Improvement Roadmap.

Tests:
1. Personalized learning roadmap generation.
2. Priority classification and weekly schedule ordering.
3. Duplicate skills handling.
4. Learning progress tracking and milestone transitions.
5. Evidence verification rule enforcement (no auto-verification).
6. Updated resume comparison and gap reduction.
7. No artificial reduction without resume evidence.
8. Fallback resilience on invalid AI responses.

All tests run completely offline with mocked AI responses.
"""

from unittest.mock import MagicMock

import pytest

from utils.roadmap_generator import (
    PROGRESS_LEARNING,
    PROGRESS_NOT_STARTED,
    PROGRESS_PRACTICING,
    PROGRESS_PROJECT_COMPLETED,
    PROGRESS_VERIFIED,
    SkillProgressTracker,
    compare_resume_analyses,
    generate_learning_roadmap,
)

@pytest.fixture(autouse=True)
def force_offline_llm(monkeypatch):
    """Ensure roadmap unit tests run deterministically offline without live API calls."""
    monkeypatch.setenv("GROQ_API_KEY", "your_groq_api_key_here")


SAMPLE_MISSING_SKILLS = [
    {
        "skill": "Kubernetes",
        "category": "Tools and Technologies",
        "requirement_type": "Mandatory",
        "status": "Not demonstrated",
        "priority": "High",
        "resume_evidence": "No supporting evidence found in resume",
        "job_requirement": "Mandatory: Kubernetes container management",
        "recommendation": "Deploy clusters on minikube or EKS.",
    },
    {
        "skill": "Power BI",
        "category": "Tools and Technologies",
        "requirement_type": "Preferred",
        "status": "Not demonstrated",
        "priority": "Medium",
        "resume_evidence": "No supporting evidence found in resume",
        "job_requirement": "Preferred: Power BI dashboard design",
        "recommendation": "Build interactive business reports.",
    },
    {
        "skill": "Terraform",
        "category": "Tools and Technologies",
        "requirement_type": "Optional",
        "status": "Not demonstrated",
        "priority": "Low",
        "resume_evidence": "No supporting evidence found in resume",
        "job_requirement": "Optional: Infrastructure as Code",
        "recommendation": "Learn basic Terraform HCL syntax.",
    },
]


def test_personalized_learning_roadmap_generation():
    """Verify roadmap produces complete, structured learning plans for missing skills."""
    roadmap = generate_learning_roadmap(SAMPLE_MISSING_SKILLS, job_title="Senior Python DevOps")

    assert roadmap["total_skills_to_learn"] == 3
    assert len(roadmap["learning_plan"]) == 3
    assert len(roadmap["weekly_roadmap"]) == 3
    assert roadmap["total_estimated_weeks"] == 3

    # Verify first plan (Kubernetes)
    k8s_plan = roadmap["learning_plan"][0]
    assert k8s_plan["skill"] == "Kubernetes"
    assert k8s_plan["priority"] == "High"
    assert len(k8s_plan["learning_objectives"]) >= 2
    assert len(k8s_plan["topics_to_study"]) >= 2
    assert len(k8s_plan["recommended_resources"]) >= 1
    assert "project_suggestion" in k8s_plan
    assert "deliverable" in k8s_plan["project_suggestion"]
    assert "verification_criteria" in k8s_plan


def test_priority_classification_ordering():
    """Verify roadmap organizes weekly schedule by Priority: High first, then Medium, then Low."""
    roadmap = generate_learning_roadmap(SAMPLE_MISSING_SKILLS, job_title="Senior Engineer")

    weekly = roadmap["weekly_roadmap"]
    assert weekly[0]["priority"] == "High"
    assert weekly[0]["focus_skills"] == ["Kubernetes"]

    assert weekly[1]["priority"] == "Medium"
    assert weekly[1]["focus_skills"] == ["Power BI"]

    assert weekly[2]["priority"] == "Low"
    assert weekly[2]["focus_skills"] == ["Terraform"]


def test_duplicate_skills_handling():
    """Verify that duplicate missing skills in input are resolved and planned only once."""
    gaps_with_duplicates = SAMPLE_MISSING_SKILLS + [
        {
            "skill": "Kubernetes",  # Duplicate
            "category": "Cloud Tools",
            "priority": "High",
        },
        {
            "skill": "Power BI",  # Duplicate
            "category": "Analytics",
            "priority": "Medium",
        },
    ]

    roadmap = generate_learning_roadmap(gaps_with_duplicates, job_title="Developer")

    assert roadmap["total_skills_to_learn"] == 3
    planned_skills = [p["skill"].lower() for p in roadmap["learning_plan"]]
    assert len(planned_skills) == len(set(planned_skills))


def test_empty_missing_skills_roadmap():
    """Verify that when no skills are missing, clean completion feedback is returned."""
    roadmap = generate_learning_roadmap([], job_title="Lead Developer")
    assert roadmap["total_skills_to_learn"] == 0
    assert roadmap["total_estimated_weeks"] == 0
    assert "No skill gaps identified" in roadmap["message"]


def test_learning_progress_tracking_states():
    """Verify candidate progress moves through valid states without skipping requirements."""
    tracker = SkillProgressTracker(SAMPLE_MISSING_SKILLS)

    summary = tracker.get_progress_summary()
    assert summary["total_tracked"] == 3
    assert summary["not_started"] == 3
    assert summary["completed_count"] == 0

    # Start learning Kubernetes
    updated = tracker.update_progress("Kubernetes", PROGRESS_LEARNING)
    assert updated["status"] == PROGRESS_LEARNING
    assert not updated["verified"]

    # Practice
    updated = tracker.update_progress("Kubernetes", PROGRESS_PRACTICING)
    assert updated["status"] == PROGRESS_PRACTICING
    assert not updated["verified"]

    # Candidate marks Project Completed
    updated = tracker.update_progress(
        "Kubernetes",
        PROGRESS_PROJECT_COMPLETED,
        evidence_type="GitHub Repo",
        evidence_detail="https://github.com/candidate/k8s-cluster-deployment",
    )
    assert updated["status"] == PROGRESS_PROJECT_COMPLETED
    # Critical rule: Self-reporting Project Completed does NOT mark verified=True
    assert not updated["verified"]


def test_evidence_verification_rule_enforcement():
    """Verify that a skill cannot be marked Verified without confirmed evidence."""
    tracker = SkillProgressTracker(SAMPLE_MISSING_SKILLS)

    # Attempting to mark Verified without evidence details must raise an error
    with pytest.raises(ValueError) as exc_info:
        tracker.update_progress("Kubernetes", PROGRESS_VERIFIED, evidence_type=None)
    assert "Verification requires valid evidence" in str(exc_info.value)

    # Valid evidence provided
    verified_item = tracker.update_progress(
        "Kubernetes",
        PROGRESS_VERIFIED,
        evidence_type="GitHub Repository & Live Ingress",
        evidence_detail="https://github.com/candidate/k8s-deployments",
    )
    assert verified_item["status"] == PROGRESS_VERIFIED
    assert verified_item["verified"] is True


def test_updated_resume_comparison_and_gap_reduction(monkeypatch):
    """Verify compare_resume_analyses detects newly demonstrated skills and computes improvements."""
    original_analysis = {
        "match_score": 70,
        "job_title": "Senior Python DevOps",
        "matched_skills": ["Python", "Flask", "Docker"],
        "missing_skills": [
            {"skill": "Kubernetes", "priority": "High"},
            {"skill": "AWS", "priority": "Medium"},
        ],
    }

    # Candidate updated resume with Kubernetes experience
    updated_resume_text = (
        "Jane Doe. Senior Python Developer with 5 years experience in Flask, Docker, and Kubernetes. "
        "Built production Kubernetes clusters with auto-scaling and Helm charts. Education: B.S. in CS."
    )
    job_desc = (
        "Seeking Senior Python DevOps engineer with strong Flask, Docker, Kubernetes, "
        "and AWS experience. 4+ years required."
    )

    # Mock analyze_resume to return Kubernetes as matched in updated analysis
    mock_updated_analysis = {
        "match_score": 85,
        "job_title": "Senior Python DevOps",
        "matched_skills": ["Python", "Flask", "Docker", "Kubernetes"],
        "missing_skills": [{"skill": "AWS", "priority": "Medium"}],
        "suggestions": ["Add AWS certifications."],
        "experience_match": "Meets experience requirements.",
        "education_match": "Meets education requirements.",
        "overall_summary": "Strong candidate who has closed the Kubernetes gap.",
    }

    monkeypatch.setattr(
        "utils.roadmap_generator.analyze_resume",
        lambda *args, **kwargs: mock_updated_analysis,
    )

    comparison = compare_resume_analyses(original_analysis, updated_resume_text, job_desc)

    assert comparison["original_match_score"] == 70
    assert comparison["updated_match_score"] == 85
    assert comparison["score_improvement"] == 15
    assert "Kubernetes" in comparison["newly_demonstrated_skills"]
    assert len(comparison["remaining_skill_gaps"]) == 1
    assert comparison["remaining_skill_gaps"][0]["skill"] == "AWS"
    assert comparison["coverage_improvement_pct"] > 0


def test_no_artificial_reduction_without_resume_evidence(monkeypatch):
    """Verify that missing skills do not decrease if updated resume does not demonstrate them."""
    original_analysis = {
        "match_score": 70,
        "job_title": "Senior Python DevOps",
        "matched_skills": ["Python", "Flask"],
        "missing_skills": [
            {"skill": "Kubernetes", "priority": "High"},
            {"skill": "AWS", "priority": "Medium"},
        ],
    }

    # Resume without any Kubernetes or AWS
    unchanged_resume = (
        "Jane Doe. Senior Python Developer with Flask experience only. "
        "Education: Bachelor of Science in Computer Science."
    )
    job_desc = "Seeking Python engineer with Flask, Kubernetes, and AWS."

    mock_analysis = {
        "match_score": 70,
        "job_title": "Senior Python DevOps",
        "matched_skills": ["Python", "Flask"],
        "missing_skills": [
            {"skill": "Kubernetes", "priority": "High"},
            {"skill": "AWS", "priority": "Medium"},
        ],
        "suggestions": ["Add Kubernetes experience."],
    }

    monkeypatch.setattr(
        "utils.roadmap_generator.analyze_resume",
        lambda *args, **kwargs: mock_analysis,
    )

    comparison = compare_resume_analyses(original_analysis, unchanged_resume, job_desc)

    # No newly demonstrated skills
    assert len(comparison["newly_demonstrated_skills"]) == 0
    assert len(comparison["remaining_skill_gaps"]) == 2
    assert comparison["score_improvement"] == 0


def test_invalid_ai_response_fallback_resilience():
    """Verify roadmap generator falls back cleanly to curated knowledge base when AI call fails."""
    broken_client = MagicMock()
    broken_client.chat.completions.create.side_effect = RuntimeError("OpenAI connection timeout")

    # Should not raise exception; instead falls back to curated engine
    roadmap = generate_learning_roadmap(
        SAMPLE_MISSING_SKILLS,
        job_title="DevOps Engineer",
        client=broken_client,
    )

    assert roadmap["total_skills_to_learn"] == 3
    assert len(roadmap["learning_plan"]) == 3
    assert len(roadmap["weekly_roadmap"]) == 3
    assert roadmap["weekly_roadmap"][0]["priority"] == "High"
