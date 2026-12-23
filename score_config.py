"""Centralized score thresholds and classification helpers.

Provides a single source of truth for:
1. Recruitment pipeline stage boundaries (used in SQL analytics and HR views).
2. Score badge / pill display thresholds and preserved visual color styles.
"""

from typing import Dict

# -----------------------------------------------------------------------------
# Recruitment Pipeline Stage Thresholds (inclusive lower bounds)
# -----------------------------------------------------------------------------
PIPELINE_SHORTLIST_MIN = 85  # Shortlisted: 85 and above
PIPELINE_REVIEW_MIN = 70     # Interview / Review: 70 - 84
PIPELINE_POTENTIAL_MIN = 50  # Lower-priority / Potential Fit: 50 - 69
# Below 50: Below Threshold (lowest category)

PIPELINE_REVIEW_MAX = PIPELINE_SHORTLIST_MIN - 1      # 84
PIPELINE_POTENTIAL_MAX = PIPELINE_REVIEW_MIN - 1      # 69

# -----------------------------------------------------------------------------
# Score Display / Badge Colour Thresholds (inclusive lower bounds)
# -----------------------------------------------------------------------------
SCORE_HIGH_MIN = 80    # High: 80 and above
SCORE_MEDIUM_MIN = 60  # Medium: 60 - 79
# Below 60: Low

# Preserved UI hex colors for KPI / detail score readouts
SCORE_COLOR_HIGH = "#15803d"
SCORE_COLOR_MEDIUM = "#854d0e"
SCORE_COLOR_LOW = "#b91c1c"


def classify_pipeline_stage(score: float) -> str:
    """Classify a numeric match score into its canonical pipeline stage key."""
    numeric_score = float(score or 0)
    if numeric_score >= PIPELINE_SHORTLIST_MIN:
        return "shortlisted"
    if numeric_score >= PIPELINE_REVIEW_MIN:
        return "interview"
    if numeric_score >= PIPELINE_POTENTIAL_MIN:
        return "potential"
    return "below_threshold"


def get_score_tier(score: float) -> str:
    """Classify a numeric score into 'high', 'medium', or 'low'."""
    numeric_score = float(score or 0)
    if numeric_score >= SCORE_HIGH_MIN:
        return "high"
    if numeric_score >= SCORE_MEDIUM_MIN:
        return "medium"
    return "low"


def get_score_pill_class(score: float) -> str:
    """Return CSS pill class ('score-high', 'score-mid', 'score-low')."""
    tier = get_score_tier(score)
    if tier == "high":
        return "score-high"
    if tier == "medium":
        return "score-mid"
    return "score-low"


def get_score_badge_class(score: float) -> str:
    """Return CSS badge class ('badge-high', 'badge-medium', 'badge-low')."""
    tier = get_score_tier(score)
    if tier == "high":
        return "badge-high"
    if tier == "medium":
        return "badge-medium"
    return "badge-low"


def get_score_color(score: float) -> str:
    """Return preserved hex color for prominent score displays."""
    tier = get_score_tier(score)
    if tier == "high":
        return SCORE_COLOR_HIGH
    if tier == "medium":
        return SCORE_COLOR_MEDIUM
    return SCORE_COLOR_LOW


def get_pipeline_threshold_metadata() -> Dict[str, int]:
    """Return pipeline stage range bounds for templates and diagnostics."""
    return {
        "shortlisted_min": PIPELINE_SHORTLIST_MIN,
        "review_min": PIPELINE_REVIEW_MIN,
        "review_max": PIPELINE_REVIEW_MAX,
        "potential_min": PIPELINE_POTENTIAL_MIN,
        "potential_max": PIPELINE_POTENTIAL_MAX,
    }
