"""
TokenGate Tenant Management Router (backend/services/tenants.py).

Full CRUD lifecycle for API tenants (client apps or team members):
    - POST   /api/tenants       -> register a tenant & return full API key ONCE
    - GET    /api/tenants       -> list all tenants (masked keys + live usage stats)
    - GET    /api/tenants/{id}  -> fetch one tenant's details and usage stats
    - PATCH  /api/tenants/{id}  -> update `daily_limit` and/or `is_active` kill switch
    - DELETE /api/tenants/{id}  -> revoke a tenant (cascades to logs & cache)
"""

import sqlite3
import time
from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException, status

from backend.db.database import db_session
from backend.gateway import (
    RATE_LIMIT_WINDOW_SECONDS,
    generate_api_key,
    mask_api_key,
    utc_now_iso,
)
from backend.db.schemas import (
    TenantCreate,
    TenantCreateResponse,
    TenantStatsResponse,
    TenantUpdate,
)

router = APIRouter(prefix="/api/tenants", tags=["Tenants"])


# ==============================================================================
# Internal Helpers
# ==============================================================================

def _build_tenant_stats(tenant_row: sqlite3.Row, conn: sqlite3.Connection) -> TenantStatsResponse:
    """
    Combine a raw `tenants` row with live usage counters from `request_logs`.

    Always masks `api_key` so list/get/update endpoints never expose secrets.
    """
    # Left edge of the rolling 24-hour (86400s) rate-limit window.
    window_start = time.time() - RATE_LIMIT_WINDOW_SECONDS

    # Compute both trailing-24h usage and lifetime totals in a single SQL query.
    # COALESCE converts SQL NULL (when a tenant has zero logs) into 0.
    stats = conn.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN created_at >= ? THEN 1 ELSE 0 END), 0) AS daily_used_86400s,
            COUNT(*) AS total_requests,
            COALESCE(SUM(CASE WHEN cache_hit = 1 THEN 1 ELSE 0 END), 0) AS cache_hits,
            COALESCE(SUM(CASE WHEN status_code >= 400 THEN 1 ELSE 0 END), 0) AS error_count
        FROM request_logs
        WHERE tenant_id = ?
        """,
        (window_start, tenant_row["id"]),
    ).fetchone()

    return TenantStatsResponse(
        id=tenant_row["id"],
        name=tenant_row["name"],
        # Security guardrail: never return the raw API key outside POST creation.
        masked_api_key=mask_api_key(tenant_row["api_key"]),
        daily_limit=tenant_row["daily_limit"],
        # Convert SQLite integer flag (0/1) back to a Python boolean.
        is_active=bool(tenant_row["is_active"]),
        created_at=tenant_row["created_at"],
        daily_used_86400s=int(stats["daily_used_86400s"]) if stats else 0,
        total_requests=int(stats["total_requests"]) if stats else 0,
        cache_hits=int(stats["cache_hits"]) if stats else 0,
        error_count=int(stats["error_count"]) if stats else 0,
    )


# ==============================================================================
# Tenant CRUD Endpoints
# ==============================================================================

@router.post(
    "",
    response_model=TenantCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_tenant(payload: TenantCreate) -> TenantCreateResponse:
    """
    Create a new tenant and auto-generate a unique `tg_<random>` API key.

    Important: The FULL unmasked `api_key` is returned ONLY in this 201 Created
    response. All subsequent GET/PATCH calls return a masked version.
    """
    api_key = generate_api_key()
    created_at = utc_now_iso()

    try:
        with db_session() as conn:
            cursor = conn.execute(
                """
                INSERT INTO tenants (name, api_key, daily_limit, is_active, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    payload.name,
                    api_key,
                    payload.daily_limit,
                    1 if payload.is_active else 0,
                    created_at,
                ),
            )
            tenant_id = cursor.lastrowid
    except sqlite3.IntegrityError:
        # Raised when the UNIQUE constraint on `tenants.name` (or `api_key`) fails.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Tenant with name '{payload.name}' already exists.",
        )

    return TenantCreateResponse(
        id=int(tenant_id),
        name=payload.name,
        api_key=api_key,
        daily_limit=payload.daily_limit,
        is_active=payload.is_active,
        created_at=created_at,
    )


@router.get("", response_model=List[TenantStatsResponse])
def list_tenants() -> List[TenantStatsResponse]:
    """List all tenants with masked API keys, live 86400s daily usage, and stats."""
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM tenants ORDER BY id ASC").fetchall()
        # Reuse the same DB connection across all stat lookups for consistency.
        return [_build_tenant_stats(row, conn) for row in rows]


@router.get("/{tenant_id}", response_model=TenantStatsResponse)
def get_tenant(tenant_id: int) -> TenantStatsResponse:
    """Retrieve a single tenant's details and usage stats (404 if not found)."""
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM tenants WHERE id = ?",
            (tenant_id,),
        ).fetchone()
        if not row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Tenant id={tenant_id} not found.",
            )
        return _build_tenant_stats(row, conn)


@router.patch("/{tenant_id}", response_model=TenantStatsResponse)
def update_tenant(tenant_id: int, payload: TenantUpdate) -> TenantStatsResponse:
    """
    Partially update a tenant's `daily_limit` and/or `is_active` (kill switch).

    Rejects empty payloads with 400 so accidental no-op PATCH calls fail loudly.
    """
    if payload.daily_limit is None and payload.is_active is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide at least one field to update: 'daily_limit' or 'is_active'.",
        )

    with db_session() as conn:
        existing = conn.execute(
            "SELECT * FROM tenants WHERE id = ?",
            (tenant_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Tenant id={tenant_id} not found.",
            )

        # Merge only the fields provided by the caller; keep existing values otherwise.
        new_daily = payload.daily_limit if payload.daily_limit is not None else existing["daily_limit"]
        new_active = (
            (1 if payload.is_active else 0)
            if payload.is_active is not None
            else existing["is_active"]
        )

        conn.execute(
            "UPDATE tenants SET daily_limit = ?, is_active = ? WHERE id = ?",
            (new_daily, new_active, tenant_id),
        )
        # Re-read the updated row so the response reflects exact persisted state.
        updated = conn.execute(
            "SELECT * FROM tenants WHERE id = ?",
            (tenant_id,),
        ).fetchone()
        return _build_tenant_stats(updated, conn)


@router.delete("/{tenant_id}")
def delete_tenant(tenant_id: int) -> Dict[str, Any]:
    """
    Delete/revoke a tenant and cascade-clean its associated records.

    Because `PRAGMA foreign_keys=ON` is set in `database.py`, deleting the tenant
    automatically deletes its rows from `request_logs` and `prompt_cache`.
    """
    with db_session() as conn:
        cursor = conn.execute("DELETE FROM tenants WHERE id = ?", (tenant_id,))
        if cursor.rowcount == 0:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Tenant id={tenant_id} not found.",
            )
    return {"deleted": True, "tenant_id": tenant_id}