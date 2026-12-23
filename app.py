"""AI Resume Analyzer - Dual Portal Web Application with RBAC Authentication.

Provides two distinct portals:
1. HR Recruitment Portal: ATS screening, candidate comparisons, pipeline tracking, SQL analytics.
2. Candidate Career Portal: ATS match scoring, missing skill analysis, weekly roadmaps, and progress tracking.

Security:
- Role-Based Access Control (RBAC): 'hr' and 'candidate' roles.
- Password hashing with Werkzeug (scrypt / pbkdf2).
- Route authorization on all protected endpoints.
- Candidate record ownership verification.
- Safe session handling with secure cookie configuration.
"""

import atexit
from datetime import timedelta
from functools import wraps
import os
import re
import secrets
from typing import Any, Dict, Mapping, Optional

from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

# Database helpers
from database import (
    DEFAULT_DB_PATH,
    DatabaseConnectionError,
    close_pg_pool,
    create_user,
    delete_analysis,
    get_active_jobs_summary,
    get_all_analyses,
    get_analysis,
    get_analytics_summary,
    get_candidate_analyses,
    get_candidate_latest_analysis,
    get_high_priority_skill_gaps,
    get_latest_analysis,
    get_most_frequently_missing_skills,
    get_pg_pool,
    get_pipeline_summary,
    get_recent_candidate_analyses,
    get_user_by_email,
    init_db,
    mask_database_url,
    save_analysis,
    update_learning_progress,
    verify_analysis_ownership,
)

# Utility modules
from database.db import _should_use_sqlite
from score_config import (
    get_pipeline_threshold_metadata,
    get_score_badge_class,
    get_score_color,
    get_score_pill_class,
)
from utils.ai_analyzer import (
    AIAnalysisError,
    MIN_JOB_DESCRIPTION_CHARS,
    analyze_resume,
    get_model_name,
    get_temperature,
)
from utils.pdf_extractor import extract_text
from utils.roadmap_generator import compare_resume_analyses, generate_learning_roadmap

# Load environment configuration
load_dotenv()

def resolve_frontend_folders(env: Optional[Mapping[str, str]] = None) -> tuple[str, str]:
    """Resolve template and static folders (temporarily wired to frontend2)."""
    source = os.environ if env is None else env
    frontend_dir = str(source.get("FRONTEND_DIR", "frontend2")).strip().lower()
    if frontend_dir == "frontend2":
        return "frontend2/templates", "frontend2/static"
    return "templates", "static"


_template_folder, _static_folder = resolve_frontend_folders()

# Initialize Flask application
app = Flask(__name__, template_folder=_template_folder, static_folder=_static_folder)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5000
DEFAULT_MAX_UPLOAD_MB = 16
BYTES_PER_MB = 1024 * 1024
DEFAULT_SESSION_LIFETIME_HOURS = 24
MAX_EMAIL_LENGTH = 120
MIN_PASSWORD_LENGTH = 8

# Query & Pagination Limits (preserving existing per-view defaults)
HR_DASHBOARD_RECENT_LIMIT = 6
HR_DASHBOARD_GAP_LIMIT = 5
HR_CANDIDATES_PAGE_LIMIT = 100
HR_COMPARE_CANDIDATES_LIMIT = 100
HR_SKILL_GAPS_HIGH_LIMIT = 15
HR_SKILL_GAPS_TOTAL_LIMIT = 30
HR_ANALYTICS_TOP_GAPS_LIMIT = 10
HR_REPORTS_LIMIT = 50
CANDIDATE_DASHBOARD_HISTORY_LIMIT = 20
CANDIDATE_WORKSPACE_ANALYSES_LIMIT = 25
CANDIDATE_FULL_HISTORY_LIMIT = 50

_PLACEHOLDER_SECRETS = {
    "",
    "your_secret_key_here",
    "dev-secret-key-change-in-prod",
}


def is_production_env(env: Optional[Mapping[str, str]] = None) -> bool:
    """Return True when FLASK_ENV is explicitly set to production."""
    source = os.environ if env is None else env
    return str(source.get("FLASK_ENV", "")).strip().lower() == "production"


def resolve_secret_key(env: Optional[Mapping[str, str]] = None) -> str:
    """Resolve Flask SECRET_KEY without exposing a predictable production secret.

    - Production (FLASK_ENV=production): requires a non-placeholder SECRET_KEY.
    - Local development/testing: uses SECRET_KEY if set, otherwise generates an
      ephemeral per-process random token (never printed or logged).
    """
    source = os.environ if env is None else env
    configured = str(source.get("SECRET_KEY", "")).strip()

    if is_production_env(source):
        if configured in _PLACEHOLDER_SECRETS:
            raise RuntimeError(
                "SECRET_KEY environment variable must be configured with a strong value in production."
            )
        return configured

    if configured and configured not in _PLACEHOLDER_SECRETS:
        return configured

    return secrets.token_hex(32)


def resolve_public_demo_mode(env: Optional[Mapping[str, str]] = None) -> bool:
    """Resolve explicit PUBLIC_DEMO_MODE configuration.

    SECURITY NOTICE:
    When PUBLIC_DEMO_MODE is enabled, login and RBAC checks are bypassed so visitors
    can enter both HR and Candidate portals directly. Public demo mode MUST ONLY
    be used with synthetic/demo data because portal data may be accessible to all users.

    - Production (FLASK_ENV=production): defaults to False (authentication enforced)
      unless PUBLIC_DEMO_MODE is explicitly enabled.
    - Local development: defaults to True unless PUBLIC_DEMO_MODE is set to false.
    """
    source = os.environ if env is None else env
    raw_demo = source.get("PUBLIC_DEMO_MODE")

    if is_production_env(source):
        if raw_demo is None:
            return False
        return str(raw_demo).strip().lower() in ("1", "true", "yes")

    if raw_demo is None:
        return True
    return str(raw_demo).strip().lower() in ("1", "true", "yes")


def is_public_demo_active() -> bool:
    """Return whether public demo mode (no-login direct portal access) is active.

    Keeps PUBLIC_DEMO_MODE and LOGIN_DISABLED synchronized regardless of which
    config key a caller or test fixture updates.
    """
    synced = app.config.get("_SYNCED_DEMO_MODE")
    demo_cfg = app.config.get("PUBLIC_DEMO_MODE")
    login_cfg = app.config.get("LOGIN_DISABLED")

    if demo_cfg != synced:
        active = bool(demo_cfg)
        app.config["LOGIN_DISABLED"] = active
        app.config["_SYNCED_DEMO_MODE"] = active
        return active

    if login_cfg != synced:
        active = bool(login_cfg)
        app.config["PUBLIC_DEMO_MODE"] = active
        app.config["_SYNCED_DEMO_MODE"] = active
        return active

    return bool(synced)


def resolve_max_upload_mb(env: Optional[Mapping[str, str]] = None) -> int:
    """Resolve positive maximum PDF upload size in MB from MAX_UPLOAD_MB."""
    source = os.environ if env is None else env
    raw = source.get("MAX_UPLOAD_MB")
    if raw is None or not str(raw).strip():
        return DEFAULT_MAX_UPLOAD_MB
    try:
        val = int(str(raw).strip())
        if val >= 1:
            return val
        app.logger.warning("MAX_UPLOAD_MB must be >= 1; using default %d MB.", DEFAULT_MAX_UPLOAD_MB)
        return DEFAULT_MAX_UPLOAD_MB
    except (ValueError, TypeError):
        app.logger.warning("Invalid MAX_UPLOAD_MB value; using default %d MB.", DEFAULT_MAX_UPLOAD_MB)
        return DEFAULT_MAX_UPLOAD_MB


def resolve_session_lifetime_hours(env: Optional[Mapping[str, str]] = None) -> int:
    """Resolve Flask permanent session lifetime in hours from SESSION_LIFETIME_HOURS."""
    source = os.environ if env is None else env
    raw = source.get("SESSION_LIFETIME_HOURS")
    if raw is None or not str(raw).strip():
        return DEFAULT_SESSION_LIFETIME_HOURS
    try:
        val = int(str(raw).strip())
        if val >= 1:
            return val
        app.logger.warning(
            "SESSION_LIFETIME_HOURS must be >= 1; using default %d hours.",
            DEFAULT_SESSION_LIFETIME_HOURS,
        )
        return DEFAULT_SESSION_LIFETIME_HOURS
    except (ValueError, TypeError):
        app.logger.warning(
            "Invalid SESSION_LIFETIME_HOURS value; using default %d hours.",
            DEFAULT_SESSION_LIFETIME_HOURS,
        )
        return DEFAULT_SESSION_LIFETIME_HOURS


def _get_configured_upload_mb() -> int:
    """Compute effective upload limit in MB from Flask MAX_CONTENT_LENGTH."""
    max_bytes = int(app.config.get("MAX_CONTENT_LENGTH") or (DEFAULT_MAX_UPLOAD_MB * BYTES_PER_MB))
    return max(1, max_bytes // BYTES_PER_MB)


def _get_runtime_settings_summary() -> Dict[str, Any]:
    """Build accurate runtime environment and storage metadata (without secrets)."""
    model_name = get_model_name()
    temperature = get_temperature()
    using_sqlite = _should_use_sqlite()
    max_upload_mb = _get_configured_upload_mb()

    if using_sqlite:
        db_backend = "SQLite 3 (Local Fallback / Test Mode)"
        db_location = f"Database file: {os.path.basename(DEFAULT_DB_PATH)}"
        db_short_label = "SQLite Fallback Mode"
    else:
        db_backend = "PostgreSQL (Supabase Managed, SSL Enforced)"
        db_location = "Configured securely via DATABASE_URL environment variable"
        db_short_label = "Supabase PostgreSQL Persistence"

    return {
        "model_name": model_name,
        "temperature": temperature,
        "llm_provider": "Groq (OpenAI-compatible JSON Mode)",
        "db_is_sqlite": using_sqlite,
        "db_backend": db_backend,
        "db_location": db_location,
        "db_short_label": db_short_label,
        "max_upload_mb": max_upload_mb,
        "public_demo_mode": is_public_demo_active(),
    }


@app.context_processor
def inject_shared_config() -> Dict[str, Any]:
    """Expose shared validation, upload, and score threshold config to all templates."""
    return {
        "max_upload_mb": _get_configured_upload_mb(),
        "min_jd_chars": MIN_JOB_DESCRIPTION_CHARS,
        "min_password_length": MIN_PASSWORD_LENGTH,
        "max_email_length": MAX_EMAIL_LENGTH,
        "pipeline_thresholds": get_pipeline_threshold_metadata(),
    }


@app.template_filter("score_pill_class")
def score_pill_class_filter(score: Any) -> str:
    """Return CSS score pill class based on centralized score thresholds."""
    return get_score_pill_class(score)


@app.template_filter("score_badge_class")
def score_badge_class_filter(score: Any) -> str:
    """Return CSS score badge class based on centralized score thresholds."""
    return get_score_badge_class(score)


@app.template_filter("score_color")
def score_color_filter(score: Any) -> str:
    """Return hex readout color based on centralized score thresholds."""
    return get_score_color(score)


# Security & Application Settings
app.secret_key = resolve_secret_key()
_configured_upload_mb = resolve_max_upload_mb()
app.config["MAX_UPLOAD_MB"] = _configured_upload_mb
app.config["MAX_CONTENT_LENGTH"] = _configured_upload_mb * BYTES_PER_MB
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=resolve_session_lifetime_hours())

# Production cookie security
if is_production_env():
    app.config["SESSION_COOKIE_SECURE"] = True

# Explicit public demo mode (defaults to False in production)
_initial_demo_mode = resolve_public_demo_mode()
app.config["PUBLIC_DEMO_MODE"] = _initial_demo_mode
app.config["LOGIN_DISABLED"] = _initial_demo_mode
app.config["_SYNCED_DEMO_MODE"] = _initial_demo_mode

# Register pool shutdown cleanup on application exit
atexit.register(close_pg_pool)

# Initialize and verify database connectivity on startup
with app.app_context():
    # In testing mode with isolated test databases (e.g. SQLite test fixtures)
    if app.config.get("TESTING") and os.environ.get("FORCE_SQLITE") == "1":
        if not os.path.exists(DEFAULT_DB_PATH):
            try:
                init_db()
            except Exception as exc:
                app.logger.warning("Could not auto-initialize SQLite test DB: %s", type(exc).__name__)
    else:
        # Standard application mode: verify Supabase PostgreSQL connection pool
        try:
            pool = get_pg_pool()
            conn = pool.getconn()
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1;")
            finally:
                pool.putconn(conn)
            app.logger.info("Supabase PostgreSQL connection verified on startup.")
        except DatabaseConnectionError as dce:
            app.logger.error("PostgreSQL connection error on startup: %s", str(dce))
            if os.environ.get("FLASK_ENV") == "production":
                raise
        except Exception as exc:
            clean_err = mask_database_url(str(exc))
            app.logger.warning("Could not initialize PostgreSQL on startup: %s", clean_err)


# -----------------------------------------------------------------------------
# Input Validation & Helper Functions
# -----------------------------------------------------------------------------

EMAIL_REGEX = re.compile(r"^[\w\.-]+@[\w\.-]+\.\w+$")


def is_valid_email(email: str) -> bool:
    """Validate email format and length against MAX_EMAIL_LENGTH."""
    if not email or len(email.strip()) > MAX_EMAIL_LENGTH:
        return False
    return bool(EMAIL_REGEX.match(email.strip()))


def is_valid_password(password: str) -> bool:
    """Enforce password requirements: MIN_PASSWORD_LENGTH chars, letter + digit."""
    if not password or len(password) < MIN_PASSWORD_LENGTH:
        return False
    has_letter = any(c.isalpha() for c in password)
    has_digit = any(c.isdigit() for c in password)
    return has_letter and has_digit


# -----------------------------------------------------------------------------
# Role-Based Access Control (RBAC) Decorators
# -----------------------------------------------------------------------------

def _get_active_user_id() -> Optional[int]:
    """Return authenticated user_id only when login enforcement is enabled."""
    if is_public_demo_active():
        return None
    return session.get("user_id")


def login_required(role: Optional[str] = None):
    """Decorator to enforce authentication and optional role-based authorization.

    Bypassed only when PUBLIC_DEMO_MODE / LOGIN_DISABLED is active.
    """
    def decorator(fn):
        @wraps(fn)
        def decorated_view(*args, **kwargs):
            if is_public_demo_active():
                return fn(*args, **kwargs)

            user_id = session.get("user_id")
            if not user_id:
                flash("Please sign in to access this page.", "warning")
                return redirect(url_for("auth_login", next=request.path))

            user_role = session.get("user_role")
            if role and user_role != role:
                return render_template("403.html"), 403

            return fn(*args, **kwargs)
        return decorated_view
    return decorator


def hr_required(fn):
    """Decorator ensuring the authenticated user has the 'hr' role."""
    return login_required(role="hr")(fn)


def candidate_required(fn):
    """Decorator ensuring the authenticated user has the 'candidate' role."""
    return login_required(role="candidate")(fn)


# -----------------------------------------------------------------------------
# Global Error Handlers
# -----------------------------------------------------------------------------

@app.errorhandler(403)
def handle_403(error):
    """Render friendly 403 Access Denied page."""
    return render_template("403.html"), 403


@app.errorhandler(404)
def handle_404(error):
    """Render friendly 404 page without technical tracebacks."""
    return render_template("404.html"), 404


@app.errorhandler(413)
def handle_413(error):
    """Handle uploads exceeding MAX_CONTENT_LENGTH with a friendly response."""
    return render_template("413.html"), 413


@app.errorhandler(500)
def handle_500(error):
    """Log unexpected errors without exposing stack trace or resume data."""
    app.logger.exception("Internal server error: %s", type(error).__name__)
    return render_template("500.html"), 500


# -----------------------------------------------------------------------------
# Authentication Routes (Login, Registration, Logout)
# -----------------------------------------------------------------------------

@app.route("/login", methods=["GET", "POST"])
def auth_login():
    """Unified user authentication for HR and Candidate portals."""
    if is_public_demo_active():
        return redirect(url_for("home"))

    next_url = request.args.get("next") or request.form.get("next")

    if request.method == "GET":
        # If user is already authenticated, redirect to their role dashboard
        if session.get("user_id"):
            if session.get("user_role") == "hr":
                return redirect(url_for("hr_dashboard"))
            return redirect(url_for("candidate_dashboard"))
        return render_template("auth/login.html", next_url=next_url)

    # POST authentication
    email = request.form.get("email", "").strip()
    password = request.form.get("password", "")

    if not email or not password:
        flash("Please enter both your email address and password.", "danger")
        return render_template("auth/login.html", email=email, next_url=next_url)

    user = get_user_by_email(email)
    if not user or not check_password_hash(user["password_hash"], password):
        # Prevent user enumeration: generic error message
        flash("Invalid email or password. Please try again.", "danger")
        return render_template("auth/login.html", email=email, next_url=next_url)

    if not user.get("is_active", 1):
        flash("Your account is currently inactive. Please contact your administrator.", "warning")
        return render_template("auth/login.html", email=email, next_url=next_url)

    # Regenerate session state
    session.clear()
    session["user_id"] = user["id"]
    session["user_name"] = user["full_name"]
    session["user_email"] = user["email"]
    session["user_role"] = user["role"]
    session["organization_name"] = user.get("organization_name")
    session.permanent = True

    flash(f"Welcome back, {user['full_name']}!", "success")

    # Safe redirect check
    if next_url and next_url.startswith("/") and not next_url.startswith("//"):
        if next_url.startswith("/hr") and user["role"] == "hr":
            return redirect(next_url)
        if next_url.startswith("/candidate") and user["role"] == "candidate":
            return redirect(next_url)

    # Default role redirection
    if user["role"] == "hr":
        return redirect(url_for("hr_dashboard"))
    return redirect(url_for("candidate_dashboard"))


@app.route("/logout", methods=["GET", "POST"])
def auth_logout():
    """Secure logout: invalidates session and clears credentials."""
    session.clear()
    if is_public_demo_active():
        return redirect(url_for("home"))
    flash("You have been signed out successfully.", "info")
    return redirect(url_for("auth_login"))


@app.route("/register/hr", methods=["GET", "POST"])
@app.route("/hr/register", methods=["GET", "POST"])
def auth_register_hr():
    """Recruiter account registration workflow."""
    if is_public_demo_active():
        return redirect(url_for("home"))

    if request.method == "GET":
        if session.get("user_id") and session.get("user_role") == "hr":
            return redirect(url_for("hr_dashboard"))
        return render_template("auth/register_hr.html")

    # Form inputs
    full_name = request.form.get("full_name", "").strip()
    organization_name = request.form.get("organization_name", "").strip()
    email = request.form.get("email", "").strip()
    password = request.form.get("password", "")
    confirm_password = request.form.get("confirm_password", "")

    # Validation
    if not full_name:
        flash("Please provide your full name.", "danger")
        return render_template("auth/register_hr.html", full_name=full_name, organization_name=organization_name, email=email)

    if not organization_name:
        flash("Please provide your organization or company name.", "danger")
        return render_template("auth/register_hr.html", full_name=full_name, organization_name=organization_name, email=email)

    if not is_valid_email(email):
        flash("Please enter a valid work email address.", "danger")
        return render_template("auth/register_hr.html", full_name=full_name, organization_name=organization_name, email=email)

    if not is_valid_password(password):
        flash(
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters long and contain both letters and numbers.",
            "danger",
        )
        return render_template("auth/register_hr.html", full_name=full_name, organization_name=organization_name, email=email)

    if password != confirm_password:
        flash("Passwords do not match. Please re-enter your confirmation password.", "danger")
        return render_template("auth/register_hr.html", full_name=full_name, organization_name=organization_name, email=email)

    # Check for duplicate email
    if get_user_by_email(email):
        flash("An account with this email address already exists. Please sign in or use another email.", "warning")
        return render_template("auth/register_hr.html", full_name=full_name, organization_name=organization_name, email=email)

    # Secure password hash and user creation
    pwhash = generate_password_hash(password)
    try:
        # Server enforces role='hr' regardless of any client-side inputs
        create_user(
            full_name=full_name,
            email=email,
            password_hash=pwhash,
            role="hr",
            organization_name=organization_name,
            is_active=1,
        )
    except Exception as exc:
        app.logger.exception("HR user registration error: %s", type(exc).__name__)
        flash("Unable to create account at this time. Please try again.", "danger")
        return render_template("auth/register_hr.html", full_name=full_name, organization_name=organization_name, email=email)

    flash("Recruiter account registered successfully! Please sign in with your credentials.", "success")
    return redirect(url_for("auth_login"))


@app.route("/register/candidate", methods=["GET", "POST"])
@app.route("/candidate/register", methods=["GET", "POST"])
def auth_register_candidate():
    """Candidate account registration workflow."""
    if is_public_demo_active():
        return redirect(url_for("home"))

    if request.method == "GET":
        if session.get("user_id") and session.get("user_role") == "candidate":
            return redirect(url_for("candidate_dashboard"))
        return render_template("auth/register_candidate.html")

    # Form inputs
    full_name = request.form.get("full_name", "").strip()
    email = request.form.get("email", "").strip()
    password = request.form.get("password", "")
    confirm_password = request.form.get("confirm_password", "")

    # Validation
    if not full_name:
        flash("Please provide your full name.", "danger")
        return render_template("auth/register_candidate.html", full_name=full_name, email=email)

    if not is_valid_email(email):
        flash("Please enter a valid email address.", "danger")
        return render_template("auth/register_candidate.html", full_name=full_name, email=email)

    if not is_valid_password(password):
        flash(
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters long and contain both letters and numbers.",
            "danger",
        )
        return render_template("auth/register_candidate.html", full_name=full_name, email=email)

    if password != confirm_password:
        flash("Passwords do not match. Please re-enter your confirmation password.", "danger")
        return render_template("auth/register_candidate.html", full_name=full_name, email=email)

    # Check for duplicate email
    if get_user_by_email(email):
        flash("An account with this email address already exists. Please sign in or use another email.", "warning")
        return render_template("auth/register_candidate.html", full_name=full_name, email=email)

    # Secure password hash and user creation
    pwhash = generate_password_hash(password)
    try:
        # Server enforces role='candidate'
        create_user(
            full_name=full_name,
            email=email,
            password_hash=pwhash,
            role="candidate",
            organization_name=None,
            is_active=1,
        )
    except Exception as exc:
        app.logger.exception("Candidate user registration error: %s", type(exc).__name__)
        flash("Unable to create account at this time. Please try again.", "danger")
        return render_template("auth/register_candidate.html", full_name=full_name, email=email)

    flash("Candidate account registered successfully! Please sign in with your credentials.", "success")
    return redirect(url_for("auth_login"))


# -----------------------------------------------------------------------------
# Shared Resume Analysis Pipeline Helper (Stage 3.2)
# -----------------------------------------------------------------------------

class ResumeWorkflowError(Exception):
    """Controlled user-facing error raised by the shared resume analysis pipeline."""

    def __init__(self, message: str, category: str = "danger"):
        super().__init__(message)
        self.message = message
        self.category = category


def _process_resume_analysis(
    file: Any,
    job_title: str,
    job_description: str,
    candidate_name: Optional[str] = None,
    user_id: Optional[int] = None,
    include_roadmap: bool = False,
    default_filename: str = "resume.pdf",
    messages: Optional[Dict[str, str]] = None,
    log_prefix: str = "HR",
) -> tuple[int, Dict[str, Any]]:
    """Validate upload/inputs, extract PDF text, run AI evaluation, and persist atomically.

    Keeps validation, in-memory PDF extraction, Groq analysis, database saving,
    and privacy-safe error logging in one shared helper while letting route
    handlers own access control, user context, and HTTP redirects.
    """
    msg = {
        "missing_title": "Please provide a target job title.",
        "missing_file": "Please select a PDF resume file to upload.",
        "invalid_ext": "Unsupported file format. Please upload a .pdf document.",
        "extract_error": "Could not extract text from the PDF. It may be corrupted or password-protected.",
        "ai_error_prefix": "AI Evaluation failed",
        "ai_unexpected": "An unexpected error occurred during AI evaluation. Please verify your API key and try again.",
        "db_error": "Failed to save the candidate screening to the database.",
    }
    if messages:
        msg.update(messages)

    clean_title = (job_title or "").strip()
    clean_jd = (job_description or "").strip()

    if not clean_title:
        raise ResumeWorkflowError(msg["missing_title"], "danger")

    if not clean_jd or len(clean_jd) < MIN_JOB_DESCRIPTION_CHARS:
        raise ResumeWorkflowError(
            f"Job description is too short (minimum {MIN_JOB_DESCRIPTION_CHARS} characters required).",
            "danger",
        )

    if not file or not getattr(file, "filename", ""):
        raise ResumeWorkflowError(msg["missing_file"], "danger")

    if not file.filename.lower().endswith(".pdf"):
        raise ResumeWorkflowError(msg["invalid_ext"], "danger")

    # Extract PDF text from uploaded stream (never saved to disk)
    try:
        resume_text = extract_text(file.stream)
    except ValueError as ve:
        raise ResumeWorkflowError(f"Resume extraction failed: {str(ve)}", "danger") from ve
    except Exception as exc:
        app.logger.exception("%s PDF extraction exception: %s", log_prefix, type(exc).__name__)
        raise ResumeWorkflowError(msg["extract_error"], "danger") from exc

    # Execute AI Analysis
    try:
        analysis_result = analyze_resume(resume_text=resume_text, job_description=clean_jd)
    except AIAnalysisError as aie:
        raise ResumeWorkflowError(f"{msg['ai_error_prefix']}: {str(aie)}", "danger") from aie
    except Exception as exc:
        app.logger.exception("%s AI analysis exception: %s", log_prefix, type(exc).__name__)
        raise ResumeWorkflowError(msg["ai_unexpected"], "danger") from exc

    # Optional Personalized Skill Gap Reduction Roadmap (Candidate flow)
    if include_roadmap:
        try:
            missing_skills = analysis_result.get("missing_skills", [])
            target_job_title = (
                str(analysis_result.get("job_title") or "").strip()
                or clean_title
                or "Target Role"
            )
            roadmap = generate_learning_roadmap(
                missing_skills=missing_skills,
                job_title=target_job_title,
            )
            analysis_result["roadmap"] = roadmap
        except Exception as exc:
            app.logger.exception("Roadmap generation exception: %s", type(exc).__name__)

    # Save to database atomically
    try:
        safe_name = secure_filename(file.filename) or default_filename
        analysis_id = save_analysis(
            resume_name=safe_name,
            result=analysis_result,
            candidate_name=candidate_name,
            user_id=user_id,
        )
        if user_id is not None:
            app.logger.info(
                "Saved %s analysis #%s for user %s with match score %s",
                log_prefix,
                analysis_id,
                user_id,
                analysis_result.get("match_score"),
            )
        else:
            app.logger.info(
                "Saved %s analysis #%s for file %s with match score %s",
                log_prefix,
                analysis_id,
                safe_name,
                analysis_result.get("match_score"),
            )
    except Exception as exc:
        app.logger.exception("Database save error: %s", type(exc).__name__)
        raise ResumeWorkflowError(msg["db_error"], "danger") from exc

    return analysis_id, analysis_result


# -----------------------------------------------------------------------------
# Portal Landing Page
# -----------------------------------------------------------------------------

@app.route("/")
def home():
    """Portal entry gateway enabling user to choose HR or Candidate portal."""
    runtime = _get_runtime_settings_summary()
    return render_template(
        "portal_select.html",
        db_backend_label=runtime["db_short_label"],
        public_demo_mode=runtime["public_demo_mode"],
    )


# -----------------------------------------------------------------------------
# HR Recruitment Portal Routes (Protected by @hr_required)
# -----------------------------------------------------------------------------

@app.route("/hr")
@app.route("/hr/dashboard")
@hr_required
def hr_dashboard():
    """HR Recruitment Dashboard with real SQL analytics and pipeline summaries."""
    analytics = get_analytics_summary()
    recent_candidates = get_recent_candidate_analyses(limit=HR_DASHBOARD_RECENT_LIMIT)
    high_priority_gaps = get_high_priority_skill_gaps(limit=HR_DASHBOARD_GAP_LIMIT)
    active_jobs = get_active_jobs_summary()
    pipeline = get_pipeline_summary()

    return render_template(
        "hr/dashboard.html",
        analytics=analytics,
        recent_candidates=recent_candidates,
        high_priority_gaps=high_priority_gaps,
        active_jobs=active_jobs,
        pipeline=pipeline,
    )


@app.route("/hr/analyze", methods=["GET", "POST"])
@hr_required
def hr_analyze():
    """HR Resume Screening: upload PDF resume and evaluate against job description."""
    if request.method == "GET":
        return render_template("hr/analyze.html", min_jd_chars=MIN_JOB_DESCRIPTION_CHARS)

    candidate_name = request.form.get("candidate_name", "").strip() or None
    job_title = request.form.get("job_title", "")
    job_description = request.form.get("job_description", "")
    file = request.files.get("resume")

    try:
        analysis_id, analysis_result = _process_resume_analysis(
            file=file,
            job_title=job_title,
            job_description=job_description,
            candidate_name=candidate_name,
            user_id=None,  # HR screenings are recruiter-level evaluations
            include_roadmap=False,
            default_filename="candidate_resume.pdf",
            log_prefix="HR",
        )
    except ResumeWorkflowError as err:
        flash(err.message, err.category)
        return redirect(url_for("hr_analyze"))

    flash(f"Candidate resume evaluated successfully! Match score: {analysis_result.get('match_score', 0)}%.", "success")
    return redirect(url_for("hr_candidate_detail", analysis_id=analysis_id))


@app.route("/hr/candidates")
@hr_required
def hr_candidates():
    """Directory of all evaluated candidates ordered newest first."""
    candidates = get_all_analyses(limit=HR_CANDIDATES_PAGE_LIMIT)
    return render_template("hr/candidates.html", candidates=candidates)


@app.route("/hr/candidates/<int:analysis_id>")
@hr_required
def hr_candidate_detail(analysis_id: int):
    """Detailed candidate assessment dossier and skill gap audit."""
    analysis = get_analysis(analysis_id)
    if not analysis:
        abort(404)
    return render_template("hr/candidate_detail.html", analysis=analysis)


@app.route("/hr/candidates/<int:analysis_id>/delete", methods=["POST"])
@hr_required
def hr_candidate_delete(analysis_id: int):
    """Permanently delete candidate evaluation and cascade delete related rows."""
    success = delete_analysis(analysis_id)
    if success:
        flash(f"Candidate evaluation #{analysis_id} and all related records deleted.", "success")
    else:
        flash(f"Candidate #{analysis_id} not found or already deleted.", "warning")
    return redirect(url_for("hr_candidates"))


@app.route("/hr/compare")
@hr_required
def hr_compare():
    """Side-by-side comparison of candidate scores and skill proficiencies."""
    all_candidates = get_all_analyses(limit=HR_COMPARE_CANDIDATES_LIMIT)
    c1_id = request.args.get("c1", type=int)
    c2_id = request.args.get("c2", type=int)

    selected_c1 = get_analysis(c1_id) if c1_id else None
    selected_c2 = get_analysis(c2_id) if c2_id else None

    return render_template(
        "hr/compare.html",
        all_candidates=all_candidates,
        selected_c1=selected_c1,
        selected_c2=selected_c2,
    )


@app.route("/hr/jobs")
@hr_required
def hr_jobs():
    """Active job requisitions aggregated from candidate evaluations."""
    jobs = get_active_jobs_summary()
    return render_template("hr/jobs.html", jobs=jobs)


@app.route("/hr/skill_gaps")
@hr_required
def hr_skill_gaps():
    """Audit of candidate talent deficits and missing skill frequencies."""
    high_priority_gaps = get_high_priority_skill_gaps(limit=HR_SKILL_GAPS_HIGH_LIMIT)
    total_gaps = get_most_frequently_missing_skills(limit=HR_SKILL_GAPS_TOTAL_LIMIT)
    return render_template(
        "hr/skill_gaps.html",
        high_priority_gaps=high_priority_gaps,
        total_gaps=total_gaps,
    )


@app.route("/hr/pipeline")
@hr_required
def hr_pipeline():
    """Talent pipeline stages based on candidate match scores."""
    pipeline = get_pipeline_summary()
    return render_template("hr/pipeline.html", pipeline=pipeline)


@app.route("/hr/analytics")
@hr_required
def hr_analytics():
    """Recruitment analytics dashboard with SQL aggregate metrics."""
    analytics = get_analytics_summary()
    top_gaps = get_most_frequently_missing_skills(limit=HR_ANALYTICS_TOP_GAPS_LIMIT)
    return render_template("hr/analytics.html", analytics=analytics, top_gaps=top_gaps)


@app.route("/hr/reports")
@hr_required
def hr_reports():
    """Candidate screening reports and exportable evaluation dossiers."""
    candidates = get_all_analyses(limit=HR_REPORTS_LIMIT)
    return render_template("hr/reports.html", candidates=candidates)


@app.route("/hr/settings", methods=["GET", "POST"])
@hr_required
def hr_settings():
    """Recruitment portal configuration view (read-only environment-backed settings)."""
    if request.method == "POST":
        flash("HR configuration is read-only and managed via environment variables. No changes were saved.", "warning")
        return redirect(url_for("hr_settings"))
    settings_info = _get_runtime_settings_summary()
    return render_template("hr/settings.html", settings_info=settings_info)


# -----------------------------------------------------------------------------
# Candidate Career Portal Routes (Protected by @candidate_required)
# -----------------------------------------------------------------------------

def _build_candidate_progress_summary(analysis_id: Optional[int] = None) -> Dict[str, Any]:
    """Helper to aggregate progress statistics across learning milestones."""
    if not analysis_id:
        user_id = _get_active_user_id()
        latest = get_candidate_latest_analysis(user_id) if user_id else get_latest_analysis()
        if not latest:
            return {
                "total": 0, "total_tracked": 0, "completed": 0, "completed_count": 0,
                "project_completed": 0, "in_progress": 0, "not_started": 0,
                "verified": 0, "verified_count": 0, "completion_rate": 0, "completion_percentage": 0.0,
            }
        analysis_id = latest["id"]

    analysis = get_analysis(analysis_id)
    if not analysis or not analysis.get("learning_progress"):
        return {
            "total": 0, "total_tracked": 0, "completed": 0, "completed_count": 0,
            "project_completed": 0, "in_progress": 0, "not_started": 0,
            "verified": 0, "verified_count": 0, "completion_rate": 0, "completion_percentage": 0.0,
        }

    progs = analysis["learning_progress"]
    total = len(progs)
    completed = sum(1 for p in progs if p.get("learning_status") in ("Project Completed", "Verified"))
    project_completed = sum(1 for p in progs if p.get("learning_status") == "Project Completed")
    in_progress = sum(1 for p in progs if p.get("learning_status") in ("Learning", "Practicing"))
    not_started = sum(1 for p in progs if p.get("learning_status") == "Not Started")
    verified = sum(1 for p in progs if p.get("verification_status") == 1 or p.get("learning_status") == "Verified")
    rate = round((completed / total * 100), 1) if total > 0 else 0.0

    return {
        "total": total,
        "total_tracked": total,
        "completed": completed,
        "completed_count": completed,
        "project_completed": project_completed,
        "in_progress": in_progress,
        "not_started": not_started,
        "verified": verified,
        "verified_count": verified,
        "completion_rate": rate,
        "completion_percentage": rate,
    }


@app.route("/candidate")
@app.route("/candidate/dashboard")
@candidate_required
def candidate_dashboard():
    """Candidate Career Dashboard with personalized match scores and learning progress."""
    user_id = _get_active_user_id()
    if user_id:
        latest_analysis = get_candidate_latest_analysis(user_id)
        all_analyses = get_candidate_analyses(user_id, limit=CANDIDATE_DASHBOARD_HISTORY_LIMIT)
    else:
        latest_analysis = get_latest_analysis()
        all_analyses = get_all_analyses(limit=CANDIDATE_DASHBOARD_HISTORY_LIMIT)

    progress_summary = _build_candidate_progress_summary(latest_analysis["id"] if latest_analysis else None)

    return render_template(
        "candidate/dashboard.html",
        latest_analysis=latest_analysis,
        all_analyses=all_analyses,
        progress_summary=progress_summary,
    )


@app.route("/candidate/resume")
@candidate_required
def candidate_resume():
    """Candidate active resume overview and extracted competencies."""
    user_id = _get_active_user_id()
    latest_analysis = get_candidate_latest_analysis(user_id) if user_id else get_latest_analysis()
    return render_template("candidate/resume.html", latest_analysis=latest_analysis)


@app.route("/candidate/analyze", methods=["GET", "POST"])
@candidate_required
def candidate_analyze():
    """Evaluate candidate resume, detect skill gaps, and generate learning roadmap."""
    if request.method == "GET":
        default_job_title = request.args.get("job_title", "")
        return render_template(
            "candidate/analyze.html",
            default_job_title=default_job_title,
            min_jd_chars=MIN_JOB_DESCRIPTION_CHARS,
        )

    active_user_name = None if is_public_demo_active() else session.get("user_name")
    candidate_name = request.form.get("candidate_name", "").strip() or active_user_name or "Candidate"
    job_title = request.form.get("job_title", "")
    job_description = request.form.get("job_description", "")
    file = request.files.get("resume")
    user_id = _get_active_user_id()

    candidate_messages = {
        "missing_title": "Please enter the title of your target job.",
        "missing_file": "Please select your PDF resume to evaluate.",
        "invalid_ext": "Only .pdf resume documents are accepted.",
        "extract_error": "Could not extract text from your PDF. Please ensure it is a text-based PDF.",
        "ai_error_prefix": "Evaluation error",
        "ai_unexpected": "An unexpected error occurred during analysis. Please try again shortly.",
        "db_error": "Failed to persist analysis to the database.",
    }

    try:
        analysis_id, analysis_result = _process_resume_analysis(
            file=file,
            job_title=job_title,
            job_description=job_description,
            candidate_name=candidate_name,
            user_id=user_id,
            include_roadmap=True,
            default_filename="resume.pdf",
            messages=candidate_messages,
            log_prefix="Candidate",
        )
    except ResumeWorkflowError as err:
        flash(err.message, err.category)
        return redirect(url_for("candidate_analyze"))

    flash(f"Evaluation complete! Your match score is {analysis_result.get('match_score', 0)}% and your roadmap is ready.", "success")
    return redirect(url_for("candidate_analysis_detail", analysis_id=analysis_id))


@app.route("/candidate/analysis/<int:analysis_id>")
@candidate_required
def candidate_analysis_detail(analysis_id: int):
    """Detailed candidate view with ATS match feedback and personalized roadmap."""
    analysis = get_analysis(analysis_id)
    if not analysis:
        abort(404)

    # Ownership check: Candidate cannot view other candidates' records
    if not is_public_demo_active():
        user_id = session.get("user_id")
        if analysis.get("user_id") and analysis["user_id"] != user_id:
            return render_template("403.html"), 403

    feedback = analysis.get("feedback") or {}
    roadmap = feedback.get("roadmap")

    # If roadmap is not stored in feedback, generate dynamically from skill gaps
    if not roadmap and analysis.get("skill_gaps"):
        try:
            target_job_title = str(analysis.get("job_title") or "Target Role").strip() or "Target Role"
            roadmap = generate_learning_roadmap(
                missing_skills=analysis["skill_gaps"],
                job_title=target_job_title,
            )
        except Exception as exc:
            app.logger.warning("Dynamic roadmap fallback failed: %s", type(exc).__name__)

    return render_template(
        "candidate/analysis_detail.html",
        analysis=analysis,
        roadmap=roadmap,
    )


@app.route("/candidate/skill_gaps")
@candidate_required
def candidate_skill_gaps():
    """Overview of prioritized missing skills for the candidate."""
    user_id = _get_active_user_id()
    latest_analysis = get_candidate_latest_analysis(user_id) if user_id else get_latest_analysis()
    return render_template("candidate/skill_gaps.html", latest_analysis=latest_analysis)


@app.route("/candidate/roadmap")
@candidate_required
def candidate_roadmap():
    """Weekly structured learning roadmap with verified resources and project deliverables."""
    analysis_id = request.args.get("analysis_id", type=int)
    user_id = _get_active_user_id()

    if analysis_id:
        analysis = get_analysis(analysis_id)
        if not analysis:
            abort(404)
        if not is_public_demo_active() and analysis.get("user_id") and analysis["user_id"] != user_id:
            return render_template("403.html"), 403
    else:
        analysis = get_candidate_latest_analysis(user_id) if user_id else get_latest_analysis()

    roadmap = None
    if analysis:
        feedback = analysis.get("feedback") or {}
        roadmap = feedback.get("roadmap")
        if not roadmap and analysis.get("skill_gaps"):
            try:
                target_job_title = str(analysis.get("job_title") or "Target Role").strip() or "Target Role"
                roadmap = generate_learning_roadmap(
                    missing_skills=analysis["skill_gaps"],
                    job_title=target_job_title,
                )
            except Exception as exc:
                app.logger.warning("Dynamic roadmap generation failed: %s", type(exc).__name__)

    return render_template("candidate/roadmap.html", roadmap=roadmap, analysis=analysis)


@app.route("/candidate/progress", methods=["GET", "POST"])
@candidate_required
def candidate_progress():
    """Manage and update practical learning milestones and project evidence."""
    user_id = _get_active_user_id()
    analyses = (
        get_candidate_analyses(user_id, limit=CANDIDATE_WORKSPACE_ANALYSES_LIMIT)
        if user_id
        else get_all_analyses(limit=CANDIDATE_WORKSPACE_ANALYSES_LIMIT)
    )

    if request.method == "POST":
        analysis_id = request.form.get("analysis_id", type=int)
        skill_name = request.form.get("skill_name", "").strip()
        learning_status = request.form.get("learning_status", "").strip()
        project_description = request.form.get("project_description", "").strip() or None
        evidence_reference = request.form.get("evidence_reference", "").strip() or None

        if not analysis_id or not skill_name or not learning_status:
            flash("Please provide analysis ID, skill name, and updated status.", "danger")
            return redirect(url_for("candidate_progress"))

        # Verify candidate owns this analysis
        if not is_public_demo_active() and user_id:
            if not verify_analysis_ownership(analysis_id, user_id):
                return render_template("403.html"), 403

        try:
            is_verified = (learning_status == "Verified")
            update_learning_progress(
                analysis_id=analysis_id,
                skill_name=skill_name,
                status=learning_status,
                project_description=project_description,
                evidence_reference=evidence_reference,
                is_verified=is_verified,
            )
            flash(f"Learning status updated for '{skill_name}' successfully!", "success")
        except ValueError as ve:
            flash(str(ve), "warning")
        except Exception as exc:
            app.logger.exception("Progress update exception: %s", type(exc).__name__)
            flash("Failed to update milestone progress.", "danger")

        return redirect(url_for("candidate_progress", analysis_id=analysis_id))

    # GET request
    selected_id = request.args.get("analysis_id", type=int)
    if not selected_id and analyses:
        selected_id = analyses[0]["id"]

    selected_analysis = get_analysis(selected_id) if selected_id else None
    if selected_analysis and not is_public_demo_active() and user_id:
        if selected_analysis.get("user_id") and selected_analysis["user_id"] != user_id:
            return render_template("403.html"), 403

    progress_records = selected_analysis["learning_progress"] if selected_analysis else []
    progress_summary = _build_candidate_progress_summary(selected_id)

    return render_template(
        "candidate/progress.html",
        analyses=analyses,
        selected_analysis_id=selected_id,
        progress_records=progress_records,
        progress_summary=progress_summary,
    )


def _normalize_comparison_result_for_template(result: Dict[str, Any]) -> Dict[str, Any]:
    """Populate improvement template keys from compare_resume_analyses() without altering its schema."""
    normalized = dict(result)
    normalized.setdefault("original_score", normalized.get("original_match_score", 0))
    normalized.setdefault("updated_score", normalized.get("updated_match_score", 0))
    normalized.setdefault("score_change", normalized.get("score_improvement", 0))
    normalized.setdefault(
        "remaining_missing_skills",
        normalized.get("remaining_skill_gaps", []),
    )
    if "improvement_advice" not in normalized:
        actions = normalized.get("next_recommended_actions") or []
        normalized["improvement_advice"] = " ".join(str(a) for a in actions if a)
    return normalized


@app.route("/candidate/improvement", methods=["GET", "POST"])
@candidate_required
def candidate_improvement():
    """Re-evaluate an updated resume against a baseline analysis to verify gap reduction."""
    user_id = _get_active_user_id()
    analyses = (
        get_candidate_analyses(user_id, limit=CANDIDATE_WORKSPACE_ANALYSES_LIMIT)
        if user_id
        else get_all_analyses(limit=CANDIDATE_WORKSPACE_ANALYSES_LIMIT)
    )

    if request.method == "POST":
        baseline_id = request.form.get("baseline_analysis_id", type=int)
        file = request.files.get("resume")

        if not baseline_id:
            flash("Please choose a baseline analysis to compare against.", "danger")
            return redirect(url_for("candidate_improvement"))

        original = get_analysis(baseline_id)
        if not original:
            flash("Baseline analysis not found.", "danger")
            return redirect(url_for("candidate_improvement"))

        if not is_public_demo_active() and user_id and original.get("user_id") and original["user_id"] != user_id:
            return render_template("403.html"), 403

        feedback = original.get("feedback") or {}
        stored_job_description = str(
            original.get("job_description")
            or feedback.get("job_description")
            or ""
        ).strip()
        if not stored_job_description:
            flash(
                "Resume re-evaluation cannot run because the original job description is not stored for this baseline analysis (a database schema update is required to persist job descriptions).",
                "warning",
            )
            return redirect(url_for("candidate_improvement"))

        if not file or not file.filename:
            flash("Please select your updated PDF resume.", "danger")
            return redirect(url_for("candidate_improvement"))

        if not file.filename.lower().endswith(".pdf"):
            flash("Only .pdf files are supported for resume comparison.", "danger")
            return redirect(url_for("candidate_improvement"))

        try:
            updated_text = extract_text(file.stream)
        except ValueError as ve:
            flash(f"Resume extraction failed: {str(ve)}", "danger")
            return redirect(url_for("candidate_improvement"))
        except Exception:
            flash("Could not read updated PDF resume text.", "danger")
            return redirect(url_for("candidate_improvement"))

        # Compare updated resume against baseline using the stored job description
        try:
            comparison_result = compare_resume_analyses(
                original_analysis=feedback,
                updated_resume_text=updated_text,
                job_description=stored_job_description,
            )
        except AIAnalysisError as aie:
            flash(f"Resume comparison failed: {str(aie)}", "danger")
            return redirect(url_for("candidate_improvement"))
        except Exception as exc:
            app.logger.exception("Resume comparison error: %s", type(exc).__name__)
            flash("Error during resume re-evaluation.", "danger")
            return redirect(url_for("candidate_improvement"))

        comparison_result = _normalize_comparison_result_for_template(comparison_result)

        return render_template(
            "candidate/improvement.html",
            analyses=analyses,
            selected_id=baseline_id,
            comparison_result=comparison_result,
        )

    # GET request
    selected_id = analyses[0]["id"] if analyses else None
    return render_template(
        "candidate/improvement.html",
        analyses=analyses,
        selected_id=selected_id,
        comparison_result=None,
    )


@app.route("/candidate/jobs")
@candidate_required
def candidate_jobs():
    """Explore active job roles and benchmark requirements against skills."""
    active_jobs = get_active_jobs_summary()
    jobs_list = [
        {
            "title": j["job_title"],
            "candidate_count": j["candidate_count"],
            "avg_score": j["avg_match_score"],
            "latest_created": j["last_analyzed"],
        }
        for j in active_jobs
    ]
    return render_template("candidate/jobs.html", active_jobs=jobs_list)


@app.route("/candidate/history")
@candidate_required
def candidate_history():
    """Complete evaluation history for the candidate."""
    user_id = _get_active_user_id()
    analyses = (
        get_candidate_analyses(user_id, limit=CANDIDATE_FULL_HISTORY_LIMIT)
        if user_id
        else get_all_analyses(limit=CANDIDATE_FULL_HISTORY_LIMIT)
    )
    return render_template("candidate/history.html", analyses=analyses)


@app.route("/candidate/settings", methods=["GET", "POST"])
@candidate_required
def candidate_settings():
    """Candidate profile settings view (preference persistence disabled without schema migration)."""
    if request.method == "POST":
        flash(
            "Candidate preference saving is currently disabled: persistent preferences require a database schema update.",
            "warning",
        )
        return redirect(url_for("candidate_settings"))

    runtime = _get_runtime_settings_summary()
    demo_mode = runtime["public_demo_mode"]
    user_settings = {
        "candidate_name": None if demo_mode else session.get("user_name"),
        "email": None if demo_mode else session.get("user_email"),
        "persistence_supported": False,
        "db_backend": runtime["db_backend"],
        "public_demo_mode": demo_mode,
    }
    return render_template("candidate/settings.html", settings=user_settings)


# -----------------------------------------------------------------------------
# Main Application Runner
# -----------------------------------------------------------------------------

def resolve_server_config(env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """Resolve local development server host, port, and debug flag safely."""
    source = os.environ if env is None else env
    raw_host = str(source.get("FLASK_HOST") or source.get("HOST") or DEFAULT_HOST).strip()
    host = raw_host or DEFAULT_HOST

    raw_port = source.get("PORT") if source.get("PORT") is not None else source.get("FLASK_PORT")
    port = DEFAULT_PORT
    if raw_port is not None and str(raw_port).strip():
        try:
            parsed_port = int(str(raw_port).strip())
            if 1 <= parsed_port <= 65535:
                port = parsed_port
            else:
                app.logger.warning("PORT out of range [1, 65535]; using default %d.", DEFAULT_PORT)
        except (ValueError, TypeError):
            app.logger.warning("Invalid PORT value; using default %d.", DEFAULT_PORT)

    if is_production_env(source):
        debug = False
    else:
        debug = str(source.get("FLASK_DEBUG", "0")).strip().lower() in ("1", "true", "yes")

    return {"host": host, "port": port, "debug": debug}


if __name__ == "__main__":
    # Local development entry point only; production deployments must use Gunicorn (`gunicorn app:app`).
    server_cfg = resolve_server_config()
    app.run(
        host=server_cfg["host"],
        port=server_cfg["port"],
        debug=server_cfg["debug"],
    )
