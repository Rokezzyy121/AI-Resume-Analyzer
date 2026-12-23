"""Supabase PostgreSQL Connection Verification Test.

Step 4B: Verifies connectivity to the Supabase PostgreSQL database using psycopg2.
Ensures:
- Safe reading of DATABASE_URL from .env
- SSL encryption enforcement (sslmode=require)
- Verification of SELECT version() and SELECT current_database()
- Guaranteed connection cleanup
- Zero exposure of credentials or passwords
"""

import os
import sys
from urllib.parse import urlparse
from typing import Dict, Any, Optional

from dotenv import load_dotenv
import psycopg2

# Ensure project root is in sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# Load environment configuration from .env
load_dotenv(os.path.join(PROJECT_ROOT, ".env"))


def get_cleaned_database_url() -> str:
    """Retrieve and clean DATABASE_URL from environment.
    
    Handles possible duplicate prefix like 'DATABASE_URL=postgresql://...'
    and surrounding quotes.
    """
    raw_url = os.environ.get("DATABASE_URL")
    if not raw_url:
        raise ValueError("DATABASE_URL environment variable is not defined in .env.")

    url = raw_url.strip()
    # Handle accidental duplicate variable name in .env
    if url.startswith("DATABASE_URL="):
        url = url[len("DATABASE_URL="):].strip()
    url = url.strip('"').strip("'")
    return url


def mask_database_url(url: str) -> str:
    """Mask the password and sensitive parts of a database URL."""
    try:
        import re
        # Safely mask the password between the last colon before @ and the @ symbol
        return re.sub(r':([^/@]+)@', ':****@', url)
    except Exception:
        return "postgresql://user:****@host:port/database"


def check_supabase_connection(db_url: Optional[str] = None) -> Dict[str, Any]:
    """Connect to Supabase PostgreSQL, test SSL, and query version and current database.
    
    Returns a dictionary containing test results and metadata without passwords.
    """
    url = db_url or get_cleaned_database_url()
    masked_url = mask_database_url(url)
    
    # Note if placeholder is still present
    has_placeholder = "[YOUR-DATABASE-PASSWORD]" in url

    conn = None
    cur = None
    try:
        # Require SSL encryption and set a reasonable connection timeout
        conn = psycopg2.connect(
            url,
            sslmode="require",
            connect_timeout=10,
        )
        
        # Verify SSL status from connection info
        ssl_in_use = bool(getattr(conn.info, "ssl_in_use", False))
        ssl_cipher = getattr(conn.info, "ssl_attribute", lambda attr: None)("cipher") if ssl_in_use else None
        ssl_protocol = getattr(conn.info, "ssl_attribute", lambda attr: None)("protocol") if ssl_in_use else None

        cur = conn.cursor()

        # 1. Query PostgreSQL version
        cur.execute("SELECT version();")
        version_row = cur.fetchone()
        version = version_row[0] if version_row else "Unknown"

        # 2. Query current database name
        cur.execute("SELECT current_database();")
        db_row = cur.fetchone()
        current_db = db_row[0] if db_row else "Unknown"

        # 3. Query current user
        cur.execute("SELECT current_user;")
        user_row = cur.fetchone()
        current_user = user_row[0] if user_row else "Unknown"

        return {
            "success": True,
            "masked_url": masked_url,
            "version": version,
            "current_database": current_db,
            "current_user": current_user,
            "ssl_verified": ssl_in_use,
            "ssl_cipher": ssl_cipher,
            "ssl_protocol": ssl_protocol,
            "error_type": None,
            "error_message": None,
        }

    except psycopg2.OperationalError as op_err:
        err_msg = str(op_err).strip()
        # Clean potential sensitive leaks from raw error string
        clean_err = err_msg.replace(url, masked_url)
        if has_placeholder:
            clean_err += " (Notice: The DATABASE_URL contains placeholder '[YOUR-DATABASE-PASSWORD]'. You must replace it with your actual Supabase database password in .env)"
        return {
            "success": False,
            "masked_url": masked_url,
            "error_type": "OperationalError",
            "error_message": clean_err,
            "version": None,
            "current_database": None,
            "ssl_verified": False,
        }
    except Exception as exc:
        err_msg = str(exc).strip().replace(url, masked_url)
        return {
            "success": False,
            "masked_url": masked_url,
            "error_type": type(exc).__name__,
            "error_message": err_msg,
            "version": None,
            "current_database": None,
            "ssl_verified": False,
        }
    finally:
        # Guarantee safe closure in all circumstances
        if cur:
            try:
                cur.close()
            except Exception:
                pass
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def test_supabase_connection():
    """Pytest test case for Supabase connection.
    
    If the database password placeholder has not yet been replaced with
    the user's real Supabase password or if running in an offline sandbox,
    gracefully skips with a descriptive diagnostic message so the existing
    offline SQLite test suite continues to pass reliably.
    """
    import pytest

    url = get_cleaned_database_url()
    if "[YOUR-DATABASE-PASSWORD]" in url:
        pytest.skip("Supabase DATABASE_URL in .env contains placeholder '[YOUR-DATABASE-PASSWORD]'. Replace with real password to run live integration test.")

    result = check_supabase_connection(url)
    if not result["success"]:
        err = result.get("error_message") or ""
        if "could not translate host name" in err or "Name or service not known" in err:
            pytest.skip(f"Live network access unavailable in current sandbox environment: {err}")

    assert result["success"] is True, f"Supabase connection failed: {result['error_message']}"
    assert result["current_database"] is not None
    assert result["ssl_verified"] is True


if __name__ == "__main__":
    print("=" * 60)
    print("AI RESUME ANALYZER - SUPABASE POSTGRESQL CONNECTION TEST")
    print("=" * 60)
    
    report = check_supabase_connection()
    print(f"Target Connection:   {report['masked_url']}")
    print(f"Connection Status:   {'SUCCESS' if report['success'] else 'FAILED'}")
    
    if report["success"]:
        print(f"PostgreSQL Version:  {report['version']}")
        print(f"Current Database:    {report['current_database']}")
        print(f"Current User:        {report['current_user']}")
        print(f"SSL Verified:        {report['ssl_verified']} (Protocol: {report.get('ssl_protocol')}, Cipher: {report.get('ssl_cipher')})")
        sys.exit(0)
    else:
        print(f"Error Type:          {report['error_type']}")
        print(f"Error Details:       {report['error_message']}")
        sys.exit(1)
