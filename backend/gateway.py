"""
TokenGate Gateway Engine (backend/gateway.py).

Core building blocks called by the FastAPI route modules in `backend/services/`:
    1. API key generation (`tg_<random>`) and masking (`tg_a1b2...9x`).
    2. Tenant authentication & kill-switch enforcement (401 / 403).
    3. Per-tenant 86400-second Sliding Window Log daily rate limiter (429 + Retry-After).
    4. Exact-prompt SHA-256 caching (instant cache hits + strict non-caching of errors).
    5. Resilient upstream caller (Google Gemini REST API or built-in mock simulator)
       with bounded retries and exponential backoff (0.5s, 1.0s).
    6. Centralized observability logging into `request_logs`.
"""

import asyncio
import hashlib
import json
import math
import os
import secrets
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple
import httpx
from backend.db.database import db_session
from backend.security import ValidatedProxyTarget
from dotenv import load_dotenv

load_dotenv()  # Reads .env into os.environ (does not override existing Docker/system env vars)

# ==============================================================================
# Gateway Constants
# ==============================================================================

# Rolling time window for per-tenant daily enforcement (86400 seconds / 24 hours).
RATE_LIMIT_WINDOW_SECONDS = 86400.0
# Timeout (in seconds) applied to outbound HTTP calls to Gemini and /v1/proxy targets.
UPSTREAM_TIMEOUT_SECONDS = float(os.getenv("UPSTREAM_TIMEOUT_SECONDS", "60.0"))

# Retry policy for transient upstream errors (429, 500, 502, 503, 504, timeouts).
# With MAX_RETRIES = 2, a failing request makes at most 3 total attempts:
#   Attempt 1 -> fail -> wait 0.5s
#   Attempt 2 -> fail -> wait 1.0s
#   Attempt 3 -> fail -> return clean error to caller (and DO NOT cache)
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
MAX_RETRIES = 2
BACKOFF_SECONDS = (0.5, 1.0)

# Google Gemini REST endpoint template.
GEMINI_API_URL_TEMPLATE = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)


# ==============================================================================
# Helper Functions (Keys, Hashing, Token Estimation)
# ==============================================================================

def generate_api_key() -> str:
    """
    Generate a cryptographically random tenant API key prefixed with `tg_`.

    Using `secrets.token_hex(12)` produces 24 hex characters (~96 bits of
    entropy), making keys practically impossible to guess while staying compact
    enough to read and paste during demos.
    """
    return f"tg_{secrets.token_hex(12)}"


def mask_api_key(api_key: str) -> str:
    """
    Mask a tenant API key for safe display in GET responses and dashboards.

    Example:
        "tg_a1b2c3d4e5f678901234569x" -> "tg_a1b2...9x"
    """
    # Keep prefix (`tg_` + 4 hex chars) and last 2 chars so operators can recognize
    # which key is which without revealing the secret middle bytes.
    if not api_key or len(api_key) <= 10:
        return "tg_***"
    return f"{api_key[:7]}...{api_key[-2:]}"


def compute_prompt_hash(tenant_id: int, model: str, prompt: str) -> str:
    """
    Compute the deterministic SHA-256 cache key for a `(tenant_id, model, prompt)` tuple.

    Including `tenant_id` scopes cache entries per tenant and prevents
    cross-tenant cache leakage. Including `model` guarantees that the same
    prompt sent to two different models never collides in the cache.
    """
    cache_input = f"{tenant_id}:{model}:{prompt}".encode("utf-8")
    return hashlib.sha256(cache_input).hexdigest()


def compute_proxy_hash(
    tenant_id: int,
    method: str,
    url: str,
    body_str: str,
    headers: Optional[Dict[str, str]] = None,
) -> str:
    """
    Compute the deterministic SHA-256 cache key for a proxied HTTP request.

    Scoping by `tenant_id` prevents cross-tenant cache leakage for /v1/proxy.
    Including normalized headers (lowercased, trimmed keys/values, sorted)
    ensures requests with different Authorization or other headers never share
    a cached response.
    """
    # Lowercase and trim header keys/values so "Authorization" and "authorization"
    # produce the exact same hash, then sort keys via json.dumps(sort_keys=True).
    normalized_headers = (
        {k.strip().lower(): v.strip() for k, v in headers.items()}
        if headers
        else {}
    )
    headers_str = json.dumps(normalized_headers, sort_keys=True)
    # Combine tenant scope + HTTP request fingerprint before hashing with SHA-256.
    cache_input = f"{tenant_id}:{method}:{url}:{headers_str}:{body_str}".encode("utf-8")
    return hashlib.sha256(cache_input).hexdigest()


def estimate_tokens(text: str) -> int:
    """
    Roughly estimate LLM token count using the standard ~4 characters/token rule.

    Why an estimate? Even mock responses and cached hits don't return real LLM
    usage metadata, so this gives a consistent baseline for "Tokens Saved".
    """
    if not text:
        return 0
    return max(1, round(len(text) / 4))


def utc_now_iso() -> str:
    """Return the current UTC time as an ISO-8601 string for database timestamps."""
    return datetime.now(timezone.utc).isoformat()


# ==============================================================================
# Observability Logging
# ==============================================================================

def log_request(
    tenant_id: int,
    status_code: int,
    latency_ms: float,
    upstream_mode: str,
    prompt_hash: Optional[str] = None,
    cache_hit: bool = False,
    est_tokens: int = 0,
    error_message: Optional[str] = None,
    created_at: Optional[float] = None,
) -> None:
    """
    Write a single row to `request_logs` (Tier 3 SQLite).

    This table serves two purposes at once:
      1. Powers the Observability dashboard metrics and recent request table.
      2. Acts as the timestamped log queried by the 86400s Sliding Window rate limiter.
    """
    ts = created_at if created_at is not None else time.time()
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO request_logs (
                tenant_id,
                prompt_hash,
                status_code,
                cache_hit,
                latency_ms,
                est_tokens,
                error_message,
                upstream_mode,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                tenant_id,
                prompt_hash,
                status_code,
                1 if cache_hit else 0,
                round(latency_ms, 2),
                est_tokens,
                error_message,
                upstream_mode,
                ts,
            ),
        )


# ==============================================================================
# Authentication & Rate Limiting
# ==============================================================================

def authenticate_tenant(api_key: Optional[str]) -> Optional[Dict[str, Any]]:
    """
    Look up a tenant by its exact `X-API-Key` value.

    Returns the tenant row as a dict if found, or None if missing/unknown.
    """
    # Empty/missing keys short-circuit without touching SQLite.
    if not api_key or not api_key.strip():
        return None

    # Exact match lookup against the UNIQUE `api_key` column.
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM tenants WHERE api_key = ?",
            (api_key.strip(),),
        ).fetchone()

    # Convert sqlite3.Row to a plain dict so callers don't depend on DB row objects.
    return dict(row) if row else None


def check_rate_limit(tenant_id: int, daily_limit: int) -> Tuple[bool, int, int]:
    """
    Enforce a per-tenant Requests Per Day (daily) limit.

    ARCHITECTURE NOTE:
    We are using a **Sliding Window Log** backed by SQLite for hackathon
    simplicity, zero extra infrastructure, and persistence across restarts.
    Every request writes a Unix timestamp to `request_logs`, and we count how
    many rows fall inside the trailing 86400-second (24-hour) window.

    At production scale, a **Token Bucket algorithm (typically backed by Redis
    or in-memory atomic counters)** is better because it uses O(1) memory per
    tenant, avoids counting log rows on every request, handles traffic bursts
    smoothly, and scales cleanly across multiple stateless API replicas.

    Returns:
        (allowed, current_count, retry_after_seconds)
        - allowed: True if the request may proceed, False if it must return 429.
        - current_count: Number of requests already logged in the last 86400 seconds.
        - retry_after_seconds: Whole seconds until the oldest in-window request expires.
    """
    # Compute the left edge of the trailing 24-hour (86400s) window.
    now = time.time()
    window_start = now - RATE_LIMIT_WINDOW_SECONDS

    # Fetch both the count of in-window requests and the oldest timestamp in one query.
    with db_session() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS cnt, MIN(created_at) AS oldest_ts
            FROM request_logs
            WHERE tenant_id = ? AND created_at >= ?
            """,
            (tenant_id, window_start),
        ).fetchone()

    current_count = int(row["cnt"]) if row and row["cnt"] is not None else 0
    oldest_ts = row["oldest_ts"] if row else None

    if current_count >= daily_limit:
        # Calculate how many seconds remain until the oldest request falls out
        # of the 86400-second window so well-behaved clients know when to retry.
        if oldest_ts is not None:
            wait_seconds = RATE_LIMIT_WINDOW_SECONDS - (now - float(oldest_ts))
            retry_after = max(1, math.ceil(wait_seconds))
        else:
            retry_after = 86400
        return False, current_count, retry_after

    # Under quota -> allow request (retry_after = 0).
    return True, current_count, 0


# ==============================================================================
# Exact-Prompt SHA-256 Cache
# ==============================================================================

def get_cached_response(prompt_hash: str) -> Optional[Dict[str, Any]]:
    """
    Look up a cached response by `prompt_hash`.

    If found, atomically increments `hit_count` and returns the entry dict.
    Returns None on a cache miss.
    """
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM prompt_cache WHERE prompt_hash = ?",
            (prompt_hash,),
        ).fetchone()
        if not row:
            return None

        # Increment hit_count inside the same DB session before returning the entry.
        conn.execute(
            "UPDATE prompt_cache SET hit_count = hit_count + 1 WHERE prompt_hash = ?",
            (prompt_hash,),
        )
        # Keep the returned dict consistent with the updated DB value.
        result = dict(row)
        result["hit_count"] += 1
        return result


def save_cached_response(
    prompt_hash: str,
    model: str,
    prompt_text: str,
    response_text: str,
    tenant_id: Optional[int] = None,
) -> None:
    """
    Store a successful upstream response in `prompt_cache`.

    Cache Safety Rule: callers MUST only invoke this when the upstream returned
    HTTP 200 AND `response_text` is non-empty. We double-check non-empty text
    here as an extra guardrail so errors can never pollute the cache.
    """
    # Guardrail: never cache empty or whitespace-only responses.
    if not response_text or not response_text.strip():
        return

    with db_session() as conn:
        # Upsert: insert a new cache entry, or refresh its value/timestamp if the hash
        # already exists (e.g. when a caller explicitly passed `bypass_cache=True`).
        conn.execute(
            """
            INSERT INTO prompt_cache (prompt_hash, tenant_id, model, prompt_text, response_text, hit_count, created_at)
            VALUES (?, ?, ?, ?, ?, 0, ?)
            ON CONFLICT(prompt_hash) DO UPDATE SET
                tenant_id = excluded.tenant_id,
                response_text = excluded.response_text,
                model = excluded.model,
                created_at = excluded.created_at
            """,
            (prompt_hash, tenant_id, model, prompt_text, response_text, utc_now_iso()),
        )


# ==============================================================================
# Resilient Upstream Engine (Gemini REST API + Safe Mock Simulator)
# ==============================================================================

class UpstreamError(Exception):
    """Raised when the upstream provider (or mock simulator) fails after retries."""

    def __init__(self, status_code: int, message: str, retries_used: int) -> None:
        # Carry the HTTP status, clean error message, and retry count back to the route.
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.retries_used = retries_used


async def _single_upstream_attempt(
    prompt: str,
    model: str,
    upstream_mode: str,
) -> Tuple[int, Optional[str], Optional[str]]:
    """
    Execute ONE attempt against either the built-in mock simulator or live Gemini.

    Returns:
        (http_status_code, response_text_or_none, error_message_or_none)
    """
    # --- Mode 1: Built-in safe mock for normal responses ---
    if upstream_mode == "mock_normal":
        # Brief sleep simulates real LLM latency so cache hits are visibly faster.
        await asyncio.sleep(0.12)
        # Keep snippet short so mock replies stay readable in UI tables/logs.
        snippet = prompt if len(prompt) <= 120 else prompt[:117] + "..."
        mock_text = (
            f"[TokenGate Mock | {model}] Processed prompt: \"{snippet}\". "
            "This simulated response lets you safely test per-tenant rate limiting, "
            "SHA-256 caching, and observability metrics without consuming live API quota."
        )
        return 200, mock_text, None

    # --- Mode 2: Built-in mock for transient 429 rate-limit failure ---
    if upstream_mode == "mock_429":
        await asyncio.sleep(0.05)
        return 429, None, "Simulated upstream HTTP 429: Rate limit exceeded."

    # --- Mode 3: Built-in mock for transient 500 server failure ---
    if upstream_mode == "mock_500":
        await asyncio.sleep(0.05)
        return 500, None, "Simulated upstream HTTP 500: Internal server error."

    # --- Mode 4: Real Google Gemini REST API call ---
    if upstream_mode == "live_gemini":
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if not api_key:
            # Non-retryable configuration error: tell the user cleanly.
            return 503, None, "GEMINI_API_KEY is not set in environment / .env file."

        # Build the Gemini REST URL and request body using the documented format.
        url = GEMINI_API_URL_TEMPLATE.format(model=model)
        payload = {
            "contents": [
                {
                    "parts": [{"text": prompt}],
                }
            ]
        }

        try:
            # Open an async HTTP client with the configured upstream timeout.
            async with httpx.AsyncClient(timeout=UPSTREAM_TIMEOUT_SECONDS) as client:
                response = await client.post(
                    url,
                    params={"key": api_key},
                    json=payload,
                )
        except httpx.TimeoutException:
            # Map client-side timeouts to HTTP 504 (Gateway Timeout) — retryable.
            return 504, None, f"Upstream Gemini request timed out after {UPSTREAM_TIMEOUT_SECONDS}s."
        except httpx.RequestError as exc:
            # Map DNS/connection failures to HTTP 502 (Bad Gateway) — retryable.
            return 502, None, f"Network error calling Gemini API: {exc}"

        if response.status_code != 200:
            # Extract a concise error message without dumping huge payloads.
            try:
                err_data = response.json()
                err_msg = err_data.get("error", {}).get("message", response.text[:200])
            except ValueError:
                err_msg = response.text[:200] or f"HTTP {response.status_code}"
            return response.status_code, None, f"Gemini API error ({response.status_code}): {err_msg}"

        # Parse the generated text from Gemini's standard JSON structure:
        # {"candidates": [{"content": {"parts": [{"text": "..."}]}}]}
        try:
            data = response.json()
            candidates = data.get("candidates") or []
            if not candidates:
                return 502, None, "Gemini returned HTTP 200 with no candidates."
            parts = candidates[0].get("content", {}).get("parts") or []
            # Join all text parts (Gemini may split output across multiple part objects).
            text = "".join(part.get("text", "") for part in parts).strip()
            if not text:
                return 502, None, "Gemini returned HTTP 200 with empty response text."
            return 200, text, None
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            return 502, None, f"Failed to parse Gemini response JSON: {exc}"

    # Fallback guard (Pydantic already validates upstream_mode).
    return 400, None, f"Unsupported upstream_mode: {upstream_mode}"


async def call_upstream_with_retry(
    prompt: str,
    model: str,
    upstream_mode: str,
) -> Tuple[str, int]:
    """
    Call the upstream LLM (or mock simulator) with bounded retries and backoff.

    Retry policy:
        - Only retry transient status codes: {429, 500, 502, 503, 504}.
        - Max 2 retries (3 attempts total).
        - Exponential backoff delays: 0.5s, then 1.0s.

    Special case: If `GEMINI_API_KEY` is missing in `live_gemini` mode, we fail
    immediately without wasting 1.5s retrying a configuration issue.

    Returns:
        (response_text, retries_used)

    Raises:
        UpstreamError if all attempts fail.
    """
    last_status = 500
    last_error = "Unknown upstream error."

    # Loop through initial try (attempt=0) plus up to MAX_RETRIES retries.
    for attempt in range(MAX_RETRIES + 1):
        status_code, text, err_msg = await _single_upstream_attempt(
            prompt=prompt,
            model=model,
            upstream_mode=upstream_mode,
        )

        # Success! Only accept HTTP 200 with non-empty text.
        if status_code == 200 and text:
            return text, attempt

        last_status = status_code
        last_error = err_msg or f"Upstream returned HTTP {status_code}."

        # Do not retry missing API key or client errors (4xx except 429).
        is_missing_key = (
            upstream_mode == "live_gemini" and "GEMINI_API_KEY is not set" in last_error
        )
        should_retry = (
            attempt < MAX_RETRIES
            and status_code in RETRYABLE_STATUS_CODES
            and not is_missing_key
        )

        if should_retry:
            # Wait 0.5s after attempt 0, 1.0s after attempt 1 before trying again.
            await asyncio.sleep(BACKOFF_SECONDS[attempt])
            continue

        # No more retries left: abort and surface a clean error.
        raise UpstreamError(
            status_code=last_status,
            message=last_error,
            retries_used=attempt,
        )

    # Defensive fallback (loop above always returns or raises).
    raise UpstreamError(
        status_code=last_status,
        message=last_error,
        retries_used=MAX_RETRIES,
    )


async def forward_proxy_with_retry(
    method: str,
    url: str,
    headers: Optional[Dict[str, str]] = None,
    body: Optional[Any] = None,
    target: Optional[ValidatedProxyTarget] = None
) -> Tuple[int, str, int, Optional[str]]:
    """
    Forward a generic HTTP request with bounded retries and exponential backoff.

    Uses the gateway's shared retry policy:
        - Timeout: UPSTREAM_TIMEOUT_SECONDS
        - Retryable status codes: RETRYABLE_STATUS_CODES (plus timeouts/network errors)
        - Max retries: MAX_RETRIES with delays from BACKOFF_SECONDS

    Returns:
        (status_code, response_body, retries_used, error_message)
    """
    last_status = 502
    last_body = ""
    last_error: Optional[str] = "Unknown upstream proxy error."

    # Build httpx kwargs dynamically so empty headers/body aren't sent unnecessarily.
    request_kwargs: Dict[str, Any] = {}
    if headers:
        request_kwargs["headers"] = headers
    if body is not None:
        # Send dicts/lists as JSON (sets Content-Type automatically); raw strings as content.
        if isinstance(body, (dict, list)):
            request_kwargs["json"] = body
        else:
            request_kwargs["content"] = str(body)

    # Attempt 0 is the initial call; attempts 1..MAX_RETRIES are retries after backoff.
    for attempt in range(MAX_RETRIES + 1):
        try:
            async with httpx.AsyncClient(timeout=UPSTREAM_TIMEOUT_SECONDS) as client:
                upstream_resp = await client.request(method, url, **request_kwargs)
            last_status = upstream_resp.status_code
            last_body = upstream_resp.text
            last_error = (
                None
                if last_status < 400
                else f"Upstream proxy returned HTTP {last_status}."
            )
        except httpx.TimeoutException:
            # Treat timeouts as 504 so they qualify for bounded retry below.
            last_status = 504
            last_body = ""
            last_error = f"Upstream proxy request timed out after {UPSTREAM_TIMEOUT_SECONDS}s."
        except httpx.RequestError as exc:
            # Treat connection/network failures as 502 so they qualify for bounded retry below.
            last_status = 502
            last_body = ""
            last_error = f"Network error calling upstream proxy target: {exc}"

        # Retry only transient status codes while retries remain.
        should_retry = attempt < MAX_RETRIES and last_status in RETRYABLE_STATUS_CODES
        if should_retry:
            await asyncio.sleep(BACKOFF_SECONDS[attempt])
            continue

        return last_status, last_body, attempt, last_error

    return last_status, last_body, MAX_RETRIES, last_error
