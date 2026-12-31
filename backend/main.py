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

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.database import init_db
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

# Mount each feature router from `backend/services/` to keep `main.py` minimal:
#   - health:  GET  /health          (readiness probe for Docker/load balancers)
#   - tenants: CRUD /api/tenants     (tenant registration, quotas, kill switch)
#   - gateway: POST /v1/generate     (LLM proxy) & POST /v1/proxy (generic HTTP proxy)
#   - cache:   GET/DELETE /api/cache (inspect, flush, or delete cached entries)
#   - metrics: GET  /api/metrics     (aggregated KPIs + recent request logs)
app.include_router(health.router)
app.include_router(tenants.router)
app.include_router(gateway.router)
app.include_router(cache.router)
app.include_router(metrics.router)