"""
TokenGate Tier 2 — FastAPI Application Entrypoint (backend/main.py).

Wires together the FastAPI application, startup database initialization,
CORS middleware, and all modular route groups from `backend/services/`.

Start locally (Mode A):
    uvicorn backend.main:app --reload --port 8000

Interactive OpenAPI / Swagger docs:
    http://localhost:8000/docs
"""

from contextlib import asynccontextmanager

from backend.security import require_admin_token

from dotenv import load_dotenv
from fastapi import FastAPI, Depends
from fastapi.middleware.cors import CORSMiddleware

from backend.db.database import init_db
from backend.services import cache, gateway, health, metrics, tenants

# Load environment variables from `.env` (does not override existing Docker/OS env vars)
# so values like GEMINI_API_KEY and TOKENGATE_DB_PATH are available before routers run.
load_dotenv()


# ==============================================================================
# Application Lifecycle
# ==============================================================================

@asynccontextmanager
async def lifespan(_app: FastAPI):
    """
    FastAPI lifespan hook that runs startup/shutdown logic once per server process.

    Before `yield`: initializes the SQLite database file, enables WAL mode,
    and creates tables/indexes idempotently so every request handler can assume
    the schema exists.
    """
    init_db()
    yield
    # No shutdown cleanup needed — each DB call uses a short-lived `db_session()`.


# ==============================================================================
# FastAPI App Instance & Middleware
# ==============================================================================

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

# Enable permissive CORS so browser-based frontends (e.g., Streamlit, Vite, React)
# running on a different origin/port can call this API during local dev and demos.
# Note: in production, restrict `allow_origins` to your exact frontend domain(s).
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ==============================================================================
# Service Routers
# ==============================================================================

# Public health probe (no auth)
app.include_router(health.router)

# Tenant-authenticated gateway routes (X-API-Key)
app.include_router(gateway.router)

# Admin-protected routes (X-Admin-Token)
admin_deps = [Depends(require_admin_token)]
app.include_router(tenants.router, dependencies=admin_deps)
app.include_router(cache.router, dependencies=admin_deps)
app.include_router(metrics.router, dependencies=admin_deps)