"""Unit tests for Phase 2: Resume PDF Text Extraction.

Tests all extraction scenarios including normal text PDFs, multi-page PDFs,
scanned PDFs, short text PDFs, corrupted files, empty files, and password errors.
These tests run without an external API key.
"""

import io
from unittest.mock import patch

import pytest
from pdfminer.pdfdocument import PDFPasswordIncorrect
from PIL import Image

from utils.pdf_extractor import (
    CorruptedPDFError,
    InsufficientTextError,
    InvalidPDFError,
    PasswordProtectedPDFError,
    PDFExtractionError,
    clean_whitespace,
    extract_resume_details,
    extract_text,
)


def _build_valid_pdf_bytes(pages_text: list[str]) -> bytes:
    """Helper to build a valid minimal multi-page PDF in memory."""
    font_id = 3
    curr_id = 4
    page_obj_ids = []
    page_objs = []
    content_objs = []

    for text in pages_text:
        p_id = curr_id
        c_id = curr_id + 1
        curr_id += 2
        page_obj_ids.append(p_id)

        stream_content = f"BT /F1 12 Tf 72 712 Td ({text}) Tj ET\n".encode("latin1")
        c_obj = (
            f"{c_id} 0 obj<</Length {len(stream_content)}>>stream\n".encode("latin1")
            + stream_content
            + b"endstream\nendobj\n"
        )
        p_obj = (
            f"{p_id} 0 obj<</Type/Page/MediaBox[0 0 612 792]/Parent 2 0 R"
            f"/Resources<</Font<</F1 {font_id} 0 R>>>>/Contents {c_id} 0 R>>endobj\n"
        ).encode("latin1")

        page_objs.append(p_obj)
        content_objs.append(c_obj)

    kids_str = " ".join(f"{pid} 0 R" for pid in page_obj_ids)
    catalog = b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    pages = f"2 0 obj<</Type/Pages/Kids[{kids_str}]/Count {len(pages_text)}>>endobj\n".encode("latin1")
    font = f"{font_id} 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\n".encode("latin1")

    all_objs = [catalog, pages, font]
    for p, c in zip(page_objs, content_objs):
        all_objs.append(p)
        all_objs.append(c)

    body = b""
    offsets = [0]
    for obj in all_objs:
        offsets.append(len(body) + 9)  # header %PDF-1.4\n is 9 bytes
        body += obj

    total_objs = len(all_objs) + 1
    xref = f"xref\n0 {total_objs}\n0000000000 65535 f \n".encode("latin1")
    for off in offsets[1:]:
        xref += f"{off:010d} 00000 n \n".encode("latin1")

    trailer = f"trailer<</Size {total_objs}/Root 1 0 R>>\nstartxref\n{len(body) + 9}\n%%EOF".encode("latin1")
    return b"%PDF-1.4\n" + body + xref + trailer


def _build_scanned_pdf_bytes() -> bytes:
    """Helper to generate an image-only (scanned) PDF with zero text layer."""
    img = Image.new("RGB", (300, 300), color=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PDF")
    return buf.getvalue()


# Sample resume text (>200 characters)
SAMPLE_RESUME_TEXT = (
    "Jane Doe - Senior Full-Stack Software Engineer with 6+ years of experience building scalable web applications. "
    "Core competencies include Python, Flask, Django, PostgreSQL, Docker, Kubernetes, and REST API development. "
    "Demonstrated success in architecting microservices, improving system performance by 40%, and leading agile engineering teams. "
    "Education: Bachelor of Science in Computer Science."
)


def test_normal_text_pdf_extraction():
    """Verify that text is correctly extracted from a normal text-based PDF resume."""
    pdf_bytes = _build_valid_pdf_bytes([SAMPLE_RESUME_TEXT])
    stream = io.BytesIO(pdf_bytes)

    result_text = extract_text(stream)

    assert isinstance(result_text, str)
    assert len(result_text) >= 200
    assert "Jane Doe" in result_text
    assert "Python, Flask" in result_text


def test_extract_resume_details_metadata():
    """Verify metadata dictionary returned by extract_resume_details."""
    pdf_bytes = _build_valid_pdf_bytes([SAMPLE_RESUME_TEXT])
    stream = io.BytesIO(pdf_bytes)

    details = extract_resume_details(stream, filename="candidate_resume.pdf")

    assert details["filename"] == "candidate_resume.pdf"
    assert details["total_pages"] == 1
    assert details["total_characters"] >= 200
    assert "Jane Doe" in details["extracted_text"]


def test_multi_page_pdf_extraction():
    """Verify multi-page PDF extracts all pages in sequential order."""
    page1_text = (
        "Page 1: Senior Software Engineer John Smith. Proficient in Python, SQL, Cloud Architecture, "
        "and automated CI/CD pipelines. Extensive experience leading distributed backend teams."
    )
    page2_text = (
        "Page 2: Education and Technical Certifications: B.S. in Software Engineering, AWS Certified Solutions Architect, "
        "and Certified Kubernetes Administrator. Published multiple technical articles."
    )

    pdf_bytes = _build_valid_pdf_bytes([page1_text, page2_text])
    stream = io.BytesIO(pdf_bytes)

    details = extract_resume_details(stream, filename="multipage.pdf")

    assert details["total_pages"] == 2
    assert "Page 1:" in details["extracted_text"]
    assert "Page 2:" in details["extracted_text"]
    # Ensure Page 1 text comes before Page 2 text
    assert details["extracted_text"].index("Page 1:") < details["extracted_text"].index("Page 2:")


def test_scanned_pdf_rejection():
    """Verify that an image-only (scanned) PDF raises InsufficientTextError."""
    pdf_bytes = _build_scanned_pdf_bytes()
    stream = io.BytesIO(pdf_bytes)

    with pytest.raises(InsufficientTextError) as exc_info:
        extract_text(stream)

    # Must be a ValueError subclass and explain scanned/image-based nature
    assert issubclass(InsufficientTextError, ValueError)
    error_msg = str(exc_info.value).lower()
    assert "scanned" in error_msg or "insufficient readable text" in error_msg


def test_insufficient_text_pdf_rejection():
    """Verify that a PDF with fewer than 200 characters is rejected."""
    short_text = "Brief note: John Doe, Developer."
    pdf_bytes = _build_valid_pdf_bytes([short_text])
    stream = io.BytesIO(pdf_bytes)

    with pytest.raises(InsufficientTextError) as exc_info:
        extract_text(stream)

    error_msg = str(exc_info.value)
    assert "minimum required is 200" in error_msg


def test_invalid_file_format_rejection():
    """Verify that a non-PDF file (e.g. plain text renamed to .pdf) is rejected."""
    fake_pdf = io.BytesIO(b"This is just a text file renamed to resume.pdf")

    with pytest.raises(InvalidPDFError) as exc_info:
        extract_text(fake_pdf)

    assert issubclass(InvalidPDFError, ValueError)
    assert "invalid file format" in str(exc_info.value).lower()


def test_empty_file_rejection():
    """Verify that a 0-byte file stream is rejected with a clear message."""
    empty_stream = io.BytesIO(b"")

    with pytest.raises(InvalidPDFError) as exc_info:
        extract_text(empty_stream)

    assert "empty (0 bytes)" in str(exc_info.value).lower()


def test_none_stream_rejection():
    """Verify that None passed as stream raises InvalidPDFError."""
    with pytest.raises(InvalidPDFError):
        extract_text(None)


def test_corrupted_pdf_rejection():
    """Verify that a file with a PDF header but corrupted body raises CorruptedPDFError."""
    corrupted_stream = io.BytesIO(b"%PDF-1.4\n<corrupted bytes with no valid xref or catalog>")

    with pytest.raises(CorruptedPDFError) as exc_info:
        extract_text(corrupted_stream)

    assert issubclass(CorruptedPDFError, ValueError)
    assert "corrupted or damaged" in str(exc_info.value).lower()


def test_password_protected_pdf_handling():
    """Verify that password-protected PDFs raise PasswordProtectedPDFError."""
    with patch("pdfplumber.open", side_effect=PDFPasswordIncorrect("File is encrypted")):
        dummy_stream = io.BytesIO(b"%PDF-1.4\nfake encrypted content")
        with pytest.raises(PasswordProtectedPDFError) as exc_info:
            extract_text(dummy_stream)

        assert issubclass(PasswordProtectedPDFError, ValueError)
        assert "password-protected" in str(exc_info.value).lower()


def test_clean_whitespace_normalization():
    """Verify whitespace cleaning logic handles tabs, extra spaces, and repeated blank lines."""
    messy_text = "  John   Doe   \r\n\r\n\r\n\r\n  Software   Engineer  \n\n   Skills:   Python,   Flask  "
    cleaned = clean_whitespace(messy_text)

    expected = "John Doe\n\nSoftware Engineer\n\nSkills: Python, Flask"
    assert cleaned == expected


def test_privacy_error_messages_contain_no_resume_data():
    """Verify that error messages never leak sensitive extracted text."""
    short_text = "Secret personal phone: 555-1234, SSN: 000-00-0000"
    pdf_bytes = _build_valid_pdf_bytes([short_text])
    stream = io.BytesIO(pdf_bytes)

    try:
        extract_text(stream)
    except ValueError as e:
        error_text = str(e)
        assert "555-1234" not in error_text
        assert "000-00-0000" not in error_text
        assert "Secret personal" not in error_text
