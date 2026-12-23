"""Tests for Step 5A: PostgreSQL Connection Management and Pooling.

Tests:
1. Missing DATABASE_URL handling with clean, safe error messages.
2. Credential masking utility to prevent password leaks.
3. Thread-safe connection pool initialization.
4. Cursor creation using RealDictCursor and dictionary-like column access.
5. Successful transaction commit (using non-destructive temporary table).
6. Failed transaction rollback on exception.
7. Connection checkout and guaranteed return to the pool.
8. SSL encryption enforcement (TLS in transit).

All tests are strictly non-destructive and do not alter persistent tables.
"""

import os
import pytest
from psycopg2.extras import RealDictCursor, RealDictRow

from database.db import (
    DatabaseConnectionError,
    close_pg_pool,
    get_database_url,
    get_pg_connection,
    get_pg_cursor,
    get_pg_pool,
    mask_database_url,
)


@pytest.fixture(autouse=True)
def ensure_pool_cleanup():
    """Ensure connection pool is closed after tests to avoid connection leaks."""
    yield
    close_pg_pool()


# -----------------------------------------------------------------------------
# 1. Environment & Security Tests
# -----------------------------------------------------------------------------

def test_missing_database_url_handling(monkeypatch):
    """Verify missing or empty DATABASE_URL raises DatabaseConnectionError with safe message."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(DatabaseConnectionError) as exc_info:
        get_database_url()
    assert "DATABASE_URL environment variable is missing" in str(exc_info.value)


def test_empty_database_url_handling(monkeypatch):
    """Verify empty string DATABASE_URL raises DatabaseConnectionError."""
    monkeypatch.setenv("DATABASE_URL", "   ")
    with pytest.raises(DatabaseConnectionError) as exc_info:
        get_database_url()
    assert "DATABASE_URL environment variable is missing or empty" in str(exc_info.value)


def test_credential_masking():
    """Verify passwords are masked and never exposed in logs or errors."""
    sample_url = "postgresql://myuser:super_secret_password_123@aws-0.pooler.supabase.com:5432/mydb"
    masked = mask_database_url(sample_url)
    assert "super_secret_password_123" not in masked
    assert "myuser:****@aws-0.pooler.supabase.com:5432/mydb" in masked


# -----------------------------------------------------------------------------
# 2. Connection Pool & SSL Tests (Requires live Supabase network access)
# -----------------------------------------------------------------------------

def is_live_network_available() -> bool:
    """Check if network is reachable for live Supabase integration tests."""
    try:
        url = get_database_url()
        p = get_pg_pool(url)
        return p is not None and not p.closed
    except Exception:
        return False


@pytest.mark.skipif(
    not is_live_network_available(),
    reason="Live PostgreSQL network access unavailable in offline test environment.",
)
class TestPostgresConnectionManager:
    """Live integration tests for PostgreSQL connection pooling and transactions."""

    def test_pool_initialization(self):
        """Verify thread-safe pool initializes with correct min/max bounds."""
        pool = get_pg_pool(minconn=1, maxconn=5)
        assert pool is not None
        assert not pool.closed
        assert pool.minconn == 1
        assert pool.maxconn == 5

    def test_ssl_enforcement(self):
        """Verify connections to Supabase enforce SSL encryption."""
        with get_pg_connection() as conn:
            assert conn is not None
            assert conn.closed == 0
            assert getattr(conn.info, "ssl_in_use", False) is True

    def test_real_dict_cursor_column_access(self):
        """Verify cursor returns RealDictCursor with dictionary column name access."""
        with get_pg_cursor() as cur:
            assert isinstance(cur, RealDictCursor)
            cur.execute("SELECT 101 AS metric_id, 'Engineering' AS department_name;")
            row = cur.fetchone()
            assert row is not None
            assert row["metric_id"] == 101
            assert row["department_name"] == "Engineering"

    def test_successful_transaction_commit(self):
        """Verify transactions commit successfully using a temporary table."""
        with get_pg_connection() as conn:
            # 1. Create temporary table in this connection session
            with conn.cursor() as cur:
                cur.execute("CREATE TEMPORARY TABLE temp_test_commit (id serial, val text);")
                conn.commit()

            # 2. Insert record and commit
            with conn.cursor() as cur:
                cur.execute("INSERT INTO temp_test_commit (val) VALUES ('record_1');")
                conn.commit()

            # 3. Verify record was committed and is visible via RealDictCursor
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS total_count FROM temp_test_commit;")
                row = cur.fetchone()
                assert row is not None
                assert row["total_count"] == 1

    def test_failed_transaction_rollback(self):
        """Verify transaction rolls back on exception, discarding uncommitted writes."""
        with get_pg_connection() as conn:
            # 1. Create temporary table
            with conn.cursor() as cur:
                cur.execute("CREATE TEMPORARY TABLE temp_test_rollback (id serial, val text);")
                conn.commit()

            # 2. Simulate failed transaction inside try/except
            try:
                with conn.cursor() as cur:
                    cur.execute("INSERT INTO temp_test_rollback (val) VALUES ('failed_record');")
                    # Intentionally raise an exception before commit
                    raise RuntimeError("Simulated transaction failure")
            except RuntimeError:
                conn.rollback()

            # 3. Verify inserted record was rolled back
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS total_count FROM temp_test_rollback;")
                row = cur.fetchone()
                assert row is not None
                assert row["total_count"] == 0

    def test_connection_returned_to_pool(self):
        """Verify connections borrowed via context manager are returned to pool upon exit."""
        pool = get_pg_pool()
        initial_used = len(pool._used) if hasattr(pool, "_used") else 0

        with get_pg_connection() as conn:
            assert conn is not None
            assert conn.closed == 0
            if hasattr(pool, "_used"):
                # Connection is marked as checked out
                assert len(pool._used) == initial_used + 1

        # After exiting context manager, connection must be returned to pool
        if hasattr(pool, "_used"):
            assert len(pool._used) == initial_used
