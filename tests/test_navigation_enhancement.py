"""Tests for responsive hamburger navigation enhancement across HR and Candidate portals."""

import pathlib

import pytest

from app import app
import database
import database.db


PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent

HR_NAV_LINKS = [
    ("/hr/dashboard", "dashboard"),
    ("/hr/jobs", "jobs"),
    ("/hr/analyze", "analyze"),
    ("/hr/candidates", "candidates"),
    ("/hr/compare", "compare"),
    ("/hr/skill_gaps", "skill_gaps"),
    ("/hr/pipeline", "pipeline"),
    ("/hr/analytics", "analytics"),
    ("/hr/reports", "reports"),
    ("/hr/settings", "settings"),
]

CANDIDATE_NAV_LINKS = [
    ("/candidate/dashboard", "dashboard"),
    ("/candidate/resume", "resume"),
    ("/candidate/analyze", "analyze"),
    ("/candidate/skill_gaps", "skill_gaps"),
    ("/candidate/roadmap", "roadmap"),
    ("/candidate/progress", "progress"),
    ("/candidate/improvement", "improvement"),
    ("/candidate/jobs", "jobs"),
    ("/candidate/history", "history"),
    ("/candidate/settings", "settings"),
]


@pytest.fixture
def demo_client(tmp_path, monkeypatch):
    """Configure isolated SQLite test client in public demo mode."""
    db_file = str(tmp_path / "nav_test.db")
    database.db.init_db(db_file)
    monkeypatch.setattr(database.db, "DEFAULT_DB_PATH", db_file)
    monkeypatch.setattr(database, "DEFAULT_DB_PATH", db_file)
    monkeypatch.setitem(app.config, "TESTING", True)
    monkeypatch.setitem(app.config, "PUBLIC_DEMO_MODE", True)
    monkeypatch.setitem(app.config, "LOGIN_DISABLED", True)
    with app.test_client() as client:
        yield client


@pytest.mark.parametrize("path,active_slug", HR_NAV_LINKS)
def test_hr_navigation_links_and_active_highlight(demo_client, path, active_slug):
    """Verify every HR route loads 200, keeps all HR nav items, and highlights active item."""
    res = demo_client.get(path)
    assert res.status_code == 200
    html = res.data.decode("utf-8")

    # Accessible hamburger toggle, close icon, backdrop overlay, and brand name
    assert 'id="mobileMenuBtn"' in html
    assert 'aria-controls="appSidebar"' in html
    assert 'id="sidebarBackdrop"' in html
    assert "AI Resume Analyzer" in html
    assert "icon-hamburger" in html
    assert "icon-close" in html

    # All HR links remain present and exact active route is highlighted
    for href, _ in HR_NAV_LINKS:
        assert f'href="{href}"' in html

    active_fragment = f'href="{path}" class="nav-item active"'
    assert active_fragment in html
    assert f'href="{path}" class="nav-item active" title=' in html
    assert 'aria-current="page"' in html


@pytest.mark.parametrize("path,active_slug", CANDIDATE_NAV_LINKS)
def test_candidate_navigation_links_and_active_highlight(demo_client, path, active_slug):
    """Verify every Candidate route loads 200, keeps all nav items, and highlights active item."""
    res = demo_client.get(path)
    assert res.status_code == 200
    html = res.data.decode("utf-8")

    assert 'id="mobileMenuBtn"' in html
    assert 'aria-controls="appSidebar"' in html
    assert 'id="sidebarBackdrop"' in html
    assert "AI Resume Analyzer" in html
    assert "icon-hamburger" in html
    assert "icon-close" in html

    for href, _ in CANDIDATE_NAV_LINKS:
        assert f'href="{href}"' in html

    active_fragment = f'href="{path}" class="nav-item active"'
    assert active_fragment in html
    assert 'aria-current="page"' in html


def test_navigation_css_and_js_contain_responsive_breakpoints_and_storage():
    """Verify CSS transitions/breakpoints and localStorage/Escape JS handlers exist."""
    css = (PROJECT_ROOT / "frontend2" / "static" / "css" / "frontend2.css").read_text(encoding="utf-8")
    js = (PROJECT_ROOT / "frontend2" / "static" / "js" / "frontend2.js").read_text(encoding="utf-8")

    assert "--sidebar-compact-w: 72px;" in css
    assert "@media (min-width: 1025px)" in css
    assert "@media (min-width: 768px) and (max-width: 1024px)" in css
    assert "@media (max-width: 767px)" in css
    assert "body.sidebar-collapsed" in css
    assert "body.tablet-sidebar-expanded" in css
    assert "body.sidebar-open" in css
    assert "overflow-x: clip;" in css

    assert "ai_resume_sidebar_desktop" in js
    assert "ai_resume_sidebar_tablet" in js
    assert 'event.key !== "Escape"' in js
    assert "sidebarBackdrop" in js
