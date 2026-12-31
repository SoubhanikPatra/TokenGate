"""
TokenGate Route Modules Package (backend/services/).

Organizes FastAPI endpoints by domain, keeping `backend/main.py` focused on
app setup while business logic lives in `backend/gateway.py` and `backend/database.py`:

    - health.py   -> GET /health          (DB & server readiness probe)
    - tenants.py  -> /api/tenants/*       (tenant CRUD, API keys, quotas, kill switch)
    - gateway.py  -> /v1/generate, /proxy (auth, rate limiting, caching, retries, logging)
    - cache.py    -> /api/cache/*         (list, flush, and delete cached responses)
    - metrics.py  -> /api/metrics         (observability KPIs and recent request logs)
"""
