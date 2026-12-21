"""Phase 1 Setup & Verification Tests.

Verifies environment dependencies and Flask application configuration.
These tests run without an external API key.
"""

import importlib.metadata


def test_dependency_imports():
    """Verify that all core libraries can be imported successfully."""
    import flask
    import pdfplumber
    import openai
    import pytest
    import dotenv

    assert importlib.metadata.version("flask")
    assert pdfplumber.__version__ is not None
    assert openai.__version__ is not None
    assert pytest.__version__ is not None
    assert dotenv.__file__ is not None


def test_flask_app_initialization():
    """Verify Flask application configuration."""
    from app import app

    assert app is not None
    assert app.secret_key is not None
    assert app.config["MAX_CONTENT_LENGTH"] == 16 * 1024 * 1024


def test_homepage_route():
    """Verify homepage route returns 200 OK and confirms app is running."""
    from app import app

    app.config["TESTING"] = True
    with app.test_client() as client:
        response = client.get("/")
        assert response.status_code == 200
        assert b"AI Resume Analyzer" in response.data
        assert b"Online &amp; Running" in response.data or b"Online & Running" in response.data
