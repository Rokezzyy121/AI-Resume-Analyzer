"""Stage 3.7 audit tests for dependencies, .env.example, and README consistency."""

import importlib.metadata
import pathlib
import re


PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_requirements_declares_verified_runtime_and_deployment_deps():
    """Verify requirements.txt declares all core runtime/test packages and psycopg2/gunicorn."""
    req_lines = [
        line.strip()
        for line in (PROJECT_ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    pkg_names = {re.split(r"[=<>!;]", line, maxsplit=1)[0].strip().lower() for line in req_lines}

    expected = {"flask", "pdfplumber", "python-dotenv", "openai", "psycopg2-binary", "gunicorn", "pytest"}
    assert expected.issubset(pkg_names)

    # All locally installed runtime packages remain importable cleanly
    for dist_name in ("Flask", "pdfplumber", "python-dotenv", "openai", "psycopg2-binary", "pytest"):
        assert importlib.metadata.version(dist_name)


def test_env_example_documents_all_app_env_vars_without_real_secrets():
    """Verify .env.example covers active config variables and contains only placeholder credentials."""
    env_text = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")

    required_vars = [
        "FLASK_APP",
        "FLASK_ENV",
        "FLASK_HOST",
        "PORT",
        "FLASK_DEBUG",
        "FRONTEND_DIR",
        "SECRET_KEY",
        "MAX_UPLOAD_MB",
        "SESSION_LIFETIME_HOURS",
        "PUBLIC_DEMO_MODE",
        "GROQ_API_KEY",
        "GROQ_BASE_URL",
        "MODEL_NAME",
        "AI_TEMPERATURE",
        "DATABASE_URL",
        "PG_POOL_MIN_CONN",
        "PG_POOL_MAX_CONN",
        "PG_CONNECT_TIMEOUT",
        "FORCE_SQLITE",
    ]
    for var in required_vars:
        assert var in env_text, f"Missing {var} in .env.example"

    # Must never contain real Groq or OpenAI secret key prefixes
    assert "gsk_" not in env_text
    assert "sk-proj-" not in env_text
    assert "SECRET_KEY=your_secret_key_here" in env_text
    assert "GROQ_API_KEY=your_groq_api_key_here" in env_text


def test_readme_accurate_files_and_no_stale_openai_gpt4o_references():
    """Verify README.md references real project files, Groq/Supabase/Gunicorn docs, and no stale refs."""
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")

    # Updated stack and deployment documentation
    assert "Groq" in readme
    assert "GROQ_API_KEY" in readme
    assert "Supabase" in readme
    assert "DATABASE_URL" in readme
    assert "gunicorn" in readme.lower()
    assert "PUBLIC_DEMO_MODE" in readme
    assert "SECRET_KEY" in readme

    # Must not document stale OPENAI_API_KEY or gpt-4o-mini or removed job_generator.py
    assert "OPENAI_API_KEY" not in readme
    assert "gpt-4o-mini" not in readme
    assert "job_generator.py" not in readme

    # Key referenced files exist on disk
    for rel_path in (
        "app.py",
        "score_config.py",
        "requirements.txt",
        ".env.example",
        ".gitignore",
        "data/curated_skill_resources.json",
        "database/db.py",
        "database/schema.sql",
        "database/new_supabase_schema.sql",
        "utils/pdf_extractor.py",
        "utils/ai_analyzer.py",
        "utils/roadmap_generator.py",
        "frontend2/templates/portal_select.html",
    ):
        assert (PROJECT_ROOT / rel_path).is_file(), f"README-documented path missing: {rel_path}"


def test_llm_roadmap_missing_subfields_normalized_safely():
    """Verify partial LLM roadmap JSON (omitting project_suggestion) is populated with safe defaults."""
    import json
    from unittest.mock import MagicMock
    from utils.roadmap_generator import generate_learning_roadmap

    mock_client = MagicMock()
    mock_client.chat.completions.create.return_value = MagicMock(
        choices=[
            MagicMock(
                message=MagicMock(
                    content=json.dumps(
                        {
                            "learning_plan": [
                                {
                                    "skill": "Kubernetes",
                                    "priority": "High",
                                }
                            ]
                        }
                    )
                )
            )
        ]
    )

    roadmap = generate_learning_roadmap(
        [{"skill": "Kubernetes", "priority": "High", "category": "DevOps"}],
        job_title="Platform Engineer",
        client=mock_client,
    )
    assert roadmap["learning_plan"][0]["project_suggestion"]["title"]
    assert roadmap["learning_plan"][0]["topics_to_study"]
    assert roadmap["learning_plan"][0]["recommended_resources"]
    assert roadmap["weekly_roadmap"]
    assert roadmap["total_estimated_weeks"] >= 1

