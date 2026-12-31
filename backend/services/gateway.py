"""
TokenGate Gateway Traffic Router (backend/services/gateway.py).

Implements the two public proxy endpoints that sit in front of upstream APIs:
    - POST /v1/generate -> LLM gateway (Gemini REST API or safe mock modes)
    - POST /v1/proxy    -> generic HTTP proxy reusing the exact same guardrails

Both endpoints enforce the same 6-step pipeline (delegating core logic to
`backend/gateway.py`):
    1. Tenant authentication via `X-API-Key` header (401 on missing/unknown).
    2. Kill-switch check via `is_active` flag (403 if deactivated).
    3. Rolling 86400s sliding-window rate limit (429 + `Retry-After` header).
    4. Optional tenant-scoped SHA-256 cache lookup (200 + `X-Cache: HIT`).
    5. Resilient upstream call with bounded retries & exponential backoff.
    6. Safe caching (HTTP 200 + non-empty body only) & SQLite observability logging.
"""

import json
import time
from typing import Optional

import asyncio

from fastapi import APIRouter, Header, HTTPException, Response, status
from fastapi.responses import JSONResponse

from backend.security import SSRFBlockedError, validate_proxy_url

from backend.gateway import (
    UpstreamError,
    authenticate_tenant,
    call_upstream_with_retry,
    check_rate_limit,
    compute_prompt_hash,
    compute_proxy_hash,
    estimate_tokens,
    forward_proxy_with_retry,
    get_cached_response,
    log_request,
    save_cached_response,
)
from backend.db.schemas import (
    GenerateRequest,
    GenerateResponse,
    ProxyRequest,
    ProxyResponse,
)

router = APIRouter(prefix="/v1", tags=["Gateway"])


# ==============================================================================
# LLM Gateway Endpoint (POST /v1/generate)
# ==============================================================================

@router.post("/generate", response_model=GenerateResponse)
async def generate(
    payload: GenerateRequest,
    response: Response,
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
):
    """
    Main LLM Gateway endpoint:
    1. Auth Check (401/403)
    2. Rate Limit Check — 86400s Sliding Window Log (429 + Retry-After)
    3. Exact-Prompt Cache Check — SHA-256 (200 + X-Cache: HIT)
    4. Upstream Call with bounded retries & exponential backoff
    5. Cache Safety Rule — cache ONLY HTTP 200 with non-empty text
    6. Observability Logging — record every outcome in `request_logs`
    """
    # Use monotonic `perf_counter()` so latency measurement isn't affected by clock skew.
    start_time = time.perf_counter()

    # --- Step 1: Authenticate tenant by X-API-Key header ---
    tenant = authenticate_tenant(x_api_key)
    if tenant is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid X-API-Key header.",
        )

    # --- Step 2: Enforce kill switch (`is_active`) ---
    if not tenant["is_active"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Tenant '{tenant['name']}' is deactivated.",
        )

    tenant_id = int(tenant["id"])
    daily_limit = int(tenant["daily_limit"])
    # Include tenant_id + model + prompt so cache entries are isolated per tenant & model.
    prompt_hash = compute_prompt_hash(tenant_id, payload.model, payload.prompt)

    # --- Step 3: Enforce trailing 24-hour (86400s) sliding-window rate limit ---
    allowed, current_count, retry_after = check_rate_limit(tenant_id, daily_limit)
    if not allowed:
        latency_ms = (time.perf_counter() - start_time) * 1000.0
        err_msg = (
            f"Rate limit exceeded ({current_count}/{daily_limit} requests in the "
            f"last 86400s). Retry after {retry_after}s."
        )
        # Log the 429 so dashboards show throttled traffic accurately.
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
        # Return JSONResponse directly to attach standard `Retry-After` & `X-Cache` headers.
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

    # --- Step 4: Check exact-prompt SHA-256 cache (unless caller bypassed it) ---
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

    # --- Step 5: Call upstream LLM (or mock simulator) with bounded retries ---
    try:
        response_text, retries_used = await call_upstream_with_retry(
            prompt=payload.prompt,
            model=payload.model,
            upstream_mode=payload.upstream_mode,
        )
    except UpstreamError as exc:
        # Cache Safety Rule: never cache failed upstream responses.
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

    # --- Step 6: Persist successful response to cache and log the request ---
    # We only reach this line on HTTP 200 with non-empty `response_text`.
    save_cached_response(
        prompt_hash=prompt_hash,
        model=payload.model,
        prompt_text=payload.prompt,
        response_text=response_text,
        tenant_id=tenant_id,
    )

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
# Generic HTTP Proxy Endpoint (POST /v1/proxy)
# ==============================================================================

@router.post("/proxy", response_model=ProxyResponse)
async def proxy_request(
    payload: ProxyRequest,
    response: Response,
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
):
    """
    Generic HTTP proxy endpoint reusing auth, rate limiting, caching, and logging.

    Caching is intentionally restricted to `GET` requests with `use_cache=True`
    so mutating methods (POST/PUT/PATCH/DELETE) always hit the upstream target.
    """
    start_time = time.perf_counter()

    # --- Step 1: Authenticate tenant by X-API-Key header ---
    tenant = authenticate_tenant(x_api_key)
    if tenant is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid X-API-Key header.",
        )

    # --- Step 2: Enforce kill switch (`is_active`) ---
    if not tenant["is_active"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Tenant '{tenant['name']}' is deactivated.",
        )

    tenant_id = int(tenant["id"])
    daily_limit = int(tenant["daily_limit"])
    # Canonicalize JSON bodies with `sort_keys=True` so key ordering doesn't bust hashes.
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
    # Safety rule: only GET requests are eligible for read/write caching.
    cacheable_request = payload.use_cache and payload.method == "GET"

    # --- Step 3: Enforce trailing 24-hour (86400s) sliding-window rate limit ---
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
    # --- SSRF Validation (scheme, allowlist, public-IP check) ---
    try:
        target = await asyncio.to_thread(validate_proxy_url, payload.url)
    except SSRFBlockedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        )
    # --- Step 4: Check cache (only when `use_cache=True` and method is GET) ---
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

    # --- Step 5: Forward request upstream with bounded retries & backoff ---
    status_code, response_body, retries_used, err_msg = await forward_proxy_with_retry(
        method=payload.method,
        url=payload.url,
        headers=payload.headers,
        body=payload.body,
        target=target,
    )

    # --- Step 6: Cache only HTTP 200 non-empty GET responses, then log outcome ---
    if cacheable_request and status_code == 200 and response_body and response_body.strip():
        save_cached_response(
            prompt_hash=proxy_hash,
            model=f"proxy:{payload.method}",
            prompt_text=payload.url,
            response_text=response_body,
            tenant_id=tenant_id,
        )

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
    # Use "MISS" when caching was attempted, or "BYPASS" for uncacheable requests.
    response.headers["X-Cache"] = "MISS" if cacheable_request else "BYPASS"
    return ProxyResponse(
        status_code=status_code,
        response_body=response_body,
        cache_hit=False,
        latency_ms=round(latency_ms, 2),
        retries_used=retries_used,
    )