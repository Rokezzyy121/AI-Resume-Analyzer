"""Utility modules for AI Resume Analyzer."""

from .ai_analyzer import (
    AIAnalysisError,
    APIConfigurationError,
    InvalidJobDescriptionError,
    ModelResponseError,
    analyze_resume,
    validate_and_clean_analysis,
)
from .pdf_extractor import (
    CorruptedPDFError,
    InsufficientTextError,
    InvalidPDFError,
    PasswordProtectedPDFError,
    PDFExtractionError,
    extract_resume_details,
    extract_text,
)
from .roadmap_generator import (
    PROGRESS_LEARNING,
    PROGRESS_NOT_STARTED,
    PROGRESS_PRACTICING,
    PROGRESS_PROJECT_COMPLETED,
    PROGRESS_VERIFIED,
    VALID_PROGRESS_STATUSES,
    SkillProgressTracker,
    compare_resume_analyses,
    generate_learning_roadmap,
)

__all__ = [
    "extract_text",
    "extract_resume_details",
    "PDFExtractionError",
    "InvalidPDFError",
    "CorruptedPDFError",
    "PasswordProtectedPDFError",
    "InsufficientTextError",
    "analyze_resume",
    "validate_and_clean_analysis",
    "AIAnalysisError",
    "InvalidJobDescriptionError",
    "APIConfigurationError",
    "ModelResponseError",
    "generate_learning_roadmap",
    "SkillProgressTracker",
    "compare_resume_analyses",
    "VALID_PROGRESS_STATUSES",
    "PROGRESS_NOT_STARTED",
    "PROGRESS_LEARNING",
    "PROGRESS_PRACTICING",
    "PROGRESS_PROJECT_COMPLETED",
    "PROGRESS_VERIFIED",
]
