"""AI Resume Analysis Engine.

Compares resume text against a job description using an LLM in JSON mode,
evaluates mandatory and preferred skill requirements, classifies skill gap priorities,
validates the response, clamps scores, filters hallucinated skills against
the resume text, and implements retry logic.
"""

import json
import logging
import os
import re
from typing import Any, Dict, List, Mapping, Optional

import openai
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

# Input truncation limits to prevent excessive token usage
MAX_JOB_DESCRIPTION_CHARS = 6000
MAX_RESUME_CHARS = 8000
MIN_JOB_DESCRIPTION_CHARS = 50

# Default Groq configuration if not specified in environment
DEFAULT_MODEL = "openai/gpt-oss-120b"
DEFAULT_TEMPERATURE = 0.0
GROQ_BASE_URL = "https://api.groq.com/openai/v1"


def get_model_name(env: Optional[Mapping[str, str]] = None) -> str:
    """Resolve active Groq model name from MODEL_NAME environment variable."""
    source = os.environ if env is None else env
    raw = str(source.get("MODEL_NAME", DEFAULT_MODEL)).strip()
    return raw or DEFAULT_MODEL


def get_temperature(env: Optional[Mapping[str, str]] = None) -> float:
    """Resolve Groq sampling temperature from AI_TEMPERATURE (default: 0.0)."""
    source = os.environ if env is None else env
    raw = source.get("AI_TEMPERATURE")
    if raw is None or not str(raw).strip():
        return DEFAULT_TEMPERATURE
    try:
        val = float(str(raw).strip())
        if 0.0 <= val <= 1.0:
            return val
        logger.warning("AI_TEMPERATURE out of range [0.0, 1.0]; using default %.1f", DEFAULT_TEMPERATURE)
        return DEFAULT_TEMPERATURE
    except (ValueError, TypeError):
        logger.warning("Invalid AI_TEMPERATURE value; using default %.1f", DEFAULT_TEMPERATURE)
        return DEFAULT_TEMPERATURE


def get_groq_base_url(env: Optional[Mapping[str, str]] = None) -> str:
    """Resolve Groq OpenAI-compatible base URL from GROQ_BASE_URL."""
    source = os.environ if env is None else env
    raw = str(source.get("GROQ_BASE_URL", GROQ_BASE_URL)).strip()
    return raw or GROQ_BASE_URL

# Standard Skill Categories
VALID_CATEGORIES = (
    "Mandatory Technical Skills",
    "Preferred Technical Skills",
    "Programming Languages",
    "Frameworks and Libraries",
    "Tools and Technologies",
    "Soft Skills",
    "Certifications",
    "Domain Knowledge",
    "Technical Skill",
)

VALID_REQUIREMENT_TYPES = ("Mandatory", "Preferred", "Optional")
VALID_STATUSES = ("Demonstrated", "Mentioned", "Not demonstrated")
VALID_PRIORITIES = ("High", "Medium", "Low")


class AIAnalysisError(Exception):
    """Base exception for AI analysis failures."""
    pass


class InvalidJobDescriptionError(AIAnalysisError):
    """Raised when the job description is missing or too short."""
    pass


class APIConfigurationError(AIAnalysisError):
    """Raised when the Groq API key is missing or improperly configured."""
    pass


class ModelResponseError(AIAnalysisError):
    """Raised when the model response fails validation or cannot be parsed."""
    pass


ANALYSIS_PROMPT_TEMPLATE = """You are an expert HR recruiter and ATS (Applicant Tracking System) specialist.
Compare the candidate's resume with the target job description to perform an in-depth match and skill gap analysis.

STEP 1: JOB REQUIREMENT EXTRACTION & CLASSIFICATION
Extract key job requirements from the job description and categorize them into:
1. Mandatory Technical Skills
2. Preferred Technical Skills
3. Programming Languages
4. Frameworks and Libraries
5. Tools and Technologies
6. Soft Skills
7. Certifications
8. Domain Knowledge

STEP 2: RESUME SKILL VERIFICATION
Compare each requirement against the extracted resume text:
- "Demonstrated": Clearly supported by work experience, projects, or achievements in the resume.
- "Mentioned": Listed or mentioned in the resume, but lacks depth or supporting evidence.
- "Not demonstrated": No supporting evidence found in the resume. (Do not state the candidate lacks the skill in real life; frame strictly as "Not demonstrated in resume").

STEP 3: PRIORITY CLASSIFICATION FOR SKILL GAPS
For any requirement that is NOT fully demonstrated, assign priority:
- "High": Mandatory job requirement not demonstrated in the resume.
- "Medium": Important/preferred job requirement not demonstrated, or mandatory skill only mentioned without evidence.
- "Low": Additional or optional requirement not demonstrated.

STEP 4: SCORING
Compute an objective match score (0 to 100) based on:
- Mandatory skill coverage (highest weight)
- Preferred skill coverage
- Relevant years and depth of experience
- Relevant qualifications and education
- Job-related evidence
Do not simply count skills. Use a consistent, explainable scoring approach. Never consider protected personal characteristics.

RETURN ONLY A VALID JSON OBJECT MATCHING THIS EXACT SCHEMA:
{{
  "match_score": <integer 0-100>,
  "job_title": "<target job title extracted from job description>",
  "matched_skills": ["<fully demonstrated skill 1>", "<fully demonstrated skill 2>", ...],
  "missing_skills": [
    {{
      "skill": "<skill name>",
      "category": "<one of the 8 categories above>",
      "requirement_type": "<Mandatory | Preferred | Optional>",
      "status": "<Not demonstrated | Mentioned>",
      "priority": "<High | Medium | Low>",
      "resume_evidence": "<quote/reference from resume or 'No supporting evidence found in resume'>",
      "job_requirement": "<specific requirement from job description>",
      "recommendation": "<concise, actionable advice on how candidate can address this gap>"
    }}
  ],
  "suggestions": [
    "<specific, actionable resume edit suggestion 1>",
    "<specific, actionable resume edit suggestion 2>",
    "<specific, actionable resume edit suggestion 3>"
  ],
  "experience_match": "<1-2 sentence evaluation of experience depth vs job requirement>",
  "education_match": "<1-2 sentence evaluation of degrees/certifications vs job requirement>",
  "overall_summary": "<2-3 sentence executive assessment of overall candidate fit and primary areas of improvement>"
}}

CRITICAL RULES:
1. Return pure JSON without markdown code fences or commentary.
2. In "matched_skills", include ONLY skills that are explicitly demonstrated or mentioned in the resume text.
3. Avoid duplicate skills across both lists.
4. Suggestions must provide 3 to 6 practical edits for the resume.

JOB DESCRIPTION:
{job_description}

RESUME:
{resume_text}
"""


def _get_openai_client(custom_client: Optional[Any] = None) -> openai.OpenAI:
    """Return an OpenAI-compatible Groq client or raise APIConfigurationError."""
    if custom_client is not None:
        return custom_client

    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not api_key or api_key == "your_groq_api_key_here":
        raise APIConfigurationError(
            "Groq API key is missing or unconfigured. Please set GROQ_API_KEY in your .env file."
        )

    base_url = get_groq_base_url()
    return openai.OpenAI(api_key=api_key, base_url=base_url)


def _skill_in_resume(skill: str, resume_text: str) -> bool:
    """Check if a skill appears in the resume text (case-insensitive word boundary match)."""
    if not skill or not resume_text:
        return False
    pattern = r"(?i)\b" + re.escape(skill.strip()) + r"\b"
    return bool(re.search(pattern, resume_text))


def _normalize_category(category_raw: str, req_type: str) -> str:
    """Normalize category to one of the standard categories."""
    clean_cat = str(category_raw or "").strip()
    for valid in VALID_CATEGORIES:
        if valid.lower() == clean_cat.lower():
            return valid

    # Common mapping heuristics
    lower = clean_cat.lower()
    if "program" in lower or "language" in lower:
        return "Programming Languages"
    if "framework" in lower or "library" in lower:
        return "Frameworks and Libraries"
    if "tool" in lower or "technology" in lower or "cloud" in lower:
        return "Tools and Technologies"
    if "soft" in lower or "communication" in lower or "leadership" in lower:
        return "Soft Skills"
    if "cert" in lower:
        return "Certifications"
    if "domain" in lower or "industry" in lower:
        return "Domain Knowledge"
    if req_type == "Mandatory":
        return "Mandatory Technical Skills"
    return "Technical Skill"


def _normalize_priority(priority_raw: str, req_type: str, status: str) -> str:
    """Assign or validate priority based on requirement type and verification status."""
    clean_priority = str(priority_raw or "").strip().capitalize()
    if clean_priority in VALID_PRIORITIES:
        return clean_priority

    # Rule-based priority assignment
    if req_type == "Mandatory":
        return "High" if status == "Not demonstrated" else "Medium"
    if req_type == "Preferred":
        return "Medium"
    return "Low"


def validate_and_clean_analysis(raw_data: Dict[str, Any], resume_text: str) -> Dict[str, Any]:
    """Validate and sanitize the raw AI response.

    Rules enforced:
    - match_score converted to int and clamped between 0 and 100.
    - job_title stripped and capped at 120 chars.
    - matched_skills filtered: must physically appear in resume text (anti-hallucination).
    - missing_skills normalized into structured objects with priority, category, and evidence.
    - duplicate skills removed.
    - suggestions cleaned and stripped (capped to 6 items, max 300 chars each).
    - experience_match, education_match, overall_summary populated with clean text.
    """
    if not isinstance(raw_data, dict):
        raise ModelResponseError("Model response is not a valid JSON dictionary.")

    # 1. Validate & clamp match_score
    raw_score = raw_data.get("match_score", 0)
    try:
        score_val = int(round(float(raw_score)))
    except (ValueError, TypeError):
        score_val = 0
    clamped_score = max(0, min(100, score_val))

    # 2. Validate job_title
    raw_title = str(raw_data.get("job_title", "Target Position")).strip()
    job_title = raw_title[:120] if raw_title else "Target Position"

    # 3. Clean and filter matched_skills (anti-hallucination check)
    raw_matched = raw_data.get("matched_skills", [])
    if not isinstance(raw_matched, list):
        raw_matched = []

    matched_skills = []
    seen_matched = set()
    for item in raw_matched:
        if not item:
            continue
        skill_name = item.get("skill", "") if isinstance(item, dict) else str(item)
        cleaned = str(skill_name).strip()[:80]
        cleaned_lower = cleaned.lower()
        if cleaned and cleaned_lower not in seen_matched:
            # Rule: Keep a matched skill only if it appears in the resume text
            if _skill_in_resume(cleaned, resume_text):
                matched_skills.append(cleaned)
                seen_matched.add(cleaned_lower)

    # 4. Clean and structure missing_skills
    raw_missing = raw_data.get("missing_skills", [])
    if not isinstance(raw_missing, list):
        raw_missing = []

    missing_skills: List[Dict[str, str]] = []
    seen_missing = set()

    for item in raw_missing:
        if not item:
            continue

        # Handle backward-compatibility where item might be a plain string
        if isinstance(item, str):
            skill_name = item.strip()[:80]
            if not skill_name:
                continue
            cat = "Technical Skill"
            req_type = "Mandatory"
            status = "Mentioned" if _skill_in_resume(skill_name, resume_text) else "Not demonstrated"
            priority = _normalize_priority("", req_type, status)
            resume_ev = "Mentioned in resume without supporting context" if status == "Mentioned" else "No supporting evidence found in resume"
            job_req = f"Required experience in {skill_name}"
            rec = f"Highlight practical projects or experience with {skill_name}."
        elif isinstance(item, dict):
            skill_name = str(item.get("skill", "")).strip()[:80]
            if not skill_name:
                continue

            req_raw = str(item.get("requirement_type", "Mandatory")).strip().capitalize()
            req_type = req_raw if req_raw in VALID_REQUIREMENT_TYPES else "Mandatory"

            cat_raw = str(item.get("category", "")).strip()
            cat = _normalize_category(cat_raw, req_type)

            status_raw = str(item.get("status", "")).strip()
            # Verify if skill is in resume text
            is_present = _skill_in_resume(skill_name, resume_text)
            if status_raw.lower() in ("mentioned", "partially demonstrated"):
                status = "Mentioned" if is_present else "Not demonstrated"
            elif status_raw.lower() in ("not demonstrated", "missing"):
                status = "Not demonstrated"
            else:
                status = "Mentioned" if is_present else "Not demonstrated"

            priority = _normalize_priority(item.get("priority", ""), req_type, status)

            resume_ev = str(item.get("resume_evidence", "")).strip()[:300]
            if not resume_ev:
                resume_ev = "Mentioned in resume without supporting evidence" if status == "Mentioned" else "No supporting evidence found in resume"

            job_req = str(item.get("job_requirement", "")).strip()[:300]
            if not job_req:
                job_req = f"Job requires demonstrated proficiency in {skill_name}"

            rec = str(item.get("recommendation", "")).strip()[:300]
            if not rec:
                rec = f"Build or highlight practical experience demonstrating {skill_name}."
        else:
            continue

        cleaned_lower = skill_name.lower()
        # Avoid duplicate skills in missing_skills and don't re-add fully matched skills
        if cleaned_lower not in seen_missing and cleaned_lower not in seen_matched:
            seen_missing.add(cleaned_lower)
            missing_skills.append({
                "skill": skill_name,
                "category": cat,
                "requirement_type": req_type,
                "status": status,
                "priority": priority,
                "resume_evidence": resume_ev,
                "job_requirement": job_req,
                "recommendation": rec,
            })

    # 5. Clean suggestions (ensure 3-6 items, max 300 chars each)
    raw_suggestions = raw_data.get("suggestions", [])
    if not isinstance(raw_suggestions, list):
        raw_suggestions = []

    suggestions = []
    for s in raw_suggestions:
        if not s:
            continue
        cleaned_s = str(s).strip()[:300]
        if cleaned_s:
            suggestions.append(cleaned_s)

    # Fallback suggestions if fewer than 3
    default_fallbacks = [
        "Highlight practical experience and key projects aligning with the target role.",
        "Quantify key achievements with measurable metrics (e.g., percentages, scale, speed).",
        "Tailor your professional summary section to incorporate key keywords from the job posting.",
    ]
    if len(suggestions) < 3 and missing_skills:
        high_pri = [m["skill"] for m in missing_skills if m["priority"] == "High"]
        target_skill = high_pri[0] if high_pri else missing_skills[0]["skill"]
        suggestions.append(f"Consider highlighting demonstrable projects or experience with {target_skill}.")

    for fallback in default_fallbacks:
        if len(suggestions) >= 3:
            break
        if fallback not in suggestions:
            suggestions.append(fallback)

    # 6. Structured Assessment Summaries
    experience_match = str(raw_data.get("experience_match", "")).strip()[:400]
    if not experience_match:
        experience_match = "Experience aligns with core requirements; verify specific domain depth and team scope."

    education_match = str(raw_data.get("education_match", "")).strip()[:400]
    if not education_match:
        education_match = "Education and qualifications meet baseline role prerequisites."

    overall_summary = str(raw_data.get("overall_summary", "")).strip()[:600]
    if not overall_summary:
        overall_summary = (
            f"Candidate displays a {clamped_score}% match for the {job_title} role with strong foundational competencies. "
            f"Addressing top priority missing skills will strengthen qualification."
        )

    return {
        "match_score": clamped_score,
        "job_title": job_title,
        "matched_skills": matched_skills,
        "missing_skills": missing_skills,
        "suggestions": suggestions[:6],
        "experience_match": experience_match,
        "education_match": education_match,
        "overall_summary": overall_summary,
    }


def analyze_resume(
    resume_text: str,
    job_description: str,
    client: Optional[Any] = None,
    max_retries: int = 1,
) -> Dict[str, Any]:
    """Analyze a candidate's resume against a job description with deep skill gap evaluation.

    Args:
        resume_text: Cleaned text extracted from candidate's PDF.
        job_description: Target job description text.
        client: Optional OpenAI client instance (useful for testing/dependency injection).
        max_retries: Number of retries on malformed JSON or parsing errors (default: 1).

    Returns:
        dict containing:
            - match_score: int (0-100)
            - job_title: str
            - matched_skills: list[str]
            - missing_skills: list[dict] with skill, category, requirement_type, status, priority,
                              resume_evidence, job_requirement, recommendation
            - suggestions: list[str]
            - experience_match: str
            - education_match: str
            - overall_summary: str

    Raises:
        InvalidJobDescriptionError: If the job description is too short.
        AIAnalysisError: If resume text is empty.
        APIConfigurationError: If the API key is unconfigured.
        ModelResponseError: If the model output cannot be parsed after retry.
    """
    if not job_description or len(job_description.strip()) < MIN_JOB_DESCRIPTION_CHARS:
        raise InvalidJobDescriptionError(
            f"Job description is too short (minimum {MIN_JOB_DESCRIPTION_CHARS} characters required)."
        )

    if not resume_text or len(resume_text.strip()) == 0:
        raise AIAnalysisError("Resume text is empty. Cannot analyze an empty resume.")

    # Truncate inputs to fixed maximum lengths
    truncated_job = job_description.strip()[:MAX_JOB_DESCRIPTION_CHARS]
    truncated_resume = resume_text.strip()[:MAX_RESUME_CHARS]

    # Resolve model name and temperature from centralized Groq config
    model_name = get_model_name()
    temperature = get_temperature()

    openai_client = _get_openai_client(client)

    prompt = ANALYSIS_PROMPT_TEMPLATE.format(
        job_description=truncated_job,
        resume_text=truncated_resume,
    )

    last_error: Optional[Exception] = None

    for attempt in range(max_retries + 1):
        try:
            response = openai_client.chat.completions.create(
                model=model_name,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                temperature=temperature,
            )

            raw_content = response.choices[0].message.content
            if not raw_content:
                raise ModelResponseError("Model returned an empty completion.")

            parsed_data = json.loads(raw_content)
            validated_result = validate_and_clean_analysis(parsed_data, truncated_resume)
            return validated_result

        except (json.JSONDecodeError, KeyError, ModelResponseError) as err:
            last_error = err
            logger.warning("AI response parsing failed on attempt %d: %s. Retrying...", attempt + 1, str(err))
            if attempt == max_retries:
                raise ModelResponseError(f"Failed to obtain valid analysis from AI model after retry: {str(err)}")
        except openai.AuthenticationError as err:
            raise APIConfigurationError("Groq authentication failed. Please verify your GROQ_API_KEY.") from err
        except openai.RateLimitError as err:
            raise AIAnalysisError("Groq rate limit exceeded. Please try again shortly.") from err
        except openai.APIConnectionError as err:
            raise AIAnalysisError("Failed to connect to Groq service. Please check your network connection.") from err
        except Exception as err:
            raise AIAnalysisError(f"Unexpected error during AI analysis: {type(err).__name__}") from err

    raise ModelResponseError(f"AI analysis failed: {str(last_error)}")


if __name__ == "__main__":
    import sys
    # Add project root to sys.path if run directly as a script
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from utils.pdf_extractor import extract_text

    if len(sys.argv) < 3:
        print("Usage: python utils/ai_analyzer.py <path_to_resume_pdf> <job_description>")
        sys.exit(1)

    pdf_file = sys.argv[1]
    job_desc = sys.argv[2]

    try:
        resume_content = extract_text(pdf_file)
        print("Analyzing resume against job description...")
        analysis = analyze_resume(resume_content, job_desc)
        print("\n" + "=" * 70)
        print("AI RESUME MATCH & SKILL GAP ANALYSIS")
        print("=" * 70)
        print(f"Target Role:       {analysis['job_title']}")
        print(f"Match Score:       {analysis['match_score']}%")
        print(f"Experience Match:  {analysis['experience_match']}")
        print(f"Education Match:   {analysis['education_match']}")
        print(f"Overall Summary:   {analysis['overall_summary']}")
        print("=" * 70)
        print(f"Matched Skills ({len(analysis['matched_skills'])}):")
        print("  " + ", ".join(analysis["matched_skills"]) if analysis["matched_skills"] else "  None")
        print("-" * 70)
        print(f"Missing Skills & Priority Gaps ({len(analysis['missing_skills'])}):")
        for idx, gap in enumerate(analysis["missing_skills"], 1):
            print(f"  [{gap['priority']} PRIORITY] {gap['skill']} ({gap['category']})")
            print(f"    - Type:           {gap['requirement_type']}")
            print(f"    - Status:         {gap['status']}")
            print(f"    - Evidence:       {gap['resume_evidence']}")
            print(f"    - Job Demand:     {gap['job_requirement']}")
            print(f"    - Recommendation: {gap['recommendation']}")
        print("=" * 70)
        print("Actionable Suggestions:")
        for idx, item in enumerate(analysis["suggestions"], 1):
            print(f"  {idx}. {item}")
        print("=" * 70)
    except Exception as exc:
        print(f"Analysis failed: {exc}")
        sys.exit(1)
