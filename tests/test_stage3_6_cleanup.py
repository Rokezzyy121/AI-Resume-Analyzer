"""Stage 3.6 regression tests for structural cleanup and startup configuration.

Verifies:
1. resolve_server_config() supports FLASK_HOST/HOST, PORT/FLASK_PORT, safe fallbacks,
   and forces debug=False in production.
2. Empty/unused Phase 1 artifacts (utils/job_generator.py, index.html, style.css) remain absent
   while active utility exports and dual-frontend templates remain intact.
3. No runtime Flask/utility/DB modules execute bare print() statements outside __main__.
"""

import ast
import pathlib
import re

import pytest

from app import app, resolve_frontend_folders, resolve_server_config
import database
import score_config
import utils


PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_resolve_server_config_defaults_and_overrides():
    """Verify environment-based host/port resolution and safe fallback on invalid ports."""
    assert resolve_server_config({}) == {"host": "127.0.0.1", "port": 5000, "debug": False}

    custom = resolve_server_config({"FLASK_HOST": "0.0.0.0", "PORT": "8080", "FLASK_DEBUG": "1"})
    assert custom == {"host": "0.0.0.0", "port": 8080, "debug": True}

    fallback_host_port = resolve_server_config({"HOST": "127.0.0.2", "FLASK_PORT": "5055"})
    assert fallback_host_port == {"host": "127.0.0.2", "port": 5055, "debug": False}

    invalid_port = resolve_server_config({"PORT": "not-a-number"})
    assert invalid_port["port"] == 5000

    out_of_range = resolve_server_config({"PORT": "70000"})
    assert out_of_range["port"] == 5000


def test_resolve_server_config_never_enables_debug_in_production():
    """Verify FLASK_ENV=production enforces debug=False even if FLASK_DEBUG=1."""
    prod_cfg = resolve_server_config(
        {
            "FLASK_ENV": "production",
            "FLASK_DEBUG": "1",
            "FLASK_HOST": "0.0.0.0",
            "PORT": "8000",
        }
    )
    assert prod_cfg == {"host": "0.0.0.0", "port": 8000, "debug": False}


def test_wsgi_app_ready_without_app_run():
    """Verify Flask WSGI app object exports cleanly for Gunicorn (app:app)."""
    assert app is not None
    assert callable(app.wsgi_app)
    assert resolve_frontend_folders({"FRONTEND_DIR": "frontend2"}) == ("frontend2/templates", "frontend2/static")
    assert resolve_frontend_folders({"FRONTEND_DIR": "legacy"}) == ("templates", "static")


def test_removed_unused_files_and_preserved_active_exports():
    """Verify dead stub/Phase-1 files were removed without breaking active modules or templates."""
    removed_paths = [
        PROJECT_ROOT / "utils" / "job_generator.py",
        PROJECT_ROOT / "templates" / "index.html",
        PROJECT_ROOT / "frontend2" / "templates" / "index.html",
        PROJECT_ROOT / "static" / "css" / "style.css",
    ]
    for path in removed_paths:
        assert not path.exists(), f"Unused file should stay removed: {path}"

    # Verify active exports remain importable
    for name in ("extract_text", "analyze_resume", "generate_learning_roadmap", "compare_resume_analyses"):
        assert hasattr(utils, name)
    for name in ("init_db", "save_analysis", "get_analysis", "get_analytics_summary"):
        assert hasattr(database, name)
    assert hasattr(score_config, "PIPELINE_SHORTLIST_MIN")


def test_all_rendered_templates_exist_in_both_frontend_sets():
    """Verify every render_template() target in app.py exists in both frontend2 and templates."""
    app_src = (PROJECT_ROOT / "app.py").read_text(encoding="utf-8")
    rendered = set(re.findall(r'render_template\(\s*["\']([^"\']+)["\']', app_src))
    assert len(rendered) >= 25

    for folder in ("frontend2/templates", "templates"):
        base = PROJECT_ROOT / folder
        for tmpl in rendered:
            assert (base / tmpl).is_file(), f"Missing rendered template {tmpl} in {folder}"


def test_no_runtime_print_statements_outside_main():
    """Verify production code modules do not use bare print() outside if __name__ == '__main__'."""
    modules = [
        PROJECT_ROOT / "app.py",
        PROJECT_ROOT / "score_config.py",
        PROJECT_ROOT / "database" / "db.py",
        PROJECT_ROOT / "utils" / "ai_analyzer.py",
        PROJECT_ROOT / "utils" / "pdf_extractor.py",
        PROJECT_ROOT / "utils" / "roadmap_generator.py",
    ]

    for mod_path in modules:
        tree = ast.parse(mod_path.read_text(encoding="utf-8"), str(mod_path))
        # Exclude statements nested directly inside an `if __name__ == "__main__":` block
        excluded_lines = set()
        for node in tree.body:
            if isinstance(node, ast.If):
                test_src = ast.unparse(node.test)
                if "__name__" in test_src and "__main__" in test_src:
                    for sub in ast.walk(node):
                        if hasattr(sub, "lineno"):
                            excluded_lines.add(sub.lineno)

        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "print"
                and node.lineno not in excluded_lines
            ):
                pytest.fail(f"Unexpected runtime print() in {mod_path.name}:{node.lineno}")
