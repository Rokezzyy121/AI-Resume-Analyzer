"""Stage 3.2 Shared Resume Analysis Pipeline Refactoring Tests.

Covers:
1. Direct unit tests of _process_resume_analysis() and ResumeWorkflowError.
2. HR resume analysis route (/hr/analyze) with valid, invalid PDF, extraction, AI, and DB failures.
3. Candidate resume analysis route (/candidate/analyze) with user_id ownership preservation.
4. Candidate ownership enforcement across analysis detail views when PUBLIC_DEMO_MODE=False.
"""

import io
from unittest.mock import patch
import pytest
from werkzeug.datastructures import FileStorage

from app import (
    ResumeWorkflowError,
    _process_resume_analysis,
    app,
)
import database
import database.db
from utils.ai_analyzer import AIAnalysisError
from utils.pdf_extractor import InsufficientTextError


SAMPLE_ANALYSIS_RESULT = {
    "match_score": 86,
    "job_title": "Senior Backend Engineer",
    "matched_skills": ["Python", "Flask", "PostgreSQL"],
    "missing_skills": [
        {
            "skill": "Kubernetes",
            "category": "Tools and Technologies",
            "priority": "High",
            "requirement_type": "Mandatory",
            "status": "Not demonstrated",
            "resume_evidence": "None",
            "recommendation": "Deploy apps to Kubernetes.",
        }
    ],
    "suggestions": ["Add Kubernetes lab.", "Quantify API latency.", "Include CI/CD metrics."],
    "experience_match": "Meets experience requirements.",
    "education_match": "Verified.",
    "overall_summary": "Strong backend fit.",
}

VALID_JD = "Seeking a Senior Python Engineer experienced with Flask, Docker, PostgreSQL, and Kubernetes."
VALID_RESUME_TEXT = "Senior Python Engineer with 6 years building Flask APIs and PostgreSQL backends. " * 4


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    """Isolated temporary SQLite DB fixture."""
    test_db = str(tmp_path / "stage3_2.db")
    database.db.init_db(test_db)
    monkeypatch.setattr(database.db, "DEFAULT_DB_PATH", test_db)
    monkeypatch.setattr(database, "DEFAULT_DB_PATH", test_db)
    monkeypatch.setitem(app.config, "TESTING", True)
    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", False)
    return test_db


# -----------------------------------------------------------------------------
# 1. Direct Shared Helper Tests (_process_resume_analysis)
# -----------------------------------------------------------------------------

def test_shared_helper_input_and_file_validation(isolated_db):
    """Verify _process_resume_analysis enforces title, JD length, file presence, and .pdf extension."""
    dummy_pdf = FileStorage(stream=io.BytesIO(b"%PDF-1.4 data"), filename="resume.pdf")

    # Missing title
    with pytest.raises(ResumeWorkflowError) as err_title:
        _process_resume_analysis(dummy_pdf, "   ", VALID_JD)
    assert "target job title" in err_title.value.message.lower()

    # Short JD (< 50 chars)
    with pytest.raises(ResumeWorkflowError) as err_jd:
        _process_resume_analysis(dummy_pdf, "Engineer", "Too short")
    assert "minimum 50 characters" in err_jd.value.message.lower()

    # Missing file
    with pytest.raises(ResumeWorkflowError) as err_missing:
        _process_resume_analysis(None, "Engineer", VALID_JD)
    assert "pdf" in err_missing.value.message.lower()

    # Non-PDF file
    bad_ext = FileStorage(stream=io.BytesIO(b"doc"), filename="resume.docx")
    with pytest.raises(ResumeWorkflowError) as err_ext:
        _process_resume_analysis(bad_ext, "Engineer", VALID_JD)
    assert "unsupported file format" in err_ext.value.message.lower()


def test_shared_helper_extraction_ai_and_db_failures(isolated_db):
    """Verify extraction, AI, and database errors raise clean ResumeWorkflowError without leaks."""
    pdf_file = FileStorage(stream=io.BytesIO(b"%PDF-1.4 valid"), filename="alice_cv.pdf")

    # 1. Extraction ValueError (e.g. scanned PDF)
    with patch("app.extract_text", side_effect=InsufficientTextError("PDF appears scanned.")):
        with pytest.raises(ResumeWorkflowError) as err_scan:
            _process_resume_analysis(pdf_file, "Engineer", VALID_JD)
        assert "scanned" in err_scan.value.message.lower()

    # 2. Extraction unexpected Exception
    with patch("app.extract_text", side_effect=RuntimeError("corrupt binary")):
        with pytest.raises(ResumeWorkflowError) as err_ext_unexp:
            _process_resume_analysis(pdf_file, "Engineer", VALID_JD)
        assert "corrupted" in err_ext_unexp.value.message.lower()

    # 3. AIAnalysisError
    with patch("app.extract_text", return_value=VALID_RESUME_TEXT), \
         patch("app.analyze_resume", side_effect=AIAnalysisError("Groq rate limit exceeded.")):
        with pytest.raises(ResumeWorkflowError) as err_ai:
            _process_resume_analysis(pdf_file, "Engineer", VALID_JD)
        assert "groq rate limit" in err_ai.value.message.lower()

    # 4. Unexpected AI exception
    with patch("app.extract_text", return_value=VALID_RESUME_TEXT), \
         patch("app.analyze_resume", side_effect=RuntimeError("unexpected failure")):
        with pytest.raises(ResumeWorkflowError) as err_ai_unexp:
            _process_resume_analysis(pdf_file, "Engineer", VALID_JD)
        assert "unexpected error" in err_ai_unexp.value.message.lower()

    # 5. Database save exception
    with patch("app.extract_text", return_value=VALID_RESUME_TEXT), \
         patch("app.analyze_resume", return_value=SAMPLE_ANALYSIS_RESULT), \
         patch("app.save_analysis", side_effect=RuntimeError("db write failed")):
        with pytest.raises(ResumeWorkflowError) as err_db:
            _process_resume_analysis(pdf_file, "Engineer", VALID_JD)
        assert "failed to save" in err_db.value.message.lower()


def test_shared_helper_success_preserves_user_id(isolated_db):
    """Verify _process_resume_analysis persists analysis cleanly for both HR and Candidate ownership."""
    uid = database.db.create_user("Alice Owner", "alice_s32@test.com", "hash", role="candidate", db_path=isolated_db)
    pdf_hr = FileStorage(stream=io.BytesIO(b"%PDF-1.4 hr"), filename="hr_cand.pdf")
    pdf_cand = FileStorage(stream=io.BytesIO(b"%PDF-1.4 cand"), filename="cand_own.pdf")

    with patch("app.extract_text", return_value=VALID_RESUME_TEXT), \
         patch("app.analyze_resume", return_value=SAMPLE_ANALYSIS_RESULT):

        hr_id, hr_res = _process_resume_analysis(
            file=pdf_hr,
            job_title="Senior Backend Engineer",
            job_description=VALID_JD,
            candidate_name="HR Screened",
            user_id=None,
        )
        assert hr_id > 0
        assert hr_res["match_score"] == 86
        saved_hr = database.db.get_analysis(hr_id, db_path=isolated_db)
        assert saved_hr["user_id"] is None

        cand_id, cand_res = _process_resume_analysis(
            file=pdf_cand,
            job_title="Senior Backend Engineer",
            job_description=VALID_JD,
            candidate_name="Alice Owner",
            user_id=uid,
            include_roadmap=True,
        )
        assert cand_id > 0
        saved_cand = database.db.get_analysis(cand_id, db_path=isolated_db)
        assert saved_cand["user_id"] == uid


# -----------------------------------------------------------------------------
# 2. Route Integration & Candidate Ownership Tests
# -----------------------------------------------------------------------------

def test_hr_and_candidate_analyze_routes_and_ownership(isolated_db, monkeypatch):
    """Verify HR and Candidate analyze routes work end-to-end and enforce ownership when auth enabled."""
    monkeypatch.setitem(app.config, "PUBLIC_DEMO_MODE", False)
    monkeypatch.setitem(app.config, "LOGIN_DISABLED", False)

    hr_uid = database.db.create_user("HR User", "hr_s32@test.com", "hash", role="hr", db_path=isolated_db)
    cand_a_uid = database.db.create_user("Cand A", "cand_a_s32@test.com", "hash", role="candidate", db_path=isolated_db)
    cand_b_uid = database.db.create_user("Cand B", "cand_b_s32@test.com", "hash", role="candidate", db_path=isolated_db)

    with app.test_client() as client:
        # 1. HR submits valid resume -> saved with user_id=None and redirects to /hr/candidates/<id>
        with client.session_transaction() as sess:
            sess["user_id"] = hr_uid
            sess["user_name"] = "HR User"
            sess["user_role"] = "hr"

        with patch("app.extract_text", return_value=VALID_RESUME_TEXT), \
             patch("app.analyze_resume", return_value=SAMPLE_ANALYSIS_RESULT):
            res_hr = client.post(
                "/hr/analyze",
                data={
                    "candidate_name": "Evaluated Dev",
                    "job_title": "Senior Backend Engineer",
                    "job_description": VALID_JD,
                    "resume": (io.BytesIO(b"%PDF-1.4 hr"), "hr_upload.pdf"),
                },
                follow_redirects=False,
            )
            assert res_hr.status_code == 302
            assert "/hr/candidates/" in res_hr.location
            hr_aid = int(res_hr.location.rstrip("/").split("/")[-1])
            assert database.db.get_analysis(hr_aid, db_path=isolated_db)["user_id"] is None

        # 2. HR error handling (AI failure) preserves HR error flash and redirects to /hr/analyze
        with patch("app.extract_text", return_value=VALID_RESUME_TEXT), \
             patch("app.analyze_resume", side_effect=AIAnalysisError("Invalid Groq key")):
            res_hr_err = client.post(
                "/hr/analyze",
                data={
                    "job_title": "Backend",
                    "job_description": VALID_JD,
                    "resume": (io.BytesIO(b"%PDF-1.4 hr"), "hr_err.pdf"),
                },
                follow_redirects=True,
            )
            assert res_hr_err.status_code == 200
            assert b"AI Evaluation failed" in res_hr_err.data

        # 3. Candidate A submits resume -> owned by Candidate A; Candidate B gets 403
        with client.session_transaction() as sess:
            sess.clear()
            sess["user_id"] = cand_a_uid
            sess["user_name"] = "Cand A"
            sess["user_role"] = "candidate"

        with patch("app.extract_text", return_value=VALID_RESUME_TEXT), \
             patch("app.analyze_resume", return_value=SAMPLE_ANALYSIS_RESULT):
            res_cand = client.post(
                "/candidate/analyze",
                data={
                    "job_title": "Senior Backend Engineer",
                    "job_description": VALID_JD,
                    "resume": (io.BytesIO(b"%PDF-1.4 cand_a"), "cand_a.pdf"),
                },
                follow_redirects=False,
            )
            assert res_cand.status_code == 302
            assert "/candidate/analysis/" in res_cand.location
            cand_aid = int(res_cand.location.rstrip("/").split("/")[-1])
            assert database.db.get_analysis(cand_aid, db_path=isolated_db)["user_id"] == cand_a_uid

        # Candidate A can view own analysis
        assert client.get(f"/candidate/analysis/{cand_aid}").status_code == 200

        # Candidate B is blocked with 403
        with client.session_transaction() as sess:
            sess["user_id"] = cand_b_uid
            sess["user_name"] = "Cand B"
            sess["user_role"] = "candidate"

        assert client.get(f"/candidate/analysis/{cand_aid}").status_code == 403

        # Candidate error handling preserves Candidate error flash
        with patch("app.extract_text", side_effect=InsufficientTextError("Scanned PDF detected")):
            res_cand_err = client.post(
                "/candidate/analyze",
                data={
                    "job_title": "Backend",
                    "job_description": VALID_JD,
                    "resume": (io.BytesIO(b"%PDF-1.4 scan"), "scan.pdf"),
                },
                follow_redirects=True,
            )
            assert res_cand_err.status_code == 200
            assert b"Resume extraction failed" in res_cand_err.data
