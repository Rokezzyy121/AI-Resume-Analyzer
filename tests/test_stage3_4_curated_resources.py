"""Stage 3.4 tests for externalized curated learning resources in roadmap_generator."""

import json
import os
from unittest.mock import patch

import pytest

import utils.roadmap_generator as rg
from utils.roadmap_generator import (
    CURATED_RESOURCES_PATH,
    clear_curated_resources_cache,
    generate_learning_roadmap,
    load_curated_skill_resources,
)


@pytest.fixture(autouse=True)
def clean_cache_and_offline_llm(monkeypatch):
    """Clear resource cache around tests and disable live LLM calls."""
    monkeypatch.setenv("GROQ_API_KEY", "your_groq_api_key_here")
    clear_curated_resources_cache()
    yield
    clear_curated_resources_cache()


EXPECTED_CURATED_SKILLS = {
    "python": {
        "urls": ["https://docs.python.org/3/tutorial/", "https://realpython.com/"],
        "duration": "2-3 weeks (15-20 hours)",
        "project_title": "Automated ETL & RESTful Data Service",
    },
    "kubernetes": {
        "urls": ["https://kubernetes.io/docs/tutorials/", "https://kube.academy/"],
        "duration": "3-4 weeks (25-30 hours)",
        "project_title": "Multi-Tier Web App Cluster Deployment",
    },
    "docker": {
        "urls": ["https://docs.docker.com/get-started/", "https://labs.play-with-docker.com/"],
        "duration": "1-2 weeks (10-12 hours)",
        "project_title": "Production Containerization Pipeline",
    },
    "sql": {
        "urls": ["https://www.postgresql.org/docs/", "https://sqlbolt.com/"],
        "duration": "2 weeks (12-15 hours)",
        "project_title": "E-Commerce Business Analytics Database",
    },
    "power bi": {
        "urls": ["https://learn.microsoft.com/en-us/power-bi/", "https://enterprisedna.co/"],
        "duration": "2-3 weeks (15-18 hours)",
        "project_title": "Executive Sales & Operations KPI Dashboard",
    },
    "aws": {
        "urls": ["https://skillbuilder.aws/", "https://aws.amazon.com/architecture/"],
        "duration": "3-4 weeks (20-25 hours)",
        "project_title": "Serverless Document Processing Pipeline",
    },
    "graphql": {
        "urls": ["https://graphql.org/learn/", "https://www.howtographql.com/"],
        "duration": "1-2 weeks (10-14 hours)",
        "project_title": "High-Performance GraphQL API Gateway",
    },
}


def test_curated_resources_path_is_relative_to_project():
    """Verify CURATED_RESOURCES_PATH points to data/curated_skill_resources.json inside the repo."""
    expected_suffix = os.path.join("data", "curated_skill_resources.json")
    assert CURATED_RESOURCES_PATH.endswith(expected_suffix)
    assert os.path.isfile(CURATED_RESOURCES_PATH)


def test_load_curated_skill_resources_loads_all_existing_skills():
    """Verify all 7 curated skills, URLs, durations, topics, projects, and guidance load intact."""
    data = load_curated_skill_resources()
    assert set(data.keys()) == set(EXPECTED_CURATED_SKILLS.keys())

    for skill, expected in EXPECTED_CURATED_SKILLS.items():
        entry = data[skill]
        assert len(entry["topics"]) >= 4
        assert [r["url"] for r in entry["resources"]] == expected["urls"]
        assert all(r["is_free"] is True for r in entry["resources"])
        assert entry["duration"] == expected["duration"]
        assert entry["project"]["title"] == expected["project_title"]
        assert entry["project"]["description"].strip()
        assert entry["project"]["deliverable"].strip()
        assert entry["resume_guidance"].strip()


def test_curated_resources_loader_caches_and_isolates_mutations():
    """Verify JSON file is read only once when cached and mutations don't leak back into cache."""
    with patch("utils.roadmap_generator.json.load", wraps=json.load) as spy_load:
        first = load_curated_skill_resources()
        second = load_curated_skill_resources()
        assert spy_load.call_count == 1

    first["python"]["topics"].append("Mutated Topic")
    third = load_curated_skill_resources()
    assert "Mutated Topic" not in third["python"]["topics"]
    assert third["python"]["topics"] == second["python"]["topics"]


def test_fallback_roadmap_all_curated_and_unknown_skills():
    """Verify fallback roadmap uses curated entries for known skills and generic template for unknown."""
    gaps = [
        {"skill": skill.title(), "category": "Tech", "priority": "High"}
        for skill in EXPECTED_CURATED_SKILLS
    ] + [{"skill": "ZigLang", "category": "Languages", "priority": "Low"}]

    roadmap = generate_learning_roadmap(gaps, job_title="Platform Engineer")
    assert roadmap["job_title"] == "Platform Engineer"
    assert roadmap["total_skills_to_learn"] == len(EXPECTED_CURATED_SKILLS) + 1
    assert len(roadmap["learning_plan"]) == len(EXPECTED_CURATED_SKILLS) + 1

    plans_by_skill = {p["skill"].lower(): p for p in roadmap["learning_plan"]}
    for skill, expected in EXPECTED_CURATED_SKILLS.items():
        plan = plans_by_skill[skill]
        assert [r["url"] for r in plan["recommended_resources"]] == expected["urls"]
        assert plan["estimated_duration"] == expected["duration"]
        assert plan["project_suggestion"]["title"] == expected["project_title"]

    unknown_plan = plans_by_skill["ziglang"]
    assert unknown_plan["estimated_duration"] == "2 weeks (12-15 hours)"
    assert "Official ZigLang Documentation" in [r["name"] for r in unknown_plan["recommended_resources"]]
    assert unknown_plan["project_suggestion"]["title"] == "Real-World ZigLang Integration Project"


def test_missing_curated_json_falls_back_gracefully(monkeypatch, tmp_path):
    """Verify missing JSON file does not crash and falls back to generic roadmap templates."""
    missing_path = str(tmp_path / "does_not_exist.json")
    monkeypatch.setattr(rg, "CURATED_RESOURCES_PATH", missing_path)
    clear_curated_resources_cache()

    loaded = load_curated_skill_resources()
    assert loaded == {}

    roadmap = generate_learning_roadmap(
        [{"skill": "Python", "category": "Programming", "priority": "High"}],
        job_title="Backend Developer",
    )
    plan = roadmap["learning_plan"][0]
    assert plan["skill"] == "Python"
    assert plan["project_suggestion"]["title"] == "Real-World Python Integration Project"
    assert plan["estimated_duration"] == "2 weeks (12-15 hours)"


@pytest.mark.parametrize(
    "bad_content",
    [
        "{not valid json",
        '["python", "sql"]',
        '"unexpected string"',
    ],
)
def test_malformed_curated_json_falls_back_gracefully(monkeypatch, tmp_path, bad_content):
    """Verify malformed JSON syntax or non-object root returns empty resources without failing."""
    bad_file = tmp_path / "bad_resources.json"
    bad_file.write_text(bad_content, encoding="utf-8")
    monkeypatch.setattr(rg, "CURATED_RESOURCES_PATH", str(bad_file))
    clear_curated_resources_cache()

    assert load_curated_skill_resources() == {}

    roadmap = generate_learning_roadmap(
        [{"skill": "Docker", "category": "DevOps", "priority": "Medium"}],
        job_title="DevOps Engineer",
    )
    assert len(roadmap["learning_plan"]) == 1
    assert roadmap["learning_plan"][0]["project_suggestion"]["title"] == "Real-World Docker Integration Project"


def test_partial_invalid_entries_in_curated_json_are_skipped(tmp_path):
    """Verify schema validation skips malformed individual skill entries while keeping valid ones."""
    valid_resources = load_curated_skill_resources()
    mixed = {
        "python": valid_resources["python"],
        "broken_missing_fields": {"topics": ["Only topics"]},
        "broken_bad_resource": {
            "topics": ["Topic 1"],
            "resources": [{"name": "Broken", "type": "Doc", "url": "https://example.com", "is_free": "yes"}],
            "project": {"title": "T", "description": "D", "deliverable": "G"},
            "duration": "1 week",
            "resume_guidance": "Write bullet points.",
        },
    }
    mixed_file = tmp_path / "mixed.json"
    mixed_file.write_text(json.dumps(mixed), encoding="utf-8")

    loaded = load_curated_skill_resources(str(mixed_file))
    assert list(loaded.keys()) == ["python"]
