"""
TokenGate Tier 3 — SQLite Database Layer (backend/database.py).

Responsibilities:
    1. Resolve the database file path from the environment (with a safe default).
    2. Auto-create the `data/` directory if it does not exist yet.
    3. Open SQLite connections with WAL (Write-Ahead Logging) mode, foreign keys,
       a busy timeout, and dict-like row access (`sqlite3.Row`).
    4. Idempotently initialize the database schema (`CREATE TABLE IF NOT EXISTS ...`)
       so the app starts cleanly whether the database is brand new or already exists.

Why SQLite + WAL?
    - Zero external database server to install or run for a hackathon demo.
    - WAL mode lets multiple reads happen concurrently with a write, avoiding
      most "database is locked" errors during bursty API traffic.
    - In production at high scale, you would typically move the database to
      PostgreSQL and the rate-limit counters to Redis.
"""

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Generator

# Resolve the project root directory (the parent folder of `backend/`).
# Using Path(__file__) guarantees the default DB path works regardless of
# which working directory you run `uvicorn` or `pytest` from.
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "tokengate.db"


def get_db_path() -> Path:
    """
    Return the active SQLite database path as a `Path` object.

    Reads `TOKENGATE_DB_PATH` from the environment on every call (instead of
    only at import time) so automated tests can safely redirect the database
    to a temporary file without modifying production data.
    """
    # Resolve `TOKENGATE_DB_PATH` dynamically so tests/env overrides work without reloading.
    env_path = os.getenv("TOKENGATE_DB_PATH", "").strip()
    if not env_path:
        # No override set -> use `<project_root>/data/tokengate.db`.
        return DEFAULT_DB_PATH

    path = Path(env_path)
    # If the user supplied a relative path (e.g. "data/tokengate.db"),
    # anchor it to the project root for predictable behavior.
    return path if path.is_absolute() else PROJECT_ROOT / path


def get_connection() -> sqlite3.Connection:
    """
    Create and configure a new SQLite connection.

    Note: The caller is responsible for committing/rolling back and closing
    the connection. For most code, prefer the `db_session()` context manager
    below so connections are always closed cleanly even if an error occurs.
    """
    db_path = get_db_path()

    # Ensure the parent folder (e.g. `data/`) exists before SQLite tries to
    # create or open the database file.
    db_path.parent.mkdir(parents=True, exist_ok=True)

    # `check_same_thread=False` is required because FastAPI may handle requests
    # across worker threads. We still use a fresh connection per operation.
    conn = sqlite3.connect(str(db_path), timeout=5.0, check_same_thread=False)

    # Return rows as sqlite3.Row objects so we can access columns by name
    # (e.g. row["api_key"]) instead of fragile integer indexes (row[2]).
    conn.row_factory = sqlite3.Row

    # Enable Write-Ahead Logging (WAL) mode for better concurrency.
    # Instead of overwriting the main DB file in-place, writes append to a
    # separate `-wal` file so readers do not block writers and vice versa.
    conn.execute("PRAGMA journal_mode=WAL;")

    # SQLite disables foreign-key enforcement by default on every connection!
    # Turning it ON guarantees `ON DELETE CASCADE` deletes a tenant's logs
    # automatically when that tenant is removed.
    conn.execute("PRAGMA foreign_keys=ON;")

    # Wait up to 5 seconds if another writer briefly holds the lock instead of
    # immediately raising `sqlite3.OperationalError: database is locked`.
    conn.execute("PRAGMA busy_timeout=5000;")

    return conn


@contextmanager
def db_session() -> Generator[sqlite3.Connection, None, None]:
    """
    Context manager that yields a configured SQLite connection, commits on
    success, rolls back on exception, and always closes the connection.

    Example:
        with db_session() as conn:
            conn.execute("DELETE FROM prompt_cache")
    """
    conn = get_connection()
    try:
        # Hand the active connection to the `with db_session() as conn:` block
        yield conn
        # Persist all changes automatically if the block exits without error
        conn.commit()
    except Exception:
        # Revert partial writes on any error so the DB stays consistent
        conn.rollback()
        raise
    finally:
        # Always close the connection to prevent leaked SQLite file handles
        conn.close()


def init_db() -> None:
    """
    Idempotently create all TokenGate tables and supporting indexes.

    Safe to call on every application startup: `CREATE TABLE IF NOT EXISTS`
    and `CREATE INDEX IF NOT EXISTS` do nothing if the objects already exist.
    """
    with db_session() as conn:
        # 1. Tenants table: stores each client app/team member using the gateway,
        #    their unique API key, their per-day quota, and a kill switch.
        #    `is_active` uses INTEGER (1 = active, 0 = blocked) since SQLite has no bool type.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tenants (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                api_key TEXT UNIQUE NOT NULL,
                daily_limit INTEGER NOT NULL CHECK(daily_limit > 0),
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );
            """
        )

        # 2. Prompt cache table: maps SHA-256(f"{tenant_id}:{model}:{prompt}") to the saved
        #    successful response text so identical prompts return instantly.
        #    `prompt_hash` is the PK for O(1) lookups; `hit_count` tracks cache reuse.
        #    Deleting a tenant cascades and clears its cached entries automatically.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS prompt_cache (
                prompt_hash TEXT PRIMARY KEY,
                tenant_id INTEGER,
                model TEXT NOT NULL,
                prompt_text TEXT NOT NULL,
                response_text TEXT NOT NULL,
                hit_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE CASCADE
            );
            """
        )

        # Lightweight migration for existing databases created before `tenant_id`
        # was added to `prompt_cache`. Inspects column names via PRAGMA table_info
        # and only runs ALTER TABLE if the column is missing.
        cache_columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(prompt_cache);").fetchall()
        }
        if "tenant_id" not in cache_columns:
            conn.execute(
                """
                ALTER TABLE prompt_cache
                ADD COLUMN tenant_id INTEGER REFERENCES tenants(id) ON DELETE CASCADE;
                """
            )

        # 3. Request logs table: single source of truth for both observability
        #    AND the 86400-second (24-hour) sliding-window daily rate limiter.
        #    `created_at` is stored as a REAL Unix timestamp (seconds since epoch)
        #    so `WHERE created_at >= now - 86400` is simple, fast floating-point math.
        #    `cache_hit` is 0/1 (SQLite boolean); `error_message` is NULL on HTTP 200.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS request_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tenant_id INTEGER NOT NULL,
                prompt_hash TEXT,
                status_code INTEGER NOT NULL,
                cache_hit INTEGER NOT NULL DEFAULT 0,
                latency_ms REAL NOT NULL,
                est_tokens INTEGER NOT NULL DEFAULT 0,
                error_message TEXT,
                upstream_mode TEXT NOT NULL,
                created_at REAL NOT NULL,
                FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE CASCADE
            );
            """
        )

        # Composite index on (tenant_id, created_at) avoids full table scans during:
        # SELECT COUNT(*) FROM request_logs WHERE tenant_id = ? AND created_at >= ?
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_request_logs_tenant_created
            ON request_logs (tenant_id, created_at);
            """
        )


def check_db_connection() -> bool:
    """
    Lightweight connectivity check used by the `GET /health` endpoint.

    Returns True if SQLite responds to `SELECT 1`, False otherwise.
    """
    try:
        # `SELECT 1` is the cheapest query to verify SQLite is open and responsive
        with db_session() as conn:
            conn.execute("SELECT 1;")
        return True
    except sqlite3.Error:
        return False
