"""Database Access and Repository Module for AI Resume Analyzer.

Provides thread-safe Supabase PostgreSQL connection pooling (SSL enforced) with
SQLite fallback support, schema initialization, atomic transactional writes,
retrieval, learning progress updates, cascade deletions, and SQL analytics.
"""

from contextlib import contextmanager
import json
import logging
import os
import re
import sqlite3
import threading
from typing import Any, Dict, List, Mapping, Optional

from dotenv import load_dotenv
import psycopg2
from psycopg2 import pool
from psycopg2.extras import Json, RealDictCursor

from score_config import (
    PIPELINE_POTENTIAL_MIN,
    PIPELINE_REVIEW_MIN,
    PIPELINE_SHORTLIST_MIN,
)

# Load environment configuration
load_dotenv()

logger = logging.getLogger(__name__)

# Path to database directory and default database file
DATABASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB_PATH = os.path.join(DATABASE_DIR, "resume_analyzer.db")
SCHEMA_PATH = os.path.join(DATABASE_DIR, "schema.sql")

VALID_ROLES = ("hr", "candidate")

VALID_LEARNING_STATUSES = (
    "Not Started",
    "Learning",
    "Practicing",
    "Project Completed",
    "Verified",
)


# -----------------------------------------------------------------------------
# PostgreSQL (Supabase) Connection Manager & Pooling (Step 5A)
# -----------------------------------------------------------------------------

class DatabaseConnectionError(Exception):
    """Raised when a database connection or pool operation fails."""
    pass


def mask_database_url(url: Optional[str]) -> str:
    """Mask passwords and credentials in database URLs for safe logging."""
    if not url:
        return "postgresql://***:****@***:***/***"
    try:
        return re.sub(r":([^/@]+)@", ":****@", str(url).strip())
    except Exception:
        return "postgresql://***:****@***:***/***"


def get_database_url() -> str:
    """Retrieve and clean DATABASE_URL from environment variables.

    Handles possible duplicate prefixes ('DATABASE_URL=postgresql://...')
    and surrounding quotes.

    Raises:
        DatabaseConnectionError: If DATABASE_URL is missing or empty.
    """
    raw_url = os.environ.get("DATABASE_URL")
    if not raw_url or not str(raw_url).strip():
        raise DatabaseConnectionError(
            "DATABASE_URL environment variable is missing or empty. Please define it in your .env file."
        )

    url = str(raw_url).strip()
    if url.startswith("DATABASE_URL="):
        url = url[len("DATABASE_URL="):].strip()
    url = url.strip('"').strip("'")

    if not url:
        raise DatabaseConnectionError("DATABASE_URL environment variable contains an empty value.")
    return url


DEFAULT_PG_POOL_MIN_CONN = 1
DEFAULT_PG_POOL_MAX_CONN = 10
DEFAULT_PG_CONNECT_TIMEOUT = 10
PG_SSL_MODE = "require"

_pg_pool: Optional[pool.ThreadedConnectionPool] = None
_pool_lock = threading.Lock()


def _parse_positive_int(
    raw_value: Any,
    default: int,
    var_name: str,
    minimum: int = 1,
    maximum: int = 1000,
) -> int:
    """Safely parse and bound a positive integer configuration value."""
    if raw_value is None or not str(raw_value).strip():
        return default
    try:
        parsed = int(str(raw_value).strip())
        if parsed < minimum or parsed > maximum:
            logger.warning(
                "%s out of valid range [%d, %d]; using default %d.",
                var_name,
                minimum,
                maximum,
                default,
            )
            return default
        return parsed
    except (ValueError, TypeError):
        logger.warning("Invalid integer value for %s; using default %d.", var_name, default)
        return default


def resolve_pg_pool_config(env: Optional[Mapping[str, str]] = None) -> Dict[str, int]:
    """Resolve and validate PostgreSQL connection pool and timeout settings."""
    source = os.environ if env is None else env
    minconn = _parse_positive_int(
        source.get("PG_POOL_MIN_CONN"),
        DEFAULT_PG_POOL_MIN_CONN,
        "PG_POOL_MIN_CONN",
        minimum=1,
        maximum=100,
    )
    maxconn = _parse_positive_int(
        source.get("PG_POOL_MAX_CONN"),
        DEFAULT_PG_POOL_MAX_CONN,
        "PG_POOL_MAX_CONN",
        minimum=1,
        maximum=200,
    )
    if minconn > maxconn:
        logger.warning(
            "PG_POOL_MIN_CONN (%d) exceeds PG_POOL_MAX_CONN (%d); clamping minconn to %d.",
            minconn,
            maxconn,
            maxconn,
        )
        minconn = maxconn

    connect_timeout = _parse_positive_int(
        source.get("PG_CONNECT_TIMEOUT"),
        DEFAULT_PG_CONNECT_TIMEOUT,
        "PG_CONNECT_TIMEOUT",
        minimum=1,
        maximum=120,
    )
    return {
        "minconn": minconn,
        "maxconn": maxconn,
        "connect_timeout": connect_timeout,
    }


def get_pg_pool(
    db_url: Optional[str] = None,
    minconn: Optional[int] = None,
    maxconn: Optional[int] = None,
    connect_timeout: Optional[int] = None,
) -> pool.ThreadedConnectionPool:
    """Retrieve or initialize the thread-safe PostgreSQL connection pool.

    Enforces SSL encryption (sslmode='require') and RealDictCursor row factory.

    Args:
        db_url: Optional override connection string. Defaults to get_database_url().
        minconn: Optional override minimum connections maintained in pool.
        maxconn: Optional override maximum connections allowed in pool.
        connect_timeout: Optional override connection timeout in seconds.

    Returns:
        psycopg2.pool.ThreadedConnectionPool: Configured, active connection pool.

    Raises:
        DatabaseConnectionError: If connection to PostgreSQL fails.
    """
    global _pg_pool
    cfg = resolve_pg_pool_config()
    eff_min = cfg["minconn"] if minconn is None else _parse_positive_int(minconn, cfg["minconn"], "minconn", 1, 100)
    eff_max = cfg["maxconn"] if maxconn is None else _parse_positive_int(maxconn, cfg["maxconn"], "maxconn", 1, 200)
    if eff_min > eff_max:
        eff_min = eff_max
    eff_timeout = (
        cfg["connect_timeout"]
        if connect_timeout is None
        else _parse_positive_int(connect_timeout, cfg["connect_timeout"], "connect_timeout", 1, 120)
    )

    with _pool_lock:
        if _pg_pool is None or _pg_pool.closed:
            url = db_url or get_database_url()
            masked = mask_database_url(url)
            try:
                _pg_pool = pool.ThreadedConnectionPool(
                    minconn=eff_min,
                    maxconn=eff_max,
                    dsn=url,
                    sslmode=PG_SSL_MODE,
                    cursor_factory=RealDictCursor,
                    connect_timeout=eff_timeout,
                )
                logger.info("Initialized PostgreSQL ThreadedConnectionPool for %s", masked)
            except (psycopg2.Error, Exception) as exc:
                clean_err = mask_database_url(str(exc))
                logger.error("Failed to initialize PostgreSQL connection pool for %s: %s", masked, clean_err)
                raise DatabaseConnectionError(
                    f"Failed to connect to PostgreSQL database: {clean_err}"
                ) from None
        return _pg_pool


def close_pg_pool() -> None:
    """Safely close and clean up all connections in the PostgreSQL connection pool."""
    global _pg_pool
    with _pool_lock:
        if _pg_pool is not None and not _pg_pool.closed:
            try:
                _pg_pool.closeall()
                logger.info("Closed all connections in PostgreSQL pool.")
            except Exception as exc:
                logger.warning("Error closing PostgreSQL pool: %s", mask_database_url(str(exc)))
            finally:
                _pg_pool = None


@contextmanager
def get_pg_connection(db_url: Optional[str] = None):
    """Context manager to borrow a connection from the pool and return it safely.

    Ensures rollback on unhandled exceptions and guarantees return of the
    connection to the pool in all circumstances.

    Yields:
        psycopg2.extensions.connection: Active pooled connection.
    """
    p = get_pg_pool(db_url)
    conn = None
    try:
        conn = p.getconn()
        yield conn
    except Exception:
        if conn and not conn.closed:
            try:
                conn.rollback()
            except Exception:
                pass
        raise
    finally:
        if conn is not None and not conn.closed:
            try:
                p.putconn(conn)
            except Exception as exc:
                logger.warning("Failed to return connection to pool: %s", mask_database_url(str(exc)))


@contextmanager
def get_pg_cursor(db_url: Optional[str] = None, commit: bool = True):
    """Context manager yielding a RealDictCursor from a pooled PostgreSQL connection.

    - Commits transaction automatically if commit=True and no exception occurs.
    - Automatically rolls back on exception.
    - Guarantees cursor is closed and connection is returned to pool upon exit.

    Yields:
        psycopg2.extras.RealDictCursor: Active dictionary-like cursor.
    """
    p = get_pg_pool(db_url)
    conn = None
    cur = None
    try:
        conn = p.getconn()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        yield cur
        if commit and not conn.closed:
            conn.commit()
    except Exception:
        if conn and not conn.closed:
            try:
                conn.rollback()
            except Exception:
                pass
        raise
    finally:
        if cur is not None and not cur.closed:
            try:
                cur.close()
            except Exception:
                pass
        if conn is not None and not conn.closed:
            try:
                p.putconn(conn)
            except Exception as exc:
                logger.warning("Failed to return connection to pool: %s", mask_database_url(str(exc)))


def create_pg_connection(db_url: Optional[str] = None, connect_timeout: Optional[int] = None):
    """Create a single standalone PostgreSQL connection with SSL and RealDictCursor.

    Enforces sslmode='require'. Useful for one-off operations or health checks.
    Caller is responsible for closing the connection.
    """
    url = db_url or get_database_url()
    cfg = resolve_pg_pool_config()
    eff_timeout = (
        cfg["connect_timeout"]
        if connect_timeout is None
        else _parse_positive_int(connect_timeout, cfg["connect_timeout"], "connect_timeout", 1, 120)
    )
    try:
        return psycopg2.connect(
            url,
            sslmode=PG_SSL_MODE,
            cursor_factory=RealDictCursor,
            connect_timeout=eff_timeout,
        )
    except psycopg2.Error as exc:
        clean_err = mask_database_url(str(exc))
        raise DatabaseConnectionError(
            f"Failed to connect to PostgreSQL database: {clean_err}"
        ) from None


# -----------------------------------------------------------------------------
# SQLite Connection Management (Preserved for backward compatibility)
# -----------------------------------------------------------------------------


def get_db_connection(db_path: Optional[str] = None) -> sqlite3.Connection:
    """Create and return a configured SQLite database connection.

    Always enables foreign keys and sets Row factory for dictionary-like access.
    """
    path = db_path or DEFAULT_DB_PATH
    conn = sqlite3.connect(path)
    # Crucial requirement: enable foreign keys on every connection
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Optional[str] = None) -> None:
    """Initialize database tables, indexes, and run safe migrations.

    Safe to execute multiple times (CREATE TABLE IF NOT EXISTS).
    Preserves existing data without table drops.
    """
    path = db_path or DEFAULT_DB_PATH
    if not os.path.exists(SCHEMA_PATH):
        raise FileNotFoundError(f"Database schema file not found at '{SCHEMA_PATH}'")

    with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
        schema_sql = f.read()

    conn = get_db_connection(path)
    try:
        conn.executescript(schema_sql)

        # Safe migration for existing databases: ensure user_id column exists on analyses
        cur = conn.cursor()
        cur.execute("PRAGMA table_info(analyses);")
        existing_cols = [row["name"] for row in cur.fetchall()]
        if "user_id" not in existing_cols:
            conn.execute("ALTER TABLE analyses ADD COLUMN user_id INTEGER REFERENCES users(id) ON DELETE SET NULL;")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_analyses_user_id ON analyses(user_id);")

        conn.commit()
    finally:
        conn.close()


# -----------------------------------------------------------------------------
# User Management & Authentication Functions (Step 5B Migrated to PostgreSQL)
# -----------------------------------------------------------------------------

def _should_use_sqlite(db_path: Optional[str] = None) -> bool:
    """Determine whether to route to SQLite (for isolated test fixtures) or PostgreSQL."""
    if db_path is not None:
        return True
    if DEFAULT_DB_PATH != os.path.join(DATABASE_DIR, "resume_analyzer.db"):
        return True
    if os.environ.get("FORCE_SQLITE") == "1":
        return True
    return False


@contextmanager
def _get_db_cursor(db_path: Optional[str] = None, commit: bool = False):
    """Yield (cursor, is_sqlite) with unified connection, transaction, and cleanup handling."""
    if not _should_use_sqlite(db_path):
        with get_pg_cursor(commit=commit) as cur:
            yield cur, False
        return

    conn = get_db_connection(db_path)
    try:
        cur = conn.cursor()
        yield cur, True
        if commit:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _adapt_sql(pg_sql: str, is_sqlite: bool) -> str:
    """Convert static PostgreSQL %s placeholders to SQLite ? placeholders when targeting SQLite."""
    return pg_sql.replace("%s", "?") if is_sqlite else pg_sql


def _format_timestamp(value: Any) -> Any:
    """Normalize datetime/timestamp values to ISO strings identically across backends."""
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def create_user(
    full_name: str,
    email: str,
    password_hash: str,
    role: str,
    organization_name: Optional[str] = None,
    is_active: int = 1,
    db_path: Optional[str] = None,
) -> int:
    """Register a new user in the database.

    Enforces unique, lowercased email addresses and valid roles.
    Raises ValueError on invalid role or duplicate email.
    """
    clean_name = str(full_name).strip()
    clean_email = str(email).strip().lower()
    clean_role = str(role).strip().lower()

    if not clean_name:
        raise ValueError("User full name is required.")
    if not clean_email or "@" not in clean_email:
        raise ValueError("A valid email address is required.")
    if clean_role not in VALID_ROLES:
        raise ValueError(f"Invalid user role '{clean_role}'. Must be one of: {VALID_ROLES}")
    if not password_hash:
        raise ValueError("Password hash is required.")

    org = str(organization_name).strip() if organization_name else None

    if not _should_use_sqlite(db_path):
        with get_pg_cursor(commit=True) as cur:
            try:
                cur.execute(
                    """
                    INSERT INTO users (
                        full_name, email, password_hash, role, organization_name, is_active
                    ) VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING id;
                    """,
                    (clean_name, clean_email, password_hash, clean_role, org, bool(is_active)),
                )
                row = cur.fetchone()
                if not row or "id" not in row:
                    raise RuntimeError("Failed to obtain last inserted row ID for user in PostgreSQL.")
                return row["id"]
            except psycopg2.IntegrityError as exc:
                if getattr(exc, "pgcode", None) == "23505" or "unique" in str(exc).lower() or "users_email_key" in str(exc).lower():
                    raise ValueError(f"An account with the email '{clean_email}' already exists.")
                raise exc

    # SQLite fallback (isolated test fixture compatibility)
    conn = get_db_connection(db_path)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO users (
                full_name, email, password_hash, role, organization_name, is_active
            ) VALUES (?, ?, ?, ?, ?, ?);
            """,
            (clean_name, clean_email, password_hash, clean_role, org, int(is_active)),
        )
        user_id = cur.lastrowid
        if user_id is None:
            raise RuntimeError("Failed to obtain last inserted row ID for user.")
        conn.commit()
        return user_id
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        if "UNIQUE" in str(exc).upper() or "users.email" in str(exc).lower():
            raise ValueError(f"An account with the email '{clean_email}' already exists.")
        raise exc
    finally:
        conn.close()


def get_user_by_email(email: str, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Look up a user record by email address (case-insensitive)."""
    if not email:
        return None
    clean_email = email.strip().lower()

    with _get_db_cursor(db_path=db_path, commit=False) as (cur, is_sqlite):
        cur.execute(
            _adapt_sql("SELECT * FROM users WHERE LOWER(email) = LOWER(%s);", is_sqlite),
            (clean_email,),
        )
        row = cur.fetchone()
        return dict(row) if row else None


def get_user_by_id(user_id: int, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Look up a user record by primary key ID."""
    if not user_id:
        return None

    with _get_db_cursor(db_path=db_path, commit=False) as (cur, is_sqlite):
        cur.execute(
            _adapt_sql("SELECT * FROM users WHERE id = %s;", is_sqlite),
            (user_id,),
        )
        row = cur.fetchone()
        return dict(row) if row else None


def update_user_password(user_id: int, new_password_hash: str, db_path: Optional[str] = None) -> bool:
    """Update a user's password hash and updated_at timestamp."""
    if not user_id or not new_password_hash:
        return False

    with _get_db_cursor(db_path=db_path, commit=True) as (cur, is_sqlite):
        ts_expr = "datetime('now')" if is_sqlite else "NOW()"
        sql = f"UPDATE users SET password_hash = %s, updated_at = {ts_expr} WHERE id = %s;"
        cur.execute(_adapt_sql(sql, is_sqlite), (new_password_hash, user_id))
        return cur.rowcount > 0


def update_user_status(user_id: int, is_active: int, db_path: Optional[str] = None) -> bool:
    """Activate or deactivate a user account."""
    with _get_db_cursor(db_path=db_path, commit=True) as (cur, is_sqlite):
        ts_expr = "datetime('now')" if is_sqlite else "NOW()"
        active_val = (1 if is_active else 0) if is_sqlite else bool(is_active)
        sql = f"UPDATE users SET is_active = %s, updated_at = {ts_expr} WHERE id = %s;"
        cur.execute(_adapt_sql(sql, is_sqlite), (active_val, user_id))
        return cur.rowcount > 0


def save_analysis(
    resume_name: str,
    result: Dict[str, Any],
    candidate_name: Optional[str] = None,
    user_id: Optional[int] = None,
    db_path: Optional[str] = None,
) -> int:
    """Save an analysis, its skill gaps, and initial learning progress in one transaction.

    Args:
        resume_name: Filename of the uploaded PDF.
        result: Dictionary returned from analyze_resume.
        candidate_name: Optional candidate name.
        user_id: Optional foreign key to users.id for candidate-owned analyses.
        db_path: Optional custom SQLite file path.

    Returns:
        int: The newly generated analysis ID.

    Raises:
        Exception: Rolls back transaction and re-raises on any error.
    """
    if not result:
        raise ValueError("Cannot save an empty analysis result.")

    job_title = str(result.get("job_title", "Target Role")).strip()
    match_score = int(result.get("match_score", 0))
    overall_summary = str(result.get("overall_summary", "")).strip()

    missing_skills = result.get("missing_skills", [])
    seen_skills = set()
    cleaned_gaps = []

    for gap in missing_skills:
        if isinstance(gap, dict):
            skill = str(gap.get("skill", "")).strip()
            category = str(gap.get("category", "Technical Skill")).strip()
            priority = str(gap.get("priority", "Medium")).strip().capitalize()
            if priority not in ("High", "Medium", "Low"):
                priority = "Medium"
            req_type = str(gap.get("requirement_type", "Mandatory")).strip()
            status = str(gap.get("status", "Not demonstrated")).strip()
            resume_ev = str(gap.get("resume_evidence", "")).strip()
            rec = str(gap.get("recommendation", "")).strip()
        elif isinstance(gap, str):
            skill = gap.strip()
            category = "Technical Skill"
            priority = "Medium"
            req_type = "Mandatory"
            status = "Not demonstrated"
            resume_ev = "No supporting evidence found in resume"
            rec = f"Build practical projects with {skill}."
        else:
            continue

        if not skill or skill.lower() in seen_skills:
            continue
        seen_skills.add(skill.lower())
        cleaned_gaps.append((skill, category, priority, req_type, status, resume_ev, rec))

    if not _should_use_sqlite(db_path):
        with get_pg_cursor(commit=True) as cur:
            # 1. Insert into analyses
            cur.execute(
                """
                INSERT INTO analyses (
                    user_id, candidate_name, resume_name, job_title, match_score, overall_summary, feedback_json
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id;
                """,
                (user_id, candidate_name, resume_name, job_title, match_score, overall_summary, Json(result)),
            )
            row = cur.fetchone()
            if not row or "id" not in row:
                raise RuntimeError("Failed to obtain inserted analysis ID from PostgreSQL.")
            analysis_id = row["id"]

            # 2. Insert skill_gaps and initialize learning_progress
            for skill, category, priority, req_type, status, resume_ev, rec in cleaned_gaps:
                cur.execute(
                    """
                    INSERT INTO skill_gaps (
                        analysis_id, skill_name, category, priority, requirement_type,
                        status, resume_evidence, recommendation
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s);
                    """,
                    (analysis_id, skill, category, priority, req_type, status, resume_ev, rec),
                )
                cur.execute(
                    """
                    INSERT INTO learning_progress (
                        analysis_id, skill_name, learning_status, project_description,
                        evidence_reference, verification_status
                    ) VALUES (%s, %s, 'Not Started', NULL, NULL, false);
                    """,
                    (analysis_id, skill),
                )
            return analysis_id

    # SQLite fallback
    feedback_json = json.dumps(result)
    conn = get_db_connection(db_path)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO analyses (
                user_id, candidate_name, resume_name, job_title, match_score, overall_summary, feedback_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            (user_id, candidate_name, resume_name, job_title, match_score, overall_summary, feedback_json),
        )
        analysis_id = cur.lastrowid
        if analysis_id is None:
            raise RuntimeError("Failed to obtain last inserted row ID for analysis.")

        for skill, category, priority, req_type, status, resume_ev, rec in cleaned_gaps:
            cur.execute(
                """
                INSERT INTO skill_gaps (
                    analysis_id, skill_name, category, priority, requirement_type,
                    status, resume_evidence, recommendation
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (analysis_id, skill, category, priority, req_type, status, resume_ev, rec),
            )
            cur.execute(
                """
                INSERT INTO learning_progress (
                    analysis_id, skill_name, learning_status, project_description,
                    evidence_reference, verification_status
                ) VALUES (?, ?, 'Not Started', NULL, NULL, 0);
                """,
                (analysis_id, skill),
            )

        conn.commit()
        return analysis_id
    except Exception as exc:
        conn.rollback()
        raise exc
    finally:
        conn.close()


def get_analysis(analysis_id: int, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Retrieve a complete analysis by ID including skill gaps and learning progress.

    Returns None if the analysis ID is not found.
    """
    if not _should_use_sqlite(db_path):
        with get_pg_cursor(commit=False) as cur:
            cur.execute("SELECT * FROM analyses WHERE id = %s;", (analysis_id,))
            row = cur.fetchone()
            if not row:
                return None

            cur.execute(
                """
                SELECT * FROM skill_gaps
                WHERE analysis_id = %s
                ORDER BY CASE priority WHEN 'High' THEN 1 WHEN 'Medium' THEN 2 ELSE 3 END, skill_name ASC;
                """,
                (analysis_id,),
            )
            gaps_rows = cur.fetchall()

            cur.execute(
                "SELECT * FROM learning_progress WHERE analysis_id = %s ORDER BY id ASC;",
                (analysis_id,),
            )
            progress_rows = cur.fetchall()

            raw_feedback = row["feedback_json"]
            if isinstance(raw_feedback, dict):
                feedback_data = raw_feedback
            elif isinstance(raw_feedback, str):
                try:
                    feedback_data = json.loads(raw_feedback)
                except (json.JSONDecodeError, TypeError):
                    feedback_data = {}
            else:
                feedback_data = {}

            created_at_val = (
                row["created_at"].isoformat()
                if hasattr(row["created_at"], "isoformat")
                else str(row["created_at"])
            )

            formatted_progress = []
            for p in progress_rows:
                p_dict = dict(p)
                if p_dict.get("updated_at") and hasattr(p_dict["updated_at"], "isoformat"):
                    p_dict["updated_at"] = p_dict["updated_at"].isoformat()
                formatted_progress.append(p_dict)

            return {
                "id": row["id"],
                "user_id": row["user_id"] if "user_id" in row else None,
                "candidate_name": row["candidate_name"],
                "resume_name": row["resume_name"],
                "job_title": row["job_title"],
                "match_score": row["match_score"],
                "overall_summary": row["overall_summary"],
                "created_at": created_at_val,
                "matched_skills": feedback_data.get("matched_skills", []),
                "suggestions": feedback_data.get("suggestions", []),
                "experience_match": feedback_data.get("experience_match", ""),
                "education_match": feedback_data.get("education_match", ""),
                "skill_gaps": [dict(g) for g in gaps_rows],
                "learning_progress": formatted_progress,
                "feedback": feedback_data,
            }

    # SQLite fallback
    conn = get_db_connection(db_path)
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM analyses WHERE id = ?;", (analysis_id,))
        row = cur.fetchone()
        if not row:
            return None

        cur.execute(
            """
            SELECT * FROM skill_gaps
            WHERE analysis_id = ?
            ORDER BY CASE priority WHEN 'High' THEN 1 WHEN 'Medium' THEN 2 ELSE 3 END, skill_name ASC;
            """,
            (analysis_id,),
        )
        gaps_rows = cur.fetchall()

        cur.execute(
            "SELECT * FROM learning_progress WHERE analysis_id = ? ORDER BY id ASC;",
            (analysis_id,),
        )
        progress_rows = cur.fetchall()

        try:
            feedback_data = json.loads(row["feedback_json"])
        except (json.JSONDecodeError, TypeError):
            feedback_data = {}

        return {
            "id": row["id"],
            "user_id": row["user_id"] if "user_id" in row.keys() else None,
            "candidate_name": row["candidate_name"],
            "resume_name": row["resume_name"],
            "job_title": row["job_title"],
            "match_score": row["match_score"],
            "overall_summary": row["overall_summary"],
            "created_at": row["created_at"],
            "matched_skills": feedback_data.get("matched_skills", []),
            "suggestions": feedback_data.get("suggestions", []),
            "experience_match": feedback_data.get("experience_match", ""),
            "education_match": feedback_data.get("education_match", ""),
            "skill_gaps": [dict(g) for g in gaps_rows],
            "learning_progress": [dict(p) for p in progress_rows],
            "feedback": feedback_data,
        }
    finally:
        conn.close()


def get_all_analyses(limit: int = 50, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Retrieve all saved analyses ordered newest-first (UTC created_at DESC)."""
    sql = """
        SELECT id, user_id, candidate_name, resume_name, job_title, match_score, overall_summary, created_at
        FROM analyses
        ORDER BY created_at DESC, id DESC
        LIMIT %s;
    """
    with _get_db_cursor(db_path=db_path, commit=False) as (cur, is_sqlite):
        cur.execute(_adapt_sql(sql, is_sqlite), (limit,))
        rows = cur.fetchall()
        return [
            {**dict(r), "created_at": _format_timestamp(r["created_at"])}
            for r in rows
        ]


def get_candidate_analyses(user_id: int, limit: int = 50, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Retrieve all analyses belonging to a specific candidate, ordered newest-first."""
    sql = """
        SELECT id, user_id, candidate_name, resume_name, job_title, match_score, overall_summary, created_at
        FROM analyses
        WHERE user_id = %s
        ORDER BY created_at DESC, id DESC
        LIMIT %s;
    """
    with _get_db_cursor(db_path=db_path, commit=False) as (cur, is_sqlite):
        cur.execute(_adapt_sql(sql, is_sqlite), (user_id, limit))
        rows = cur.fetchall()
        return [
            {**dict(r), "created_at": _format_timestamp(r["created_at"])}
            for r in rows
        ]


def get_candidate_latest_analysis(user_id: int, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Retrieve the single most recent analysis belonging to a specific candidate."""
    sql = "SELECT id FROM analyses WHERE user_id = %s ORDER BY created_at DESC, id DESC LIMIT 1;"
    with _get_db_cursor(db_path=db_path, commit=False) as (cur, is_sqlite):
        cur.execute(_adapt_sql(sql, is_sqlite), (user_id,))
        row = cur.fetchone()
    if not row:
        return None
    return get_analysis(row["id"], db_path=db_path)


def verify_analysis_ownership(analysis_id: int, user_id: int, db_path: Optional[str] = None) -> bool:
    """Verify whether a candidate analysis belongs to a given user ID."""
    with _get_db_cursor(db_path=db_path, commit=False) as (cur, is_sqlite):
        cur.execute(
            _adapt_sql("SELECT user_id FROM analyses WHERE id = %s;", is_sqlite),
            (analysis_id,),
        )
        row = cur.fetchone()
        if not row:
            return False
        return row["user_id"] == user_id


def update_learning_progress(
    analysis_id: int,
    skill_name: str,
    status: str,
    project_description: Optional[str] = None,
    evidence_reference: Optional[str] = None,
    is_verified: bool = False,
    db_path: Optional[str] = None,
) -> bool:
    """Update learning progress for a skill gap.

    Rule: Verification requires supporting evidence and an explicit verification flag.
    """
    clean_skill = skill_name.strip()
    if status not in VALID_LEARNING_STATUSES:
        raise ValueError(f"Invalid learning status '{status}'. Must be one of: {VALID_LEARNING_STATUSES}")

    # Enforce verification criteria
    if status == "Verified" or is_verified:
        if not evidence_reference or not evidence_reference.strip():
            raise ValueError("Verification requires valid supporting evidence (e.g. project URL, GitHub repo, or resume update).")
        verif_status = True
        status = "Verified"
    else:
        verif_status = False

    if not _should_use_sqlite(db_path):
        with get_pg_cursor(commit=True) as cur:
            cur.execute(
                """
                UPDATE learning_progress
                SET learning_status = %s,
                    project_description = COALESCE(%s, project_description),
                    evidence_reference = COALESCE(%s, evidence_reference),
                    verification_status = %s,
                    updated_at = NOW()
                WHERE analysis_id = %s AND LOWER(skill_name) = LOWER(%s);
                """,
                (status, project_description, evidence_reference, verif_status, analysis_id, clean_skill),
            )
            if cur.rowcount == 0:
                cur.execute(
                    """
                    INSERT INTO learning_progress (
                        analysis_id, skill_name, learning_status, project_description,
                        evidence_reference, verification_status
                    ) VALUES (%s, %s, %s, %s, %s, %s);
                    """,
                    (analysis_id, clean_skill, status, project_description, evidence_reference, verif_status),
                )
            return True

    # SQLite fallback
    conn = get_db_connection(db_path)
    try:
        cur = conn.cursor()
        verif_int = 1 if verif_status else 0
        cur.execute(
            """
            UPDATE learning_progress
            SET learning_status = ?,
                project_description = COALESCE(?, project_description),
                evidence_reference = COALESCE(?, evidence_reference),
                verification_status = ?,
                updated_at = datetime('now')
            WHERE analysis_id = ? AND LOWER(skill_name) = LOWER(?);
            """,
            (status, project_description, evidence_reference, verif_int, analysis_id, clean_skill),
        )
        if cur.rowcount == 0:
            cur.execute(
                """
                INSERT INTO learning_progress (
                    analysis_id, skill_name, learning_status, project_description,
                    evidence_reference, verification_status
                ) VALUES (?, ?, ?, ?, ?, ?);
                """,
                (analysis_id, clean_skill, status, project_description, evidence_reference, verif_int),
            )
        conn.commit()
        return True
    finally:
        conn.close()


def delete_analysis(analysis_id: int, db_path: Optional[str] = None) -> bool:
    """Delete an analysis and cascade delete all its skill gaps and learning progress."""
    with _get_db_cursor(db_path=db_path, commit=True) as (cur, is_sqlite):
        cur.execute(
            _adapt_sql("DELETE FROM analyses WHERE id = %s;", is_sqlite),
            (analysis_id,),
        )
        return cur.rowcount > 0


# -----------------------------------------------------------------------------
# SQL Analytics Functions (Step 5C Migrated to PostgreSQL)
# -----------------------------------------------------------------------------

def get_analytics_summary(db_path: Optional[str] = None) -> Dict[str, Any]:
    """Retrieve aggregate statistics: total analyses count and average match score."""
    with _get_db_cursor(db_path=db_path, commit=False) as (cur, is_sqlite):
        avg_expr = "AVG(match_score)" if is_sqlite else "ROUND(AVG(match_score)::numeric, 1)"
        cur.execute(
            f"""
            SELECT
                COUNT(*) AS total,
                {avg_expr} AS avg_score
            FROM analyses;
            """
        )
        row = cur.fetchone()
        total = int(row["total"]) if row and row["total"] else 0
        if row and row["avg_score"] is not None:
            avg_score = round(float(row["avg_score"]), 1) if is_sqlite else float(row["avg_score"])
        else:
            avg_score = 0.0
        return {
            "total_analyses": total,
            "average_match_score": avg_score,
        }


def _query_skill_gap_frequencies(
    limit: int = 10,
    priority: Optional[str] = None,
    db_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Query missing skill gap frequencies, optionally filtered by priority."""
    with _get_db_cursor(db_path=db_path, commit=False) as (cur, is_sqlite):
        skill_expr = "skill_name" if is_sqlite else "MIN(skill_name)"
        where_clause = "WHERE priority = %s" if priority is not None else ""
        sql = f"""
            SELECT
                {skill_expr} AS skill_name,
                category,
                COUNT(*) AS frequency
            FROM skill_gaps
            {where_clause}
            GROUP BY LOWER(skill_name), category
            ORDER BY frequency DESC, {skill_expr} ASC
            LIMIT %s;
        """
        params = (priority, limit) if priority is not None else (limit,)
        cur.execute(_adapt_sql(sql, is_sqlite), params)
        rows = cur.fetchall()
        return [
            {
                "skill_name": r["skill_name"],
                "category": r["category"],
                "frequency": int(r["frequency"]),
            }
            for r in rows
        ]


def get_most_frequently_missing_skills(limit: int = 10, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Query the most frequently missing skills across all analyzed candidates."""
    return _query_skill_gap_frequencies(limit=limit, priority=None, db_path=db_path)


def get_high_priority_skill_gaps(limit: int = 10, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Query the most common High Priority (mandatory) skill gaps."""
    return _query_skill_gap_frequencies(limit=limit, priority="High", db_path=db_path)


def get_recent_candidate_analyses(limit: int = 5, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Retrieve the most recent candidate analyses with metadata."""
    sql = """
        SELECT id, candidate_name, resume_name, job_title, match_score, created_at
        FROM analyses
        ORDER BY created_at DESC, id DESC
        LIMIT %s;
    """
    with _get_db_cursor(db_path=db_path, commit=False) as (cur, is_sqlite):
        cur.execute(_adapt_sql(sql, is_sqlite), (limit,))
        rows = cur.fetchall()
        return [
            {
                "id": r["id"],
                "candidate_name": r["candidate_name"],
                "resume_name": r["resume_name"],
                "job_title": r["job_title"],
                "match_score": r["match_score"],
                "created_at": _format_timestamp(r["created_at"]),
            }
            for r in rows
        ]


def get_active_jobs_summary(db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Query active job titles with candidate counts and average match scores."""
    with _get_db_cursor(db_path=db_path, commit=False) as (cur, is_sqlite):
        avg_expr = "ROUND(AVG(match_score), 1)" if is_sqlite else "ROUND(AVG(match_score)::numeric, 1)"
        cur.execute(
            f"""
            SELECT
                job_title,
                COUNT(*) AS candidate_count,
                {avg_expr} AS avg_match_score,
                MAX(created_at) AS last_analyzed
            FROM analyses
            GROUP BY job_title
            ORDER BY candidate_count DESC, job_title ASC;
            """
        )
        rows = cur.fetchall()
        return [
            {
                "job_title": r["job_title"],
                "candidate_count": int(r["candidate_count"]),
                "avg_match_score": (
                    float(r["avg_match_score"])
                    if r["avg_match_score"] is not None
                    else 0.0
                ),
                "last_analyzed": _format_timestamp(r["last_analyzed"]),
            }
            for r in rows
        ]


def get_pipeline_summary(db_path: Optional[str] = None) -> Dict[str, Any]:
    """Calculate candidate counts across recruitment pipeline stages based on match scores."""
    params = (
        PIPELINE_SHORTLIST_MIN,
        PIPELINE_REVIEW_MIN,
        PIPELINE_SHORTLIST_MIN,
        PIPELINE_POTENTIAL_MIN,
        PIPELINE_REVIEW_MIN,
        PIPELINE_POTENTIAL_MIN,
    )
    sql = """
        SELECT
            COUNT(*) AS total_candidates,
            SUM(CASE WHEN match_score >= %s THEN 1 ELSE 0 END) AS shortlisted,
            SUM(CASE WHEN match_score >= %s AND match_score < %s THEN 1 ELSE 0 END) AS interview,
            SUM(CASE WHEN match_score >= %s AND match_score < %s THEN 1 ELSE 0 END) AS potential,
            SUM(CASE WHEN match_score < %s THEN 1 ELSE 0 END) AS below_threshold
        FROM analyses;
    """
    with _get_db_cursor(db_path=db_path, commit=False) as (cur, is_sqlite):
        cur.execute(_adapt_sql(sql, is_sqlite), params)
        row = cur.fetchone()
    if not row or row["total_candidates"] is None or row["total_candidates"] == 0:
        return {
            "total_candidates": 0,
            "shortlisted": 0,
            "interview": 0,
            "potential": 0,
            "below_threshold": 0,
        }
    return {
        "total_candidates": int(row["total_candidates"] or 0),
        "shortlisted": int(row["shortlisted"] or 0),
        "interview": int(row["interview"] or 0),
        "potential": int(row["potential"] or 0),
        "below_threshold": int(row["below_threshold"] or 0),
    }


def get_latest_analysis(db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Retrieve the single most recent analysis with full details."""
    with _get_db_cursor(db_path=db_path, commit=False) as (cur, is_sqlite):
        cur.execute("SELECT id FROM analyses ORDER BY created_at DESC, id DESC LIMIT 1;")
        row = cur.fetchone()
    if not row:
        return None
    return get_analysis(row["id"], db_path=db_path)
