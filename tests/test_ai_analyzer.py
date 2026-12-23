"""Unit tests for Advanced Missing Skills Analysis in AI Resume Analyzer.

Verifies:
1. Missing mandatory skills (High priority classification).
2. Missing preferred skills (Medium/Low priority classification).
3. Matched skills (Anti-hallucination validation against resume).
4. Skills mentioned without evidence (Mentioned status).
5. Duplicate skills handling and deduplication.
6. Empty or short job description rejection.
7. Empty resume rejection.
8. Invalid AI response and retry handling.
9. Match score clamping and sanitization.
10. Privacy protection in exceptions.

All tests run completely offline with mocked AI responses.
"""

import json
from unittest.mock import MagicMock

import pytest

from utils.ai_analyzer import (
    AIAnalysisError,
    APIConfigurationError,
    InvalidJobDescriptionError,
    ModelResponseError,
    analyze_resume,
    validate_and_clean_analysis,
)

SAMPLE_RESUME = (
    "Jane Doe. Senior Python Backend Developer with 5 years of experience. "
    "Expertise in Flask, SQLite, PostgreSQL, Docker, Git, and REST API microservices. "
    "Mentioned familiarity with GraphQL in side projects. "
    "Education: Bachelor of Science in Computer Science."
)

SAMPLE_JOB_DESC = (
    "We are hiring a Senior Python Engineer. Mandatory requirements include Python, Flask, "
    "and Kubernetes container management. Preferred skills include AWS, PostgreSQL, GraphQL, "
    "and Apache Kafka. 4+ years of relevant experience required."
)


def test_missing_mandatory_skills_high_priority():
    """Verify that mandatory job requirements not found in resume are flagged as High priority."""
    raw_ai_output = {
        "match_score": 75,
        "job_title": "Senior Python Engineer",
        "matched_skills": ["Python", "Flask", "PostgreSQL"],
        "missing_skills": [
            {
                "skill": "Kubernetes",
                "category": "Tools and Technologies",
                "requirement_type": "Mandatory",
                "status": "Not demonstrated",
                "priority": "High",
                "resume_evidence": "No supporting evidence found in resume",
                "job_requirement": "Mandatory requirement: Kubernetes container management",
                "recommendation": "Gain hands-on experience deploying clusters with minikube or EKS.",
            }
        ],
        "suggestions": ["Add Kubernetes hands-on projects to your technical experience."],
    }

    cleaned = validate_and_clean_analysis(raw_ai_output, SAMPLE_RESUME)

    assert len(cleaned["missing_skills"]) == 1
    gap = cleaned["missing_skills"][0]
    assert gap["skill"] == "Kubernetes"
    assert gap["requirement_type"] == "Mandatory"
    assert gap["status"] == "Not demonstrated"
    assert gap["priority"] == "High"
    assert "No supporting evidence" in gap["resume_evidence"]


def test_missing_preferred_skills_medium_priority():
    """Verify that preferred or optional skills not found are assigned Medium or Low priority."""
    raw_ai_output = {
        "match_score": 85,
        "job_title": "Senior Python Engineer",
        "matched_skills": ["Python", "Flask"],
        "missing_skills": [
            {
                "skill": "Apache Kafka",
                "category": "Tools and Technologies",
                "requirement_type": "Preferred",
                "status": "Not demonstrated",
                "priority": "Medium",
                "resume_evidence": "No supporting evidence found in resume",
                "job_requirement": "Preferred experience in Apache Kafka event streaming",
                "recommendation": "Highlight any event-driven architecture experience.",
            },
            {
                "skill": "Terraform",
                "category": "Tools and Technologies",
                "requirement_type": "Optional",
                "status": "Not demonstrated",
                "priority": "Low",
                "resume_evidence": "No supporting evidence found in resume",
                "job_requirement": "Optional IaC tooling",
                "recommendation": "Consider learning basic Terraform scripting.",
            },
        ],
        "suggestions": ["Include event streaming experience if applicable."],
    }

    cleaned = validate_and_clean_analysis(raw_ai_output, SAMPLE_RESUME)

    kafka_gap = next(m for m in cleaned["missing_skills"] if m["skill"] == "Apache Kafka")
    assert kafka_gap["priority"] == "Medium"
    assert kafka_gap["requirement_type"] == "Preferred"

    terraform_gap = next(m for m in cleaned["missing_skills"] if m["skill"] == "Terraform")
    assert terraform_gap["priority"] == "Low"
    assert terraform_gap["requirement_type"] == "Optional"


def test_matched_skills_verification():
    """Verify that matched skills are strictly validated against resume text to prevent hallucination."""
    raw_ai_output = {
        "match_score": 80,
        "job_title": "Python Developer",
        # 'Kubernetes' and 'C++' are NOT in SAMPLE_RESUME
        "matched_skills": ["Python", "Flask", "PostgreSQL", "Kubernetes", "C++"],
        "missing_skills": [],
        "suggestions": ["Good match overall."],
    }

    cleaned = validate_and_clean_analysis(raw_ai_output, SAMPLE_RESUME)

    # Validated against SAMPLE_RESUME
    assert "Python" in cleaned["matched_skills"]
    assert "Flask" in cleaned["matched_skills"]
    assert "PostgreSQL" in cleaned["matched_skills"]
    assert "Kubernetes" not in cleaned["matched_skills"]
    assert "C++" not in cleaned["matched_skills"]


def test_skills_mentioned_without_evidence():
    """Verify that skills present in the resume but lacking evidence get 'Mentioned' status."""
    raw_ai_output = {
        "match_score": 78,
        "job_title": "Senior Python Engineer",
        "matched_skills": ["Python", "Flask"],
        "missing_skills": [
            {
                "skill": "GraphQL",
                "category": "Frameworks and Libraries",
                "requirement_type": "Preferred",
                "status": "Mentioned",
                "priority": "Medium",
                "resume_evidence": "Mentioned familiarity with GraphQL in side projects",
                "job_requirement": "Production experience designing GraphQL APIs",
                "recommendation": "Expand upon side project architecture to detail schema design.",
            }
        ],
        "suggestions": ["Add measurable metrics to GraphQL work."],
    }

    cleaned = validate_and_clean_analysis(raw_ai_output, SAMPLE_RESUME)

    gap = cleaned["missing_skills"][0]
    assert gap["skill"] == "GraphQL"
    assert gap["status"] == "Mentioned"
    assert "Mentioned familiarity" in gap["resume_evidence"]


def test_duplicate_skills_deduplication():
    """Verify that duplicate skills within missing skills or overlapping with matched skills are resolved."""
    raw_ai_output = {
        "match_score": 75,
        "job_title": "Python Developer",
        "matched_skills": ["Python", "Flask"],
        "missing_skills": [
            {
                "skill": "AWS",
                "category": "Tools and Technologies",
                "requirement_type": "Preferred",
                "status": "Not demonstrated",
                "priority": "Medium",
            },
            {
                "skill": "AWS",  # Duplicate
                "category": "Cloud Tools",
                "requirement_type": "Preferred",
                "status": "Not demonstrated",
                "priority": "Medium",
            },
            {
                "skill": "Python",  # Already matched
                "category": "Programming Languages",
                "requirement_type": "Mandatory",
                "status": "Demonstrated",
            },
        ],
        "suggestions": ["Address cloud gap."],
    }

    cleaned = validate_and_clean_analysis(raw_ai_output, SAMPLE_RESUME)

    aws_count = sum(1 for m in cleaned["missing_skills"] if m["skill"].lower() == "aws")
    assert aws_count == 1
    # Python is already in matched_skills, so it should not appear as a missing skill
    assert not any(m["skill"].lower() == "python" for m in cleaned["missing_skills"])


def test_empty_job_description_rejected():
    """Verify that an empty or excessively short job description raises InvalidJobDescriptionError."""
    with pytest.raises(InvalidJobDescriptionError) as exc_info:
        analyze_resume(SAMPLE_RESUME, "")
    assert "minimum 50 characters" in str(exc_info.value).lower()

    with pytest.raises(InvalidJobDescriptionError) as exc_info2:
        analyze_resume(SAMPLE_RESUME, "Too short.")
    assert "minimum 50 characters" in str(exc_info2.value).lower()


def test_empty_resume_rejected():
    """Verify that an empty resume string raises AIAnalysisError."""
    with pytest.raises(AIAnalysisError) as exc_info:
        analyze_resume("", SAMPLE_JOB_DESC)
    assert "resume text is empty" in str(exc_info.value).lower()


def test_invalid_ai_response_handling_and_retry():
    """Verify that malformed model output triggers retry and raises ModelResponseError if invalid."""
    mock_client = MagicMock()
    mock_choice = MagicMock()
    mock_choice.message.content = "Not a JSON dictionary"
    mock_resp = MagicMock()
    mock_resp.choices = [mock_choice]
    mock_client.chat.completions.create.return_value = mock_resp

    with pytest.raises(ModelResponseError) as exc_info:
        analyze_resume(SAMPLE_RESUME, SAMPLE_JOB_DESC, client=mock_client, max_retries=1)

    assert "Failed to obtain valid analysis from AI model after retry" in str(exc_info.value)
    assert mock_client.chat.completions.create.call_count == 2


def test_score_clamping_and_data_types():
    """Verify match score is clamped properly (0 to 100) and structured summaries are created."""
    raw_data = {
        "match_score": 150,
        "job_title": "Backend Architect",
        "matched_skills": ["Python"],
        "missing_skills": [],
        "suggestions": [],
    }
    cleaned = validate_and_clean_analysis(raw_data, SAMPLE_RESUME)
    assert cleaned["match_score"] == 100
    assert cleaned["job_title"] == "Backend Architect"
    assert isinstance(cleaned["experience_match"], str)
    assert isinstance(cleaned["education_match"], str)
    assert isinstance(cleaned["overall_summary"], str)
    assert len(cleaned["suggestions"]) >= 3


def test_privacy_in_error_messages(monkeypatch):
    """Verify that personal data from the resume is never included in error messages."""
    sensitive_resume = "Confidential Contact: candidate@private.com SSN: 000-11-2222 ProjectSecretX"
    monkeypatch.setenv("GROQ_API_KEY", "your_groq_api_key_here")

    try:
        analyze_resume(sensitive_resume, SAMPLE_JOB_DESC)
    except Exception as exc:
        msg = str(exc)
        assert "candidate@private.com" not in msg
        assert "000-11-2222" not in msg
        assert "ProjectSecretX" not in msg
