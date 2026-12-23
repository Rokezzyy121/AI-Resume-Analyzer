"""PDF Resume Text Extraction Module.

Extracts readable text from PDF resumes using pdfplumber, validates structure,
cleans whitespace, and provides friendly error handling for invalid, scanned,
corrupted, or password-protected files.
"""

import io
import os
import re
import sys
from typing import Any, Dict, Union

import pdfplumber
from pdfminer.pdfdocument import PDFEncryptionError, PDFPasswordIncorrect
from pdfminer.pdfparser import PDFSyntaxError
from pdfplumber.utils.exceptions import PdfminerException

try:
    from pypdfium2._helpers.misc import PdfiumError
except ImportError:
    PdfiumError = Exception  # Fallback if pypdfium2 is packaged differently

# Minimum character threshold required for a resume to be considered valid and readable
MIN_CHAR_COUNT: int = 200


class PDFExtractionError(ValueError):
    """Base exception for all PDF extraction and validation errors."""
    pass


class InvalidPDFError(PDFExtractionError):
    """Raised when the input is not a valid PDF document or is empty."""
    pass


class CorruptedPDFError(PDFExtractionError):
    """Raised when the PDF file appears damaged or corrupted."""
    pass


class PasswordProtectedPDFError(PDFExtractionError):
    """Raised when the PDF is encrypted or requires a password to open."""
    pass


class InsufficientTextError(PDFExtractionError):
    """Raised when extracted text contains fewer than the required character threshold."""
    pass


def clean_whitespace(text: str) -> str:
    """Normalize whitespace, remove excess blank lines, and strip lines.

    Args:
        text: Raw text extracted from a PDF page.

    Returns:
        Cleaned text with normalized spacing.
    """
    if not text:
        return ""

    # Normalize line breaks to standard Unix format
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")

    # Clean line-by-line: collapse repeated horizontal spaces/tabs
    cleaned_lines = []
    for line in normalized.split("\n"):
        collapsed = re.sub(r"[ \t]+", " ", line).strip()
        cleaned_lines.append(collapsed)

    joined = "\n".join(cleaned_lines)

    # Collapse 3 or more consecutive newlines down to 2
    condensed = re.sub(r"\n{3,}", "\n\n", joined)

    return condensed.strip()


def _prepare_stream(file_stream: Any) -> tuple:
    """Inspect and prepare a file stream for PDF processing.

    Returns:
        tuple: (prepared_stream, stream_closer_func_or_none)
    """
    if file_stream is None:
        raise InvalidPDFError("No file stream provided. Please provide a valid PDF file.")

    # Support raw bytes / bytearray
    if isinstance(file_stream, (bytes, bytearray)):
        if len(file_stream) == 0:
            raise InvalidPDFError("The PDF file is empty (0 bytes).")
        return io.BytesIO(file_stream), None

    # Support file path string or os.PathLike
    if isinstance(file_stream, (str, os.PathLike)):
        if not os.path.exists(file_stream):
            raise InvalidPDFError(f"File not found: '{file_stream}'")
        f = open(file_stream, "rb")
        return f, f.close

    # Support Werkzeug FileStorage or standard file-like streams
    stream = getattr(file_stream, "stream", file_stream)

    if hasattr(stream, "seek") and hasattr(stream, "tell"):
        stream.seek(0, io.SEEK_END)
        size = stream.tell()
        stream.seek(0)
        if size == 0:
            raise InvalidPDFError("The PDF file is empty (0 bytes).")

        header = stream.read(1024)
        stream.seek(0)
        if b"%PDF" not in header:
            raise InvalidPDFError("Invalid file format. The uploaded file does not contain a valid PDF signature.")

    return stream, None


def extract_resume_details(file_stream: Any, filename: str = "Uploaded Resume") -> Dict[str, Union[str, int]]:
    """Extract text and metadata from a PDF file stream with comprehensive validation.

    Args:
        file_stream: A file-like object, BytesIO, bytes, or file path.
        filename: Optional name of the PDF file for display/metadata.

    Returns:
        dict with keys:
            - filename: Name of the file.
            - total_pages: Number of pages in the PDF.
            - total_characters: Total character count of extracted text.
            - extracted_text: Cleaned, consolidated resume text.

    Raises:
        InvalidPDFError: When the file is not a valid PDF or is 0 bytes.
        PasswordProtectedPDFError: When the file is password-protected.
        CorruptedPDFError: When the PDF is damaged or corrupted.
        InsufficientTextError: When extracted text is under 200 characters (e.g. scanned).
        PDFExtractionError: For other unexpected extraction errors.
    """
    # Detect filename from object if available
    if filename == "Uploaded Resume" and hasattr(file_stream, "filename") and file_stream.filename:
        filename = file_stream.filename

    stream, closer = _prepare_stream(file_stream)

    try:
        try:
            pdf = pdfplumber.open(stream)
        except (PDFPasswordIncorrect, PDFEncryptionError):
            raise PasswordProtectedPDFError(
                "The PDF file is password-protected. Please remove password protection and try again."
            )
        except (PDFSyntaxError, PdfminerException, PdfiumError) as err:
            err_msg = str(err).lower()
            if "password" in err_msg or "encrypt" in err_msg:
                raise PasswordProtectedPDFError(
                    "The PDF file is password-protected. Please remove password protection and try again."
                )
            # If the file had a %PDF header but failed internal parsing, it is corrupted
            raise CorruptedPDFError("The PDF file appears to be corrupted or damaged and cannot be opened.")
        except Exception as err:
            err_msg = str(err).lower()
            if "password" in err_msg or "encrypt" in err_msg:
                raise PasswordProtectedPDFError(
                    "The PDF file is password-protected. Please remove password protection and try again."
                )
            raise PDFExtractionError(f"An unexpected error occurred while opening the PDF: {str(err)}")

        with pdf:
            if not pdf.pages:
                raise InsufficientTextError("The PDF contains no pages or extractable content.")

            extracted_pages = []
            for page_index, page in enumerate(pdf.pages, start=1):
                try:
                    page_raw = page.extract_text()
                except (PDFPasswordIncorrect, PDFEncryptionError):
                    raise PasswordProtectedPDFError(
                        "The PDF file is password-protected and page content cannot be read."
                    )
                except Exception:
                    page_raw = None

                if page_raw and page_raw.strip():
                    clean_page = clean_whitespace(page_raw)
                    if clean_page:
                        extracted_pages.append(clean_page)

            combined_text = "\n\n".join(extracted_pages).strip()
            total_chars = len(combined_text)

            if total_chars < MIN_CHAR_COUNT:
                raise InsufficientTextError(
                    f"The extracted text contains only {total_chars} character(s) (minimum required is {MIN_CHAR_COUNT}). "
                    "The PDF may be scanned, image-based, or contain insufficient readable text."
                )

            return {
                "filename": filename,
                "total_pages": len(pdf.pages),
                "total_characters": total_chars,
                "extracted_text": combined_text,
            }

    finally:
        if closer:
            closer()


def extract_text(file_stream: Any) -> str:
    """Extract readable text from a PDF resume.

    Main entry point for Phase 2 resume extraction.

    Args:
        file_stream: A PDF file stream, BytesIO, bytes, or file path.

    Returns:
        str: Clean extracted text from every page combined in order.

    Raises:
        ValueError: If the PDF is invalid, empty, corrupted, password-protected,
                    or contains fewer than 200 characters.
    """
    details = extract_resume_details(file_stream)
    return str(details["extracted_text"])


if __name__ == "__main__":
    # Command-line testing helper for manual resume verification
    if len(sys.argv) < 2:
        print("Usage: python -m utils.pdf_extractor <path_to_pdf>")
        sys.exit(1)

    input_path = sys.argv[1]
    if not os.path.exists(input_path):
        print(f"Error: File '{input_path}' not found.")
        sys.exit(1)

    try:
        result = extract_resume_details(input_path, filename=os.path.basename(input_path))
        print("=" * 60)
        print("PDF RESUME EXTRACTION RESULT")
        print("=" * 60)
        print(f"Filename:           {result['filename']}")
        print(f"Number of Pages:    {result['total_pages']}")
        print(f"Total Characters:   {result['total_characters']}")
        print("=" * 60)
        print("Extracted Resume Text:")
        print("-" * 60)
        print(result["extracted_text"])
        print("=" * 60)
    except ValueError as e:
        print(f"Extraction Error: {e}")
        sys.exit(1)
