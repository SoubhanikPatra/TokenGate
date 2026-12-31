"""
TokenGate Health Check Router (backend/services/health.py).

Exposes `GET /health` for Docker Compose health checks, uptime monitors,
and load balancers to verify that both FastAPI and SQLite are healthy.
"""

from fastapi import APIRouter, HTTPException, status

from backend.db.database import check_db_connection
from backend.db.schemas import HealthResponse

router = APIRouter(tags=["Health"])


@router.get("/health", response_model=HealthResponse)
def health_check() -> HealthResponse:
    """
    Lightweight readiness check used by Docker Compose health checks.

    Confirms both the FastAPI server and the SQLite database are responsive:
      - Returns HTTP 200 with `{"status": "ok", "database": "connected"}` when healthy.
      - Returns HTTP 503 Service Unavailable if SQLite cannot answer `SELECT 1`.
    """
    # Run the cheapest possible SQLite probe (`SELECT 1`) to verify DB connectivity.
    if not check_db_connection():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"status": "error", "database": "disconnected"},
        )
    return HealthResponse(status="ok", database="connected")