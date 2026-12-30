"""
TokenGate Tier 2 — FastAPI Application & Routes (backend/main.py).

Start locally (Mode A):
    uvicorn backend.main:app --reload --port 8000

Interactive OpenAPI / Swagger docs:
    http://localhost:8000/docs

Responsibilities:
    - Load environment variables from `.env` (never hardcode secrets).
    - Auto-initialize the SQLite database in WAL mode on startup.
    - Expose Tenant CRUD (`/api/tenants`), the LLM proxy (`/v1/generate`),
      Cache management (`/api/cache`), Observability metrics (`/api/metrics`),
      and a container health check (`/health`).
"""

import json
import sqlite3
import time
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.database import check_db_connection, db_session, init_db
from backend.gateway import (
    RATE_LIMIT_WINDOW_SECONDS,
    UpstreamError,
    authenticate_tenant,
    call_upstream_with_retry,
    check_rate_limit,
    compute_prompt_hash,
    compute_proxy_hash,
    estimate_tokens,
    forward_proxy_with_retry,
    generate_api_key,
    get_cached_response,
    log_request,
    mask_api_key,
    save_cached_response,
    utc_now_iso,
)
from backend.schemas import (
    CacheEntryResponse,
    GenerateRequest,
    GenerateResponse,
    HealthResponse,
    MetricsResponse,
    ProxyRequest,
    ProxyResponse,
    RequestLogEntry,
    TenantCreate,
    TenantCreateResponse,
    TenantStatsResponse,
    TenantUpdate,
)

# Load `.env` variables (e.g. GEMINI_API_KEY) if a `.env` file is present.
# Does not overwrite variables already set in the container/shell environment.
load_dotenv()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """
    FastAPI lifespan hook that runs once when the server starts up.

    Ensures the SQLite database file, WAL mode, and all tables exist before
    accepting the first HTTP request.
    """
    init_db()
    # Control returns to FastAPI here while the server handles requests.
    yield


app = FastAPI(
    title="TokenGate — LLM API Gateway & Observability API",
    description=(
        "Three-tier LLM gateway protecting shared API keys with per-tenant "
        "sliding-window rate limiting, SHA-256 prompt caching, bounded retries "
        "with exponential backoff, and SQLite observability logging."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

# Enable CORS so browser tools / Streamlit / curl work smoothly during local demos.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ==============================================================================
# Internal Helper: Build Tenant Stats Response
# ==============================================================================

def _build_tenant_stats(tenant_row: sqlite3.Row, conn: sqlite3.Connection) -> TenantStatsResponse:
    """Compute live 24 hour daily usage and aggregate counters for one tenant."""
    window_start = time.time() - RATE_LIMIT_WINDOW_SECONDS

    # Single query aggregates all tenant counters using conditional SUMs.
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
        masked_api_key=mask_api_key(tenant_row["api_key"]),
        daily_limit=tenant_row["daily_limit"],
        is_active=bool(tenant_row["is_active"]),
        created_at=tenant_row["created_at"],
        daily_used_86400s=int(stats["daily_used_86400s"]) if stats else 0,
        total_requests=int(stats["total_requests"]) if stats else 0,
        cache_hits=int(stats["cache_hits"]) if stats else 0,
        error_count=int(stats["error_count"]) if stats else 0,
    )


# ==============================================================================
# Health Check Endpoint
# ==============================================================================

@app.get("/health", response_model=HealthResponse, tags=["Health"])
def health_check() -> HealthResponse:
    """
    Lightweight readiness check used by Docker Compose health checks.
    Confirms both the FastAPI server and the SQLite database are responsive.
    """
    if not check_db_connection():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"status": "error", "database": "disconnected"},
        )
    return HealthResponse(status="ok", database="connected")


# ==============================================================================
# A. Tenant CRUD Endpoints
# ==============================================================================

@app.post(
    "/api/tenants",
    response_model=TenantCreateResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Tenants"],
)
def create_tenant(payload: TenantCreate) -> TenantCreateResponse:
    """
    Create a new tenant and auto-generate a unique `tg_<random>` API key.

    The FULL API key is returned ONLY in this 201 Created response.
    All subsequent GET endpoints return a masked version (e.g. `tg_a1b2...9x`).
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
    # SQLite raises IntegrityError when `name` violates the UNIQUE constraint.
    except sqlite3.IntegrityError:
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


@app.get("/api/tenants", response_model=List[TenantStatsResponse], tags=["Tenants"])
def list_tenants() -> List[TenantStatsResponse]:
    """List all tenants with masked API keys, live 86400s daily usage, and stats."""
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM tenants ORDER BY id ASC").fetchall()
        return [_build_tenant_stats(row, conn) for row in rows]


@app.get(
    "/api/tenants/{tenant_id}",
    response_model=TenantStatsResponse,
    tags=["Tenants"],
)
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


@app.patch(
    "/api/tenants/{tenant_id}",
    response_model=TenantStatsResponse,
    tags=["Tenants"],
)
def update_tenant(tenant_id: int, payload: TenantUpdate) -> TenantStatsResponse:
    """
    Partially update a tenant's `daily_limit` and/or `is_active` (kill switch).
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

        # Preserve any field omitted from the PATCH body (partial update).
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
        updated = conn.execute(
            "SELECT * FROM tenants WHERE id = ?",
            (tenant_id,),
        ).fetchone()
        return _build_tenant_stats(updated, conn)


@app.delete("/api/tenants/{tenant_id}", tags=["Tenants"])
def delete_tenant(tenant_id: int) -> Dict[str, Any]:
    """
    Delete/revoke a tenant.
    Because `PRAGMA foreign_keys=ON` is enabled, SQLite's `ON DELETE CASCADE`
    automatically removes all associated rows from `request_logs`.
    """
    with db_session() as conn:
        cursor = conn.execute("DELETE FROM tenants WHERE id = ?", (tenant_id,))
        if cursor.rowcount == 0:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Tenant id={tenant_id} not found.",
            )
    return {"deleted": True, "tenant_id": tenant_id}


# ==============================================================================
# B. Core Gateway Proxy Endpoint (POST /v1/generate)
# ==============================================================================

@app.post("/v1/generate", response_model=GenerateResponse, tags=["Gateway"])
async def generate(
    payload: GenerateRequest,
    response: Response,
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
):
    """
    Main LLM Gateway endpoint. Execution order strictly follows the spec:
      1. Auth Check (401 missing/invalid key, 403 inactive tenant)
      2. Rate Limit Check — 86400s Sliding Window Log (429 + Retry-After)
      3. Exact-Prompt Cache Check — SHA-256 (200 + X-Cache: HIT)
      4. Upstream Call with bounded retries & exponential backoff
      5. Cache Safety Rule — cache ONLY HTTP 200 with non-empty text
      6. Observability Logging — record every outcome in `request_logs`
    """
    # Record high-resolution start time to report accurate `latency_ms` on every path.
    start_time = time.perf_counter()

    # --- Step 1: Authentication & Kill Switch ---
    tenant = authenticate_tenant(x_api_key)
    if tenant is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid X-API-Key header.",
        )

    # Kill switch: valid key, but admin disabled this tenant via PATCH is_active=False.
    if not tenant["is_active"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Tenant '{tenant['name']}' is deactivated.",
        )

    tenant_id = int(tenant["id"])
    daily_limit = int(tenant["daily_limit"])
    # Scoped per tenant + model + prompt so cache entries never leak across tenants.
    prompt_hash = compute_prompt_hash(tenant_id, payload.model, payload.prompt)

    # --- Step 2: Per-Tenant Rate Limit Check (Sliding Window Log) ---
    allowed, current_count, retry_after = check_rate_limit(tenant_id, daily_limit)
    if not allowed:
        latency_ms = (time.perf_counter() - start_time) * 1000.0
        err_msg = (
            f"Rate limit exceeded ({current_count}/{daily_limit} requests in the "
            f"last 86400s). Retry after {retry_after}s."
        )
        log_request(
            tenant_id=tenant_id,
            prompt_hash=prompt_hash,
            status_code=429,
            cache_hit=False,
            latency_ms=latency_ms,
            est_tokens=0,
            error_message=err_msg,
            upstream_mode=payload.upstream_mode,
        )
        # Return 429 with standard `Retry-After` header and `X-Cache: BYPASS`.
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(retry_after), "X-Cache": "BYPASS"},
            content={
                "detail": err_msg,
                "tenant": tenant["name"],
                "daily_limit": daily_limit,
                "daily_used_86400s": current_count,
                "retry_after_seconds": retry_after,
            },
        )

    # --- Step 3: Exact-Prompt SHA-256 Cache Check ---
    if not payload.bypass_cache:
        cached = get_cached_response(prompt_hash)
        if cached is not None:
            latency_ms = (time.perf_counter() - start_time) * 1000.0
            tokens = estimate_tokens(cached["response_text"])
            log_request(
                tenant_id=tenant_id,
                prompt_hash=prompt_hash,
                status_code=200,
                cache_hit=True,
                latency_ms=latency_ms,
                est_tokens=tokens,
                error_message=None,
                upstream_mode=payload.upstream_mode,
            )
            # Signal cache hit to clients/monitoring via the `X-Cache` response header.
            response.headers["X-Cache"] = "HIT"
            return GenerateResponse(
                response_text=cached["response_text"],
                model=cached["model"],
                prompt_hash=prompt_hash,
                cache_hit=True,
                latency_ms=round(latency_ms, 2),
                est_tokens=tokens,
                upstream_mode=payload.upstream_mode,
                retries_used=0,
            )

    # --- Step 4: Upstream Call (with Bounded Retries & Exponential Backoff) ---
    try:
        response_text, retries_used = await call_upstream_with_retry(
            prompt=payload.prompt,
            model=payload.model,
            upstream_mode=payload.upstream_mode,
        )
    except UpstreamError as exc:
        # Cache Safety Rule: NEVER write error payloads to `prompt_cache`!
        latency_ms = (time.perf_counter() - start_time) * 1000.0
        log_request(
            tenant_id=tenant_id,
            prompt_hash=prompt_hash,
            status_code=exc.status_code,
            cache_hit=False,
            latency_ms=latency_ms,
            est_tokens=0,
            error_message=exc.message,
            upstream_mode=payload.upstream_mode,
        )
        return JSONResponse(
            status_code=exc.status_code,
            headers={"X-Cache": "MISS"},
            content={
                "detail": exc.message,
                "upstream_mode": payload.upstream_mode,
                "retries_used": exc.retries_used,
                "cached": False,
            },
        )

    # --- Step 5: Cache Safety Rule (only cache 200 OK with non-empty text) ---
    save_cached_response(
        prompt_hash=prompt_hash,
        model=payload.model,
        prompt_text=payload.prompt,
        response_text=response_text,
        tenant_id=tenant_id,
    )

    # --- Step 6: Observability Logging & Return Response ---
    latency_ms = (time.perf_counter() - start_time) * 1000.0
    tokens = estimate_tokens(response_text)
    log_request(
        tenant_id=tenant_id,
        prompt_hash=prompt_hash,
        status_code=200,
        cache_hit=False,
        latency_ms=latency_ms,
        est_tokens=tokens,
        error_message=None,
        upstream_mode=payload.upstream_mode,
    )
    # Signal cache miss — response was fetched fresh from the upstream provider.
    response.headers["X-Cache"] = "MISS"
    return GenerateResponse(
        response_text=response_text,
        model=payload.model,
        prompt_hash=prompt_hash,
        cache_hit=False,
        latency_ms=round(latency_ms, 2),
        est_tokens=tokens,
        upstream_mode=payload.upstream_mode,
        retries_used=retries_used,
    )


# ==============================================================================
# B2. Generic HTTP Proxy Endpoint (POST /v1/proxy)
# ==============================================================================

@app.post("/v1/proxy", response_model=ProxyResponse, tags=["Gateway"])
async def proxy_request(
    payload: ProxyRequest,
    response: Response,
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
):
    """
    Generic HTTP proxy endpoint reusing tenant auth, rate limiting, caching,
    and observability logging. Only reads/writes cache when `use_cache=True`,
    `method == "GET"`, and the upstream returns HTTP 200 with non-empty text.
    """
    start_time = time.perf_counter()

    # --- Step 1: Authentication & Kill Switch ---
    tenant = authenticate_tenant(x_api_key)
    if tenant is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid X-API-Key header.",
        )

    if not tenant["is_active"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Tenant '{tenant['name']}' is deactivated.",
        )

    tenant_id = int(tenant["id"])
    daily_limit = int(tenant["daily_limit"])
    # Serialize body deterministically (sort_keys=True for JSON objects) so
    # logically identical payloads produce the same SHA-256 proxy cache key.
    body_str = (
        ""
        if payload.body is None
        else (
            json.dumps(payload.body, sort_keys=True)
            if isinstance(payload.body, (dict, list))
            else str(payload.body)
        )
    )
    proxy_hash = compute_proxy_hash(
        tenant_id,
        payload.method,
        payload.url,
        body_str,
        headers=payload.headers,
    )
    # Only idempotent GET requests opted into caching may read/write prompt_cache.
    cacheable_request = payload.use_cache and payload.method == "GET"

    # --- Step 2: Per-Tenant Rate Limit Check ---
    allowed, current_count, retry_after = check_rate_limit(tenant_id, daily_limit)
    if not allowed:
        latency_ms = (time.perf_counter() - start_time) * 1000.0
        err_msg = (
            f"Rate limit exceeded ({current_count}/{daily_limit} requests in the "
            f"last 86400s). Retry after {retry_after}s."
        )
        log_request(
            tenant_id=tenant_id,
            prompt_hash=proxy_hash,
            status_code=429,
            cache_hit=False,
            latency_ms=latency_ms,
            est_tokens=0,
            error_message=err_msg,
            upstream_mode="proxy",
        )
        # Return 429 with standard `Retry-After` header and `X-Cache: BYPASS`.
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(retry_after), "X-Cache": "BYPASS"},
            content={
                "detail": err_msg,
                "tenant": tenant["name"],
                "daily_limit": daily_limit,
                "daily_used_86400s": current_count,
                "retry_after_seconds": retry_after,
            },
        )

    # --- Step 3: Cache Check (GET + use_cache=True only) ---
    if cacheable_request:
        cached = get_cached_response(proxy_hash)
        if cached is not None:
            latency_ms = (time.perf_counter() - start_time) * 1000.0
            tokens = estimate_tokens(cached["response_text"])
            log_request(
                tenant_id=tenant_id,
                prompt_hash=proxy_hash,
                status_code=200,
                cache_hit=True,
                latency_ms=latency_ms,
                est_tokens=tokens,
                error_message=None,
                upstream_mode="proxy",
            )
            response.headers["X-Cache"] = "HIT"
            return ProxyResponse(
                status_code=200,
                response_body=cached["response_text"],
                cache_hit=True,
                latency_ms=round(latency_ms, 2),
                retries_used=0,
            )

    # --- Step 4: Forward Request with Retries ---
    status_code, response_body, retries_used, err_msg = await forward_proxy_with_retry(
        method=payload.method,
        url=payload.url,
        headers=payload.headers,
        body=payload.body,
    )

    # --- Step 5: Cache Write (only 200 GET with non-empty text and use_cache=True) ---
    if cacheable_request and status_code == 200 and response_body and response_body.strip():
        save_cached_response(
            prompt_hash=proxy_hash,
            model=f"proxy:{payload.method}",
            prompt_text=payload.url,
            response_text=response_body,
            tenant_id=tenant_id,
        )

    # --- Step 6: Observability Logging & Return Response ---
    latency_ms = (time.perf_counter() - start_time) * 1000.0
    tokens = estimate_tokens(response_body) if status_code == 200 else 0
    log_request(
        tenant_id=tenant_id,
        prompt_hash=proxy_hash,
        status_code=status_code,
        cache_hit=False,
        latency_ms=latency_ms,
        est_tokens=tokens,
        error_message=err_msg,
        upstream_mode="proxy",
    )
    # Report MISS when caching was eligible but missed; BYPASS when disabled or non-GET.
    response.headers["X-Cache"] = "MISS" if cacheable_request else "BYPASS"
    return ProxyResponse(
        status_code=status_code,
        response_body=response_body,
        cache_hit=False,
        latency_ms=round(latency_ms, 2),
        retries_used=retries_used,
    )


# ==============================================================================
# C. Cache & Observability Metrics Endpoints
# ==============================================================================

@app.get("/api/cache", response_model=List[CacheEntryResponse], tags=["Cache"])
def list_cache() -> List[CacheEntryResponse]:
    """List cached prompt entries (hash, model, hit count, timestamp)."""
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT prompt_hash, model, hit_count, created_at
            FROM prompt_cache
            ORDER BY hit_count DESC, created_at DESC
            """
        ).fetchall()
    return [CacheEntryResponse(**dict(row)) for row in rows]


@app.delete("/api/cache", tags=["Cache"])
def flush_cache() -> Dict[str, Any]:
    """Flush the entire prompt cache."""
    with db_session() as conn:
        cursor = conn.execute("DELETE FROM prompt_cache")
        removed = cursor.rowcount
    return {"flushed": True, "entries_removed": removed}


@app.delete("/api/cache/{prompt_hash}", tags=["Cache"])
def delete_cache_entry(prompt_hash: str) -> Dict[str, Any]:
    """Delete a single entry from `prompt_cache` by its SHA-256 hash."""
    with db_session() as conn:
        cursor = conn.execute(
            "DELETE FROM prompt_cache WHERE prompt_hash = ?",
            (prompt_hash,),
        )
        if cursor.rowcount == 0:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Cache entry '{prompt_hash}' not found.",
            )
    return {"deleted": True, "prompt_hash": prompt_hash}


@app.get("/api/metrics", response_model=MetricsResponse, tags=["Observability"])
def get_metrics(limit: int = 50) -> MetricsResponse:
    """
    Return aggregated observability KPIs and recent request logs.

    Query parameter `limit` caps the number of recent log rows returned
    (clamped between 1 and 500 for safe UI rendering).
    """
    # Clamp caller-supplied `limit` into [1, 500] to avoid unbounded DB reads.
    safe_limit = max(1, min(limit, 500))

    with db_session() as conn:
        # Compute overall KPI aggregates across all recorded requests.
        agg = conn.execute(
            """
            SELECT
                COUNT(*) AS total_requests,
                COALESCE(SUM(CASE WHEN cache_hit = 1 THEN 1 ELSE 0 END), 0) AS cache_hits,
                COALESCE(AVG(latency_ms), 0.0) AS avg_latency_ms,
                COALESCE(SUM(CASE WHEN status_code >= 400 THEN 1 ELSE 0 END), 0) AS error_count,
                COALESCE(SUM(CASE WHEN cache_hit = 1 THEN est_tokens ELSE 0 END), 0) AS est_tokens_saved
            FROM request_logs
            """
        ).fetchone()

        # Fetch newest logs joined with tenant name for human-readable display.
        log_rows = conn.execute(
            """
            SELECT
                l.id,
                l.tenant_id,
                t.name AS tenant_name,
                l.prompt_hash,
                l.status_code,
                l.cache_hit,
                l.latency_ms,
                l.est_tokens,
                l.error_message,
                l.upstream_mode,
                l.created_at
            FROM request_logs l
            LEFT JOIN tenants t ON l.tenant_id = t.id
            ORDER BY l.created_at DESC, l.id DESC
            LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()

    # Convert SQLite rows into clean Python scalars, guarding against divide-by-zero.
    total_requests = int(agg["total_requests"]) if agg else 0
    cache_hits = int(agg["cache_hits"]) if agg else 0
    cache_hit_ratio_pct = round((cache_hits / total_requests) * 100.0, 2) if total_requests > 0 else 0.0
    avg_latency_ms = round(float(agg["avg_latency_ms"]), 2) if agg else 0.0
    error_count = int(agg["error_count"]) if agg else 0
    est_tokens_saved = int(agg["est_tokens_saved"]) if agg else 0

    # Convert SQLite rows into Pydantic models; cache_hit is stored as 0/1 so cast to bool.
    recent_logs = [
        RequestLogEntry(
            id=row["id"],
            tenant_id=row["tenant_id"],
            tenant_name=row["tenant_name"],
            prompt_hash=row["prompt_hash"],
            status_code=row["status_code"],
            cache_hit=bool(row["cache_hit"]),
            latency_ms=float(row["latency_ms"]),
            est_tokens=int(row["est_tokens"]),
            error_message=row["error_message"],
            upstream_mode=row["upstream_mode"],
            created_at=float(row["created_at"]),
        )
        for row in log_rows
    ]

    return MetricsResponse(
        total_requests=total_requests,
        cache_hit_ratio_pct=cache_hit_ratio_pct,
        avg_latency_ms=avg_latency_ms,
        error_count=error_count,
        est_tokens_saved=est_tokens_saved,
        est_api_calls_saved=cache_hits,
        recent_logs=recent_logs,
    )
