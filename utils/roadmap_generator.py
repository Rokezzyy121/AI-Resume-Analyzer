"""AI Skill Gap Reduction & Improvement Roadmap Module.

Generates personalized, priority-based learning roadmaps for missing skills,
tracks learning progress through verifiable milestones, and compares updated
resumes against original job descriptions to evaluate skill gap reduction.
"""

import copy
from functools import lru_cache
import json
import logging
import os
import sys
from typing import Any, Dict, List, Optional, Set

from dotenv import load_dotenv

if __package__ is None or __package__ == "":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from utils.ai_analyzer import (
        _get_openai_client,
        analyze_resume,
        get_model_name,
        get_temperature,
    )
else:
    from .ai_analyzer import (
        _get_openai_client,
        analyze_resume,
        get_model_name,
        get_temperature,
    )

load_dotenv()
logger = logging.getLogger(__name__)

# Valid progress stages
PROGRESS_NOT_STARTED = "Not Started"
PROGRESS_LEARNING = "Learning"
PROGRESS_PRACTICING = "Practicing"
PROGRESS_PROJECT_COMPLETED = "Project Completed"
PROGRESS_VERIFIED = "Verified"

VALID_PROGRESS_STATUSES = (
    PROGRESS_NOT_STARTED,
    PROGRESS_LEARNING,
    PROGRESS_PRACTICING,
    PROGRESS_PROJECT_COMPLETED,
    PROGRESS_VERIFIED,
)

# Relative path to externalized curated skill resources knowledge base
CURATED_RESOURCES_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data",
    "curated_skill_resources.json",
)


def _is_valid_curated_entry(entry: Any) -> bool:
    """Validate that a single curated skill resource entry matches expected schema."""
    if not isinstance(entry, dict):
        return False

    topics = entry.get("topics")
    if not isinstance(topics, list) or not topics or not all(isinstance(t, str) and t.strip() for t in topics):
        return False

    resources = entry.get("resources")
    if not isinstance(resources, list) or not resources:
        return False
    for res in resources:
        if not isinstance(res, dict):
            return False
        if not all(isinstance(res.get(k), str) and res.get(k).strip() for k in ("name", "type", "url")):
            return False
        if not isinstance(res.get("is_free"), bool):
            return False

    project = entry.get("project")
    if not isinstance(project, dict):
        return False
    if not all(isinstance(project.get(k), str) and project.get(k).strip() for k in ("title", "description", "deliverable")):
        return False

    if not isinstance(entry.get("duration"), str) or not entry["duration"].strip():
        return False
    if not isinstance(entry.get("resume_guidance"), str) or not entry["resume_guidance"].strip():
        return False

    return True


@lru_cache(maxsize=4)
def _load_curated_skill_resources_cached(resolved_path: str) -> Dict[str, Dict[str, Any]]:
    """Read, parse, validate, and cache curated skill resources from disk."""
    try:
        with open(resolved_path, "r", encoding="utf-8") as fh:
            raw_data = json.load(fh)
    except FileNotFoundError:
        logger.warning(
            "Curated skill resources file not found at %s; using generic fallback templates.",
            resolved_path,
        )
        return {}
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        logger.warning(
            "Failed to load curated skill resources from %s (%s); using generic fallback templates.",
            resolved_path,
            type(exc).__name__,
        )
        return {}

    if not isinstance(raw_data, dict):
        logger.warning(
            "Invalid curated skill resources structure in %s: expected top-level JSON object.",
            resolved_path,
        )
        return {}

    validated: Dict[str, Dict[str, Any]] = {}
    for skill_key, entry in raw_data.items():
        if not isinstance(skill_key, str) or not skill_key.strip() or not _is_valid_curated_entry(entry):
            logger.warning("Skipping invalid curated skill resource entry for key %r.", skill_key)
            continue
        validated[skill_key.strip().lower()] = entry

    return validated


def load_curated_skill_resources(resources_path: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """Return curated skill resources loaded from JSON with caching and safe fallback."""
    target_path = os.path.abspath(resources_path or CURATED_RESOURCES_PATH)
    return copy.deepcopy(_load_curated_skill_resources_cached(target_path))


def clear_curated_resources_cache() -> None:
    """Clear the cached curated skill resources (primarily for testing)."""
    _load_curated_skill_resources_cached.cache_clear()

ROADMAP_PROMPT_TEMPLATE = """You are a senior AI career coach and technical curriculum designer.
A candidate has missing skills required for the job role: "{job_title}".

MISSING SKILL GAPS:
{missing_skills_json}

Create a personalized, practical learning roadmap tailored strictly to these missing skills.
Organize by Priority:
1. HIGH PRIORITY: Mandatory requirements not demonstrated.
2. MEDIUM PRIORITY: Preferred requirements.
3. LOW PRIORITY: Optional skills.

Return a pure JSON object matching this schema:
{{
  "learning_plan": [
    {{
      "skill": "<skill name>",
      "category": "<skill category>",
      "priority": "<High | Medium | Low>",
      "evidence_status": "<Not demonstrated | Mentioned>",
      "learning_objectives": ["<clear objective 1>", "<clear objective 2>"],
      "topics_to_study": ["<topic 1>", "<topic 2>", "<topic 3>"],
      "recommended_resources": [
        {{
          "name": "<Resource Name>",
          "type": "<Documentation | Interactive Platform | Free Course>",
          "url": "<legitimate URL or official domain>",
          "is_free": true
        }}
      ],
      "practical_exercises": ["<exercise 1>", "<exercise 2>"],
      "project_suggestion": {{
        "title": "<practical project title>",
        "description": "<what candidate builds>",
        "deliverable": "<what evidence candidate produces (e.g. GitHub repo, live link)>"
      }},
      "estimated_duration": "<e.g. 1-2 weeks (10-12 hours)>",
      "resume_guidance": "<how to showcase this skill on their resume once completed>",
      "verification_criteria": "<exact criteria required to prove demonstration>"
    }}
  ],
  "weekly_roadmap": [
    {{
      "week": 1,
      "theme": "<Theme for this week>",
      "focus_skills": ["<skill 1>"],
      "priority": "<High | Medium | Low>",
      "milestones": ["<milestone 1>", "<milestone 2>"],
      "deliverable": "<concrete deliverable for the week>"
    }}
  ],
  "total_estimated_weeks": <integer number of weeks>,
  "priority_summary": {{
    "high_priority_count": <int>,
    "medium_priority_count": <int>,
    "low_priority_count": <int>
  }}
}}

CRITICAL INSTRUCTIONS:
1. Provide legitimate, existing URLs (official docs, MDN, Microsoft Learn, freeCodeCamp, etc.). Never invent fake course links.
2. Tailor weekly milestones directly to the candidate's actual missing skills.
3. Return pure JSON without markdown backticks or commentary.
"""


def _generate_fallback_skill_plan(gap: Dict[str, Any]) -> Dict[str, Any]:
    """Generate a realistic, high-quality learning plan for a skill gap using curated patterns."""
    skill = str(gap.get("skill") or gap.get("skill_name") or "").strip() or "Technical Skill"
    skill_lower = skill.lower()
    category = gap.get("category", "Technical Skill")
    priority = gap.get("priority", "Medium")
    status = gap.get("status", "Not demonstrated")

    # Match against curated knowledge base or use standard technical template
    curated = load_curated_skill_resources().get(skill_lower)

    if curated:
        topics = curated["topics"]
        resources = curated["resources"]
        project = curated["project"]
        duration = curated["duration"]
        guidance = curated["resume_guidance"]
    else:
        topics = [
            f"{skill} Architecture & Core Principles",
            f"Best Practices and Design Patterns in {skill}",
            f"Testing, Debugging, and Optimization with {skill}",
            f"Production Integration and Ecosystem Tooling",
        ]
        resources = [
            {
                "name": f"Official {skill} Documentation",
                "type": "Documentation",
                "url": f"https://www.google.com/search?q={skill}+official+documentation",
                "is_free": True,
            },
            {
                "name": "freeCodeCamp Technical Guides",
                "type": "Interactive Guides",
                "url": "https://www.freecodecamp.org/news/",
                "is_free": True,
            },
        ]
        project = {
            "title": f"Real-World {skill} Integration Project",
            "description": f"Design and implement a standalone practical application demonstrating core and advanced features of {skill}.",
            "deliverable": f"Public GitHub repository with comprehensive README, setup instructions, and code implementation.",
        }
        duration = "2 weeks (12-15 hours)"
        guidance = f"Detail specific features built with {skill}, business problems solved, and measurable impact."

    return {
        "skill": skill,
        "category": category,
        "priority": priority,
        "evidence_status": status,
        "learning_objectives": [
            f"Master core workflows and fundamentals of {skill}.",
            f"Apply {skill} to solve realistic business and engineering challenges.",
            f"Produce tangible repository evidence demonstrating professional competency in {skill}.",
        ],
        "topics_to_study": topics,
        "recommended_resources": resources,
        "practical_exercises": [
            f"Complete introductory configuration and setup lab for {skill}.",
            f"Implement an end-to-end practical feature using {skill} with edge-case handling.",
            f"Write unit or integration tests verifying behavior.",
        ],
        "project_suggestion": project,
        "estimated_duration": duration,
        "resume_guidance": guidance,
        "verification_criteria": (
            f"Demonstrated project code in a public Git repository, an updated resume bullet point "
            f"citing {skill} within work or project experience, and quantifiable results."
        ),
    }


def _normalize_llm_roadmap(
    parsed: Dict[str, Any],
    unique_gaps: List[Dict[str, Any]],
    high_count: int,
    med_count: int,
    low_count: int,
) -> Dict[str, Any]:
    """Ensure LLM-generated roadmap dicts always contain template-required fields."""
    gap_lookup = {
        str(g.get("skill") or "").strip().lower(): g
        for g in unique_gaps
        if isinstance(g, dict)
    }

    normalized_plan: List[Dict[str, Any]] = []
    for raw_item in parsed.get("learning_plan", []):
        if not isinstance(raw_item, dict):
            continue
        skill_name = str(raw_item.get("skill") or raw_item.get("skill_name") or "").strip() or "Technical Skill"
        gap_seed = dict(gap_lookup.get(skill_name.lower(), {}))
        gap_seed.setdefault("skill", skill_name)
        if raw_item.get("category"):
            gap_seed["category"] = raw_item["category"]
        if raw_item.get("priority"):
            gap_seed["priority"] = raw_item["priority"]

        defaults = _generate_fallback_skill_plan(gap_seed)
        item = dict(raw_item)
        item["skill"] = skill_name
        item["category"] = str(item.get("category") or defaults["category"]).strip() or defaults["category"]
        item["priority"] = str(item.get("priority") or defaults["priority"]).strip() or defaults["priority"]
        item["evidence_status"] = str(item.get("evidence_status") or defaults["evidence_status"]).strip() or defaults["evidence_status"]
        item["estimated_duration"] = str(item.get("estimated_duration") or defaults["estimated_duration"]).strip() or defaults["estimated_duration"]
        item["resume_guidance"] = str(item.get("resume_guidance") or defaults["resume_guidance"]).strip() or defaults["resume_guidance"]
        item["verification_criteria"] = str(item.get("verification_criteria") or defaults["verification_criteria"]).strip() or defaults["verification_criteria"]

        if not isinstance(item.get("topics_to_study"), list) or not item["topics_to_study"]:
            item["topics_to_study"] = defaults["topics_to_study"]
        if not isinstance(item.get("learning_objectives"), list) or not item["learning_objectives"]:
            item["learning_objectives"] = defaults["learning_objectives"]
        if not isinstance(item.get("practical_exercises"), list) or not item["practical_exercises"]:
            item["practical_exercises"] = defaults["practical_exercises"]

        resources = item.get("recommended_resources")
        if not isinstance(resources, list) or not all(isinstance(r, dict) and r.get("name") and r.get("url") for r in resources):
            item["recommended_resources"] = defaults["recommended_resources"]

        raw_proj = item.get("project_suggestion")
        default_proj = defaults["project_suggestion"]
        if not isinstance(raw_proj, dict):
            item["project_suggestion"] = default_proj
        else:
            item["project_suggestion"] = {
                "title": str(raw_proj.get("title") or default_proj["title"]).strip() or default_proj["title"],
                "description": str(raw_proj.get("description") or default_proj["description"]).strip() or default_proj["description"],
                "deliverable": str(raw_proj.get("deliverable") or default_proj["deliverable"]).strip() or default_proj["deliverable"],
            }

        normalized_plan.append(item)

    if not normalized_plan:
        normalized_plan = [_generate_fallback_skill_plan(g) for g in unique_gaps]

    weekly_roadmap = parsed.get("weekly_roadmap")
    if not isinstance(weekly_roadmap, list) or not weekly_roadmap:
        weekly_roadmap = _build_weekly_schedule(normalized_plan)

    try:
        total_weeks = int(parsed.get("total_estimated_weeks") or len(weekly_roadmap))
    except (TypeError, ValueError):
        total_weeks = len(weekly_roadmap)

    summary = parsed.get("priority_summary")
    if not isinstance(summary, dict):
        summary = {}
    normalized_summary = {
        "high_priority_count": int(summary.get("high_priority_count", high_count)),
        "medium_priority_count": int(summary.get("medium_priority_count", med_count)),
        "low_priority_count": int(summary.get("low_priority_count", low_count)),
    }

    return {
        **parsed,
        "learning_plan": normalized_plan,
        "weekly_roadmap": weekly_roadmap,
        "total_estimated_weeks": total_weeks,
        "priority_summary": normalized_summary,
    }


def _build_weekly_schedule(learning_plan: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Build a structured week-by-week schedule ordered by priority (High -> Medium -> Low)."""
    # Sort: High first, then Medium, then Low
    priority_order = {"High": 0, "Medium": 1, "Low": 2}
    sorted_plan = sorted(learning_plan, key=lambda x: priority_order.get(x.get("priority", "Medium"), 1))

    weekly_roadmap = []
    current_week = 1

    for plan in sorted_plan:
        skill = plan["skill"]
        priority = plan["priority"]
        project = plan.get("project_suggestion", {})

        weekly_roadmap.append({
            "week": current_week,
            "theme": f"Mastery of {skill} ({priority} Priority)",
            "focus_skills": [skill],
            "priority": priority,
            "milestones": [
                f"Study core topics: {', '.join(plan['topics_to_study'][:2])}",
                f"Complete practical exercises for {skill}",
                f"Implement core logic for: {project.get('title', skill + ' Project')}",
            ],
            "deliverable": project.get("deliverable", f"Completed practical project demonstrating {skill}"),
        })
        current_week += 1

    return weekly_roadmap


def generate_learning_roadmap(
    missing_skills: List[Dict[str, Any]],
    job_title: str = "Target Position",
    client: Optional[Any] = None,
) -> Dict[str, Any]:
    """Generate a personalized learning plan and weekly roadmap for missing skills.

    Args:
        missing_skills: List of missing skill dictionaries from analyze_resume.
        job_title: Target job role title.
        client: Optional OpenAI client instance.

    Returns:
        dict containing:
            - job_title: str
            - total_skills_to_learn: int
            - learning_plan: list[dict]
            - weekly_roadmap: list[dict]
            - total_estimated_weeks: int
            - priority_summary: dict
    """
    clean_job_title = str(job_title or "").strip() or "Target Position"

    if not missing_skills:
        return {
            "job_title": clean_job_title,
            "total_skills_to_learn": 0,
            "learning_plan": [],
            "weekly_roadmap": [],
            "total_estimated_weeks": 0,
            "priority_summary": {"high_priority_count": 0, "medium_priority_count": 0, "low_priority_count": 0},
            "message": "Candidate demonstrated all analyzed requirements. No skill gaps identified.",
        }

    # Deduplicate input missing skills (accept both AI 'skill' and DB 'skill_name' keys)
    seen_skills = set()
    unique_gaps = []
    for g in missing_skills:
        if isinstance(g, dict):
            skill_name = str(g.get("skill") or g.get("skill_name") or "").strip()
            normalized_gap = dict(g)
            if skill_name and not normalized_gap.get("skill"):
                normalized_gap["skill"] = skill_name
        else:
            skill_name = str(g).strip()
            normalized_gap = {"skill": skill_name, "priority": "Medium", "category": "Technical Skill"}

        if skill_name and skill_name.lower() not in seen_skills:
            seen_skills.add(skill_name.lower())
            unique_gaps.append(normalized_gap)

    # Sort gaps by priority: High, Medium, Low
    p_map = {"High": 0, "Medium": 1, "Low": 2}
    unique_gaps.sort(key=lambda x: p_map.get(x.get("priority", "Medium"), 1))

    high_count = sum(1 for g in unique_gaps if g.get("priority") == "High")
    med_count = sum(1 for g in unique_gaps if g.get("priority") == "Medium")
    low_count = sum(1 for g in unique_gaps if g.get("priority") == "Low")

    # Try LLM generation if client is available or configured
    llm_success = False
    result_data: Dict[str, Any] = {}

    try:
        openai_client = _get_openai_client(client)
        model_name = get_model_name()
        temperature = get_temperature()

        prompt = ROADMAP_PROMPT_TEMPLATE.format(
            job_title=clean_job_title,
            missing_skills_json=json.dumps(unique_gaps, indent=2),
        )

        response = openai_client.chat.completions.create(
            model=model_name,
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
            temperature=temperature,
        )

        raw_content = response.choices[0].message.content
        if raw_content:
            parsed = json.loads(raw_content)
            if (
                "learning_plan" in parsed
                and isinstance(parsed["learning_plan"], list)
                and len(parsed["learning_plan"]) > 0
            ):
                result_data = _normalize_llm_roadmap(
                    parsed=parsed,
                    unique_gaps=unique_gaps,
                    high_count=high_count,
                    med_count=med_count,
                    low_count=low_count,
                )
                llm_success = True
    except Exception as exc:
        logger.info("Using curated roadmap engine (LLM call skipped or unavailable: %s)", str(exc))

    if not llm_success:
        # Fallback to curated, rule-based roadmap generator
        learning_plan = [_generate_fallback_skill_plan(g) for g in unique_gaps]
        weekly_roadmap = _build_weekly_schedule(learning_plan)
        result_data = {
            "learning_plan": learning_plan,
            "weekly_roadmap": weekly_roadmap,
            "total_estimated_weeks": len(weekly_roadmap),
            "priority_summary": {
                "high_priority_count": high_count,
                "medium_priority_count": med_count,
                "low_priority_count": low_count,
            },
        }

    result_data["job_title"] = clean_job_title
    result_data["total_skills_to_learn"] = len(unique_gaps)
    return result_data


class SkillProgressTracker:
    """Manages learning progress and evidence verification for missing skills."""

    def __init__(self, missing_skills: Optional[List[Dict[str, Any]]] = None):
        """Initialize progress tracker from missing skill objects."""
        self.skills: Dict[str, Dict[str, Any]] = {}
        if missing_skills:
            for item in missing_skills:
                skill_name = str(item.get("skill") or item.get("skill_name") or "").strip()
                if skill_name:
                    self.skills[skill_name.lower()] = {
                        "skill": skill_name,
                        "category": item.get("category", "Technical Skill"),
                        "priority": item.get("priority", "Medium"),
                        "status": PROGRESS_NOT_STARTED,
                        "evidence_type": None,
                        "evidence_detail": None,
                        "verified": False,
                    }

    def update_progress(
        self,
        skill_name: str,
        new_status: str,
        evidence_type: Optional[str] = None,
        evidence_detail: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Update candidate learning progress for a skill.

        Rule: Marking 'Project Completed' updates stage but does NOT mark 'verified=True'
        without confirmed evidence review.
        """
        key = skill_name.strip().lower()
        if key not in self.skills:
            # Add dynamic tracking item
            self.skills[key] = {
                "skill": skill_name.strip(),
                "category": "Technical Skill",
                "priority": "Medium",
                "status": PROGRESS_NOT_STARTED,
                "evidence_type": None,
                "evidence_detail": None,
                "verified": False,
            }

        if new_status not in VALID_PROGRESS_STATUSES:
            raise ValueError(f"Invalid progress status '{new_status}'. Allowed: {VALID_PROGRESS_STATUSES}")

        # Verification requires evidence
        if new_status == PROGRESS_VERIFIED:
            if not evidence_type or not evidence_detail:
                raise ValueError("Verification requires valid evidence (e.g., project URL, GitHub repo, or resume update).")
            self.skills[key]["verified"] = True
        else:
            # Candidate self-marked completion or practice does not grant automatic verification
            self.skills[key]["verified"] = False

        self.skills[key]["status"] = new_status
        if evidence_type:
            self.skills[key]["evidence_type"] = evidence_type
        if evidence_detail:
            self.skills[key]["evidence_detail"] = evidence_detail

        return self.skills[key]

    def verify_with_resume_analysis(self, newly_matched_skills: Set[str]) -> List[str]:
        """Automatically verify skills confirmed by an updated resume analysis."""
        verified_skills = []
        for s in newly_matched_skills:
            key = s.strip().lower()
            if key in self.skills:
                self.skills[key]["status"] = PROGRESS_VERIFIED
                self.skills[key]["verified"] = True
                self.skills[key]["evidence_type"] = "Updated Resume Text"
                self.skills[key]["evidence_detail"] = "Confirmed present and supported in updated resume."
                verified_skills.append(self.skills[key]["skill"])
        return verified_skills

    def get_progress_summary(self) -> Dict[str, Any]:
        """Calculate progress summary metrics."""
        total = len(self.skills)
        if total == 0:
            return {"total_tracked": 0, "completed_count": 0, "verified_count": 0, "completion_percentage": 0.0}

        completed = sum(1 for s in self.skills.values() if s["status"] in (PROGRESS_PROJECT_COMPLETED, PROGRESS_VERIFIED))
        verified = sum(1 for s in self.skills.values() if s["verified"])

        return {
            "total_tracked": total,
            "not_started": sum(1 for s in self.skills.values() if s["status"] == PROGRESS_NOT_STARTED),
            "in_progress": sum(1 for s in self.skills.values() if s["status"] in (PROGRESS_LEARNING, PROGRESS_PRACTICING)),
            "project_completed": sum(1 for s in self.skills.values() if s["status"] == PROGRESS_PROJECT_COMPLETED),
            "completed_count": completed,
            "verified_count": verified,
            "completion_percentage": round((completed / total) * 100, 1),
            "verified_percentage": round((verified / total) * 100, 1),
        }

    def to_dict(self) -> Dict[str, Any]:
        """Serialize tracker state."""
        return {
            "skills": list(self.skills.values()),
            "summary": self.get_progress_summary(),
        }


def compare_resume_analyses(
    original_analysis: Dict[str, Any],
    updated_resume_text: str,
    job_description: str,
    client: Optional[Any] = None,
) -> Dict[str, Any]:
    """Compare an updated resume against original analysis to measure skill gap reduction.

    Args:
        original_analysis: Result dictionary from the first resume analysis.
        updated_resume_text: Extracted text of candidate's revised resume.
        job_description: Target job description.
        client: Optional OpenAI client.

    Returns:
        dict containing:
            - original_match_score: int
            - updated_match_score: int
            - score_improvement: int
            - original_skill_coverage_pct: float
            - updated_skill_coverage_pct: float
            - coverage_improvement_pct: float
            - newly_demonstrated_skills: list[str]
            - remaining_skill_gaps: list[dict]
            - next_recommended_actions: list[str]
            - updated_analysis: dict
    """
    if not original_analysis:
        raise ValueError("Original analysis dictionary is required for comparison.")

    # Run analysis on the updated resume
    updated_analysis = analyze_resume(updated_resume_text, job_description, client=client)

    # Original skills (accept both AI 'skill' and DB 'skill_name' keys)
    orig_matched = set(str(s).lower() for s in original_analysis.get("matched_skills", []))
    orig_missing = {}
    for m in original_analysis.get("missing_skills", []):
        if isinstance(m, dict):
            skill_name = str(m.get("skill") or m.get("skill_name") or "").strip()
            if skill_name:
                orig_missing[skill_name.lower()] = {**m, "skill": skill_name}

    # Updated skills
    upd_matched = set(str(s).lower() for s in updated_analysis.get("matched_skills", []))
    upd_missing = [
        m for m in updated_analysis.get("missing_skills", [])
        if isinstance(m, dict) and str(m.get("skill") or m.get("skill_name") or "").strip()
    ]

    # Calculate newly demonstrated skills: were missing originally, now demonstrated
    newly_demonstrated: List[str] = []
    for skill_lower, gap_obj in orig_missing.items():
        if skill_lower in upd_matched:
            newly_demonstrated.append(gap_obj.get("skill", skill_lower.capitalize()))

    # Calculate coverage metrics
    orig_total = len(orig_matched) + len(orig_missing)
    orig_cov = round((len(orig_matched) / orig_total * 100), 1) if orig_total > 0 else 0.0

    upd_total = len(upd_matched) + len(upd_missing)
    upd_cov = round((len(upd_matched) / upd_total * 100), 1) if upd_total > 0 else 0.0

    orig_score = int(original_analysis.get("match_score", 0))
    upd_score = int(updated_analysis.get("match_score", 0))

    score_diff = upd_score - orig_score
    coverage_diff = round(upd_cov - orig_cov, 1)

    # Next recommended learning actions focusing on remaining gaps
    next_actions = []
    high_pri_remaining = [m["skill"] for m in upd_missing if m.get("priority") == "High"]
    med_pri_remaining = [m["skill"] for m in upd_missing if m.get("priority") == "Medium"]

    if high_pri_remaining:
        next_actions.append(f"Focus next learning sprint on mandatory requirements: {', '.join(high_pri_remaining)}.")
    elif med_pri_remaining:
        next_actions.append(f"Tackle preferred qualifications to increase competitive edge: {', '.join(med_pri_remaining[:2])}.")
    else:
        next_actions.append("All key technical requirements are verified. Focus on portfolio presentation and interview prep.")

    if newly_demonstrated:
        next_actions.insert(0, f"Successfully verified {len(newly_demonstrated)} skill(s): {', '.join(newly_demonstrated)}.")

    return {
        "job_title": updated_analysis.get("job_title", original_analysis.get("job_title", "Target Role")),
        "original_match_score": orig_score,
        "updated_match_score": upd_score,
        "score_improvement": score_diff,
        "original_skill_coverage_pct": orig_cov,
        "updated_skill_coverage_pct": upd_cov,
        "coverage_improvement_pct": coverage_diff,
        "newly_demonstrated_skills": newly_demonstrated,
        "remaining_skill_gaps": upd_missing,
        "next_recommended_actions": next_actions,
        "updated_analysis": updated_analysis,
    }


if __name__ == "__main__":
    import sys
    # Add project root to sys.path if run directly as a script
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from utils.pdf_extractor import extract_text

    if len(sys.argv) < 3:
        print("Usage: python utils/roadmap_generator.py <path_to_resume_pdf> <job_description>")
        sys.exit(1)

    pdf_file = sys.argv[1]
    job_desc = sys.argv[2]

    try:
        resume_content = extract_text(pdf_file)
        print("Analyzing resume for skill gaps...")
        analysis = analyze_resume(resume_content, job_desc)

        print("\nGenerating Personalized Learning Roadmap...")
        roadmap = generate_learning_roadmap(analysis["missing_skills"], job_title=analysis["job_title"])

        print("\n" + "=" * 70)
        print(f"PERSONALIZED LEARNING ROADMAP: {roadmap['job_title']}")
        print(f"Total Skills to Learn: {roadmap['total_skills_to_learn']} | Estimated Duration: {roadmap['total_estimated_weeks']} Week(s)")
        print("=" * 70)

        for plan in roadmap["learning_plan"]:
            print(f"\n>> [{plan['priority'].upper()} PRIORITY] {plan['skill']} ({plan['category']})")
            print(f"   Duration:  {plan['estimated_duration']}")
            print("   Topics to Study:")
            for topic in plan["topics_to_study"][:3]:
                print(f"     - {topic}")
            print(f"   Practical Project: {plan['project_suggestion']['title']}")
            print(f"     * Deliverable:  {plan['project_suggestion']['deliverable']}")
            print(f"   Verification:     {plan['verification_criteria']}")

        print("\n" + "=" * 70)
        print("STRUCTURED WEEKLY ROADMAP")
        print("=" * 70)
        for week in roadmap["weekly_roadmap"]:
            print(f"Week {week['week']}: {week['theme']}")
            print(f"  Focus: {', '.join(week['focus_skills'])}")
            print(f"  Deliverable: {week['deliverable']}\n")

    except Exception as exc:
        print(f"Roadmap generation failed: {exc}")
        sys.exit(1)
