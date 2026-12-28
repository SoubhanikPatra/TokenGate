"""
TokenGate Request & Response Schemas (backend/schemas.py).

Why Pydantic models?
    - Automatic input validation: FastAPI rejects bad payloads (e.g. `daily_limit=0`,
      blank names, or invalid `upstream_mode` values) with a clear HTTP 422 error
      before our route handler even runs.
    - Self-documenting API: These models automatically power the interactive
      Swagger/OpenAPI docs at `/docs`.
    - Strict response shaping: Helps guarantee we never accidentally leak a
      full tenant API key in list/stats endpoints (only masked keys are returned).
"""

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field, field_validator

# Allowed values for `upstream_mode` in POST /v1/generate.
# Using Literal lets FastAPI reject typos automatically with 422 Unprocessable Entity.
UpstreamMode = Literal["mock_normal", "live_gemini", "mock_429", "mock_500"]


# ==============================================================================
# Tenant CRUD Schemas
# ==============================================================================

class TenantCreate(BaseModel):
    """Payload for POST /api/tenants to register a new tenant."""

    name: str = Field(
        ...,
        min_length=1,
        max_length=100,
        description="Unique human-readable name for the client app or team member.",
        examples=["team-alpha"],
    )
    daily_limit: int = Field(
        ...,
        gt=0,
        le=10000,
        description="Maximum requests allowed per rolling 86400-second (24-hour) window (must be > 0).",
        examples=[5],
    )
    is_active: bool = Field(
        default=True,
        description="Whether this tenant is allowed to call /v1/generate (kill switch).",
    )

    @field_validator("name")
    @classmethod
    def strip_and_validate_name(cls, value: str) -> str:
        """Trim surrounding whitespace and reject blank names like '   '."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Tenant name must not be empty or whitespace only.")
        return cleaned


class TenantUpdate(BaseModel):
    """
    Payload for PATCH /api/tenants/{id}.

    All fields are optional so callers can update just `daily_limit`, just the
    `is_active` kill switch, or both in a single request.
    """

    daily_limit: Optional[int] = Field(
        default=None,
        gt=0,
        le=10000,
        description="New per-minute request limit (must be > 0 if provided).",
    )
    is_active: Optional[bool] = Field(
        default=None,
        description="Set to false to temporarily block this tenant (403 Forbidden).",
    )


class TenantCreateResponse(BaseModel):
    """
    Returned ONCE by POST /api/tenants (201 Created).

    Includes the full unmasked `api_key` so the caller can copy and store it.
    Subsequent GET calls will only return a masked version.
    """

    id: int
    name: str
    api_key: str
    daily_limit: int
    is_active: bool
    created_at: str


class TenantStatsResponse(BaseModel):
    """
    Returned by GET /api/tenants, GET /api/tenants/{id}, and PATCH /api/tenants/{id}.

    Exposes a masked API key (e.g. `tg_a1b2...9x`) plus live usage stats computed
    from `request_logs`.
    """

    id: int
    name: str
    masked_api_key: str
    daily_limit: int
    is_active: bool
    created_at: str
    daily_used_86400s: int = 0
    total_requests: int = 0
    cache_hits: int = 0
    error_count: int = 0


# ==============================================================================
# Gateway Proxy Schemas (POST /v1/generate)
# ==============================================================================

class GenerateRequest(BaseModel):
    """Payload accepted by POST /v1/generate."""

    prompt: str = Field(
        ...,
        min_length=1,
        description="The prompt text to send to the LLM (or mock simulator).",
        examples=["Explain sliding window rate limiting in one sentence."],
    )
    model: str = Field(
        default="gemini-3.5-flash-lite",
        min_length=1,
        description="Target LLM model name. Included in the cache key hash.",
        examples=["gemini-3.5-flash-lite"],
    )
    bypass_cache: bool = Field(
        default=False,
        description="If true, skip reading from the SHA-256 cache and force an upstream call.",
    )
    upstream_mode: UpstreamMode = Field(
        default="mock_normal",
        description=(
            "Execution mode: 'mock_normal' for safe latency simulation, 'live_gemini' "
            "to call Google Gemini with GEMINI_API_KEY, or 'mock_429'/'mock_500' to "
            "simulate transient upstream failures for testing and live demos."
        ),
    )

    @field_validator("prompt", "model")
    @classmethod
    def strip_non_empty(cls, value: str) -> str:
        """Prevent whitespace-only prompts or model names."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be empty or whitespace only.")
        return cleaned


class GenerateResponse(BaseModel):
    """Standardized 200 OK response returned by POST /v1/generate."""

    response_text: str
    model: str
    prompt_hash: str
    cache_hit: bool
    latency_ms: float
    est_tokens: int
    upstream_mode: str
    retries_used: int = 0


# ==============================================================================
# Generic HTTP Proxy Schemas (POST /v1/proxy)
# ==============================================================================

ProxyMethod = Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]


class ProxyRequest(BaseModel):
    """Payload accepted by POST /v1/proxy."""

    method: ProxyMethod = Field(
        default="GET",
        description="HTTP method to forward to the upstream URL.",
        examples=["GET"],
    )
    url: str = Field(
        ...,
        min_length=1,
        description="Target upstream URL (http:// or https://).",
        examples=["https://api.example.com/v1/resource"],
    )
    headers: Optional[Dict[str, str]] = Field(
        default=None,
        description="Optional HTTP headers to forward to the upstream target.",
    )
    body: Optional[Any] = Field(
        default=None,
        description="Optional request body (JSON object, string, etc.) to forward.",
    )
    use_cache: bool = Field(
        default=False,
        description="If true, read/write cache only for HTTP 200 GET responses with non-empty text.",
    )

    @field_validator("method", mode="before")
    @classmethod
    def normalize_method(cls, value: Any) -> Any:
        """Strip whitespace and uppercase the HTTP method before Literal validation."""
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        """Ensure the upstream URL is non-empty and uses http or https."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("URL must not be empty or whitespace only.")
        if not (cleaned.startswith("http://") or cleaned.startswith("https://")):
            raise ValueError("URL must start with 'http://' or 'https://'.")
        return cleaned


class ProxyResponse(BaseModel):
    """Standardized response returned by POST /v1/proxy."""

    status_code: int
    response_body: str
    cache_hit: bool
    latency_ms: float
    retries_used: int = 0


# ==============================================================================
# Cache, Metrics & Health Schemas
# ==============================================================================

class CacheEntryResponse(BaseModel):
    """Summary of one cached prompt entry returned by GET /api/cache."""

    prompt_hash: str
    model: str
    hit_count: int
    created_at: str


class RequestLogEntry(BaseModel):
    """One row from `request_logs`, returned inside GET /api/metrics."""

    id: int
    tenant_id: int
    tenant_name: Optional[str] = None
    prompt_hash: Optional[str] = None
    status_code: int
    cache_hit: bool
    latency_ms: float
    est_tokens: int
    error_message: Optional[str] = None
    upstream_mode: str
    created_at: float


class MetricsResponse(BaseModel):
    """Aggregated observability KPIs returned by GET /api/metrics."""

    total_requests: int
    cache_hit_ratio_pct: float
    avg_latency_ms: float
    error_count: int
    est_tokens_saved: int
    est_api_calls_saved: int
    recent_logs: List[RequestLogEntry]


class HealthResponse(BaseModel):
    """Returned by GET /health for Docker Compose health checks and probes."""

    status: str
    database: str
