"""
TokenGate Observability Metrics Router (backend/services/metrics.py).

Exposes `GET /api/metrics` to power the dashboard KPIs and recent-requests table.
All numbers are computed directly from the SQLite `request_logs` table so the
metrics always reflect live traffic, cache hits, and errors.
"""

from fastapi import APIRouter

from backend.db.database import db_session
from backend.db.schemas import MetricsResponse, RequestLogEntry

router = APIRouter(prefix="/api/metrics", tags=["Observability"])


@router.get("", response_model=MetricsResponse)
def get_metrics(limit: int = 50) -> MetricsResponse:
    """
    Return aggregated observability KPIs and the most recent request logs.

    Query params:
        limit: Maximum number of recent log rows to return (clamped to 1..500).
    """
    # Clamp `limit` defensively so callers cannot request 0 rows or dump millions.
    safe_limit = max(1, min(limit, 500))

    with db_session() as conn:
        # 1. Compute lifetime KPIs across all logged requests in a single scan.
        #    COALESCE guarantees 0 / 0.0 instead of NULL when `request_logs` is empty.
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

        # 2. Fetch the newest log entries, enriched with tenant name via LEFT JOIN.
        #    Ordering by (created_at DESC, id DESC) ensures deterministic tie-breaking
        #    if two requests share the same timestamp.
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

    # Safely unpack aggregate values and guard against division by zero on empty DBs.
    total_requests = int(agg["total_requests"]) if agg else 0
    cache_hits = int(agg["cache_hits"]) if agg else 0
    cache_hit_ratio_pct = (
        round((cache_hits / total_requests) * 100.0, 2) if total_requests > 0 else 0.0
    )
    avg_latency_ms = round(float(agg["avg_latency_ms"]), 2) if agg else 0.0
    error_count = int(agg["error_count"]) if agg else 0
    est_tokens_saved = int(agg["est_tokens_saved"]) if agg else 0

    # Convert SQLite rows (where `cache_hit` is 0/1) into typed Pydantic models.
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
        # Every cache hit avoided one outbound call to the upstream LLM/target.
        est_api_calls_saved=cache_hits,
        recent_logs=recent_logs,
    )