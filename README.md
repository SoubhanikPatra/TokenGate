# TokenGate — Multi-Tenant API Gateway & Observability Dashboard

**Three-Tier Full-Stack Application**

When multiple applications, scripts, or team members share a single rate-limited upstream API key (e.g., Google Gemini or any REST API), TokenGate prevents noisy-neighbor quota exhaustion, eliminates redundant latency/token waste via per-tenant SHA-256 caching, handles transient upstream failures (`429`/`5xx`/timeouts) safely without caching errors, and logs per-tenant observability metrics.

## Architecture

TokenGate uses a clean three-tier layout:

* **Tier 1 — Frontend (`frontend/`):** React + Vite dashboard (served behind Nginx in Docker Compose).
* **Tier 2 — Backend (`backend/`):** Modular FastAPI gateway & REST API.
  * `backend/main.py` — Slim FastAPI entrypoint (lifespan `init_db()`, CORS middleware, OpenAPI metadata, mounts routers with admin auth dependencies).
  * `backend/services/` — HTTP/route layer using FastAPI `APIRouter` modules (`health.py`, `tenants.py`, `gateway.py`, `cache.py`, `metrics.py`).
  * `backend/gateway.py` — Pure-Python core engine layer (API key auth, 24h sliding-window rate limiter, tenant-scoped SHA-256 caching, bounded retries with exponential backoff, mock modes, and request logging).
  * `backend/security.py` — Security guardrails (`require_admin_token` for `/api/*` admin routes and SSRF protection / DNS public-IP validation for `POST /v1/proxy`).
  * `backend/db/database.py` — SQLite WAL-mode connection manager, PRAGMAs, schema & index auto-initialization.
  * `backend/db/schemas.py` — Pydantic v2 request/response validation contracts.
* **Tier 3 — Database (`data/tokengate.db`):** Persistent local SQLite database running in WAL mode.

Every request to `/v1/generate` or `/v1/proxy` follows the same 6-step gateway pipeline:

```text
Auth (401/403) → 24h Rate Limit (429 + Retry-After) → Per-Tenant SHA-256 Cache (HIT)
  → Upstream Call with Bounded Retries → Safe Cache Save (200 non-empty only) → SQLite Logging
```

* **Interactive OpenAPI / Swagger UI:** `http://localhost:8000/docs`
* **ReDoc:** `http://localhost:8000/redoc`

![System Architecture](docs/system_architecture.png)

![Database Schema](docs/database_diagram.png)

## Key Features

* **Per-Tenant API Keys & Kill Switch:** Auto-generates `tg_...` keys (shown once on creation, masked everywhere else), enforces `401` on invalid/deleted keys and `403` on paused tenants.
* **24-Hour Sliding Window Rate Limiting:** Enforces per-tenant `daily_limit` over a rolling `86400s` window with `429 Too Many Requests` and accurate `Retry-After` headers. Both cache hits and upstream errors count toward usage.
* **Per-Tenant SHA-256 Caching:** Caches successful `200 OK` LLM responses (`X-Cache: MISS` → `HIT`) and cacheable `GET 200` proxy responses with header-aware hashing. Errors and non-GET requests are never cached.
* **Universal HTTP Proxy (`POST /v1/proxy`):** Forwards arbitrary HTTP methods, headers, and bodies through the same auth, rate-limiting, caching, retry, and observability pipeline, guarded by SSRF validation.
* **Admin Token Auth (`X-Admin-Token`):** Protects `/api/tenants`, `/api/cache`, and `/api/metrics` using constant-time comparison against `TOKENGATE_ADMIN_TOKEN`. Fails closed with `503 Service Unavailable` when unconfigured; `/health` remains public.
* **SSRF Protection:** Restricts `/v1/proxy` schemes to `http`/`https`, enforces optional `PROXY_ALLOWED_HOSTS` allowlists, resolves DNS, blocks private/loopback/link-local/metadata IPs, and pins the resolved public IP.
* **Bounded Retries & Mock Modes:** Exponential backoff for transient `429`/`5xx`/timeouts, plus built-in `mock_normal`, `mock_429`, and `mock_500` modes for safe demos without burning Gemini quota.
* **Observability Dashboard:** React + Vite + Nginx dashboard covering Tenant CRUD, Playground & Noisy Neighbor Load Test, HTTP Proxy presets, Metrics, and Cache management.

## Repository Structure

```text
.
├── backend/
│   ├── __init__.py
│   ├── main.py              # Slim FastAPI entrypoint (lifespan init_db, CORS, mounts routers)
│   ├── gateway.py           # Pure-Python core engine (auth, limiter, cache, retries, logging)
│   ├── security.py          # Admin token auth (X-Admin-Token) & SSRF protection (/v1/proxy)
│   ├── db/                  # Database & contract layer
│   │   ├── __init__.py
│   │   ├── database.py      # SQLite WAL mode, PRAGMAs, schema & indexes
│   │   └── schemas.py       # Pydantic v2 request/response contracts
│   ├── services/            # APIRouter HTTP/route layer
│   │   ├── __init__.py
│   │   ├── health.py        # GET /health (public)
│   │   ├── tenants.py       # /api/tenants CRUD (admin)
│   │   ├── gateway.py       # POST /v1/generate & POST /v1/proxy (tenant X-API-Key)
│   │   ├── cache.py         # /api/cache inspect, flush & delete (admin)
│   │   └── metrics.py       # GET /api/metrics KPIs & recent logs (admin)
│   ├── tests/
│   │   ├── test_api.py      # Automated pytest suite (TC-01 through TC-26, isolated temp SQLite DB)
│   │   └── TEST_CASES.md    # Test case documentation
│   ├── Dockerfile.backend   # python:3.12-slim backend container (port 8000)
│   └── .dockerignore
├── frontend/
│   ├── src/                 # React application source
│   │   ├── pages/           # Dashboard, Tenants, Playground, ProxyFields, LoadTest, Logs, Cache
│   │   ├── api.js           # Backend API client
│   │   ├── Settings.jsx     # Connection & auth settings
│   │   ├── ui.jsx           # Shared UI components
│   │   ├── Wave.jsx         # Background/visual component
│   │   ├── demo.js          # Demo helpers
│   │   ├── workspace.js     # Workspace state helpers
│   │   ├── style.css
│   │   └── main.jsx
│   ├── public/              # Static assets (gate.svg)
│   ├── index.html
│   ├── package.json
│   ├── vite.config.js       # Dev server & proxy config (port 5173 -> 8000)
│   ├── nginx.conf           # Production static serving & reverse proxy
│   ├── Dockerfile.frontend  # Frontend build + Nginx container
│   ├── .dockerignore
│   └── README.md            # React frontend usage & local development guide
├── docs/
│   ├── API_CONTRACT.md
│   ├── FRONTEND_INTEGRATION.md
│   ├── system_architecture.png
│   ├── database_diagram.png
│   ├── Test_case_status.png
│   └── TokenGate_Live_Demo_API_Testing_Runbook-v2.docx
├── data/                    # Auto-created SQLite volume (gitignored)
├── .env.example             # Safe environment template (no secrets committed)
├── .gitignore
├── requirements.txt
├── docker-compose.yml       # Orchestrated containers + tokengate-net + ./data volume
└── README.md
```

## Prerequisites & Environment Setup

1. **Clone the repository**

   ```bash
   git clone https://github.com/SoubhanikPatra/TokenGate.git
   cd TokenGate
   ```

2. **Create your local `.env` from the template** (never commit `.env`):

   ```bash
   cp .env.example .env
   ```

   Key environment variables (see [`.env.example`](.env.example)):

   | Variable | Default | Purpose |
   | :--- | :--- | :--- |
   | `GEMINI_API_KEY` | *(blank)* | Optional Google Gemini key (only needed for `upstream_mode: "live_gemini"`). |
   | `TOKENGATE_DB_PATH` | `data/tokengate.db` | SQLite file path (overridden to `/app/data/tokengate.db` in Compose and temp files in tests). |
   | `TOKENGATE_ADMIN_TOKEN` | *(required for `/api/*`)* | Secret token checked via `X-Admin-Token` on `/api/tenants`, `/api/cache`, and `/api/metrics`. Returns `503` if unset. |
   | `PROXY_ALLOWED_HOSTS` | *(blank — any public IP)* | Optional comma-separated hostname allowlist for `POST /v1/proxy` (SSRF guardrail). |
   | `UPSTREAM_TIMEOUT_SECONDS` | `60.0` | Timeout applied to upstream LLM/proxy calls. |

## Mode A: Direct Local Execution (No Docker)

Run the backend, database, and frontend directly on your local machine (WSL 2 / Linux / Windows).

> **Note when switching back from Docker:** Because containers may create files in `./data/` owned by `root`, run the following first if you previously ran Mode B:
>
> ```bash
> docker compose down && sudo chown -R $USER:$USER ./data/
> ```

### 1. Start the Backend (FastAPI + SQLite)

In **Terminal 1** (from the project root):

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn backend.main:app --reload --port 8000
```

* SQLite is auto-initialized at `./data/tokengate.db` with WAL mode enabled.
* Health check: `curl -s http://localhost:8000/health` → `{"status":"ok","database":"connected"}`

### 2. Start the Frontend

In **Terminal 2**:

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`. Vite proxies gateway requests to `http://127.0.0.1:8000` (configured in `frontend/vite.config.js`; override with `GATEWAY_URL`).

## Mode B: Dockerized Execution

Run TokenGate in containers orchestrated by Docker Compose on a shared bridge network (`tokengate-net`), with `./data:/app/data` bind-mounted so SQLite persists across restarts.

Active services in [`docker-compose.yml`](docker-compose.yml):

* **`backend`** (`tokengate-backend`, built from `backend/Dockerfile.backend`, port `8000:8000`, `TOKENGATE_DB_PATH=/app/data/tokengate.db`) — FastAPI gateway + `./data:/app/data` SQLite volume.
* **`frontend`** (built from `frontend/Dockerfile.frontend`, port `127.0.0.1:8080:80`) — React + Nginx dashboard (waits until `backend` healthcheck is healthy).

### 1. Build and Start Containers

```bash
docker compose up -d --build --wait
```

* **React Dashboard:** `http://localhost:8080`
* **API Docs (via Nginx or direct):** `http://localhost:8080/docs` / `http://localhost:8000/docs`

See the [frontend guide](frontend/README.md) for Gemini setup and the [integration notes](docs/FRONTEND_INTEGRATION.md) for Docker checks.

### 2. Verify & Inspect

```bash
docker ps                                      # Check running containers & health
docker network inspect tokengate_tokengate-net # Verify isolated bridge network
docker compose logs --tail=20 backend          # Inspect recent backend logs
```

### 3. Verify Persistence Across Restarts

1. Create a tenant via `POST /api/tenants` on `http://localhost:8000/docs` (or via the dashboard).
2. Restart the stack:

   ```bash
   docker compose restart
   ```

3. Call `GET /api/tenants` — the tenant persists via the `./data:/app/data` volume mount.

### 4. Stop Containers

```bash
docker compose down
```

## API Reference & Examples

Full specification: [`docs/API_CONTRACT.md`](docs/API_CONTRACT.md).

| Group | Method & Path | Auth | Description |
| :--- | :--- | :--- | :--- |
| **Health** | `GET /health` | None | Server & SQLite readiness probe |
| **Tenants** | `POST /api/tenants` | `X-Admin-Token` | Create tenant & return one-time `tg_...` key |
| **Tenants** | `GET /api/tenants` | `X-Admin-Token` | List tenants with masked keys & 24h usage |
| **Tenants** | `GET /api/tenants/{id}` | `X-Admin-Token` | Get single tenant details & stats |
| **Tenants** | `PATCH /api/tenants/{id}` | `X-Admin-Token` | Update `daily_limit` and/or `is_active` |
| **Tenants** | `DELETE /api/tenants/{id}` | `X-Admin-Token` | Delete tenant (cascades logs & cache) |
| **Gateway** | `POST /v1/generate` | `X-API-Key` | LLM proxy (`mock_normal`, `live_gemini`, `mock_429`, `mock_500`) |
| **Gateway** | `POST /v1/proxy` | `X-API-Key` | Generic HTTP proxy (SSRF-guarded; caches `GET 200` only when `use_cache: true`) |
| **Cache** | `GET /api/cache` | `X-Admin-Token` | List cached SHA-256 entries & hit counts |
| **Cache** | `DELETE /api/cache` | `X-Admin-Token` | Flush the entire cache |
| **Cache** | `DELETE /api/cache/{prompt_hash}` | `X-Admin-Token` | Delete a single cache entry |
| **Observability** | `GET /api/metrics?limit=50` | `X-Admin-Token` | Aggregate KPIs & recent logs (`limit` clamped 1–500) |

**Health check:**

```bash
curl -s http://localhost:8000/health
```

**1. Create a tenant (returns full `api_key` once):**

```bash
curl -s -X POST http://localhost:8000/api/tenants \
  -H "Content-Type: application/json" \
  -H "X-Admin-Token: <YOUR_ADMIN_TOKEN>" \
  -d '{
    "name": "team-alpha",
    "daily_limit": 5,
    "is_active": true
  }'
```

**2. Send a prompt via `/v1/generate` (replace `<YOUR_TG_KEY>` with the returned `api_key`):**

```bash
curl -i -X POST http://localhost:8000/v1/generate \
  -H "Content-Type: application/json" \
  -H "X-API-Key: <YOUR_TG_KEY>" \
  -d '{
    "prompt": "Summarize what an LLM proxy gateway does in one sentence.",
    "model": "gemini-3.5-flash-lite",
    "upstream_mode": "mock_normal",
    "bypass_cache": false
  }'
```

*(Send twice to see `X-Cache: MISS` → `X-Cache: HIT`. Exceeding `daily_limit` returns HTTP `429` with a `Retry-After` header.)*

**3. Forward any external API via `/v1/proxy`:**

```bash
curl -i -X POST http://localhost:8000/v1/proxy \
  -H "Content-Type: application/json" \
  -H "X-API-Key: <YOUR_TG_KEY>" \
  -d '{
    "method": "GET",
    "url": "https://jsonplaceholder.typicode.com/posts/1",
    "headers": null,
    "body": null,
    "use_cache": true
  }'
```

**4. Fetch observability metrics:**

```bash
curl -s http://localhost:8000/api/metrics \
  -H "X-Admin-Token: <YOUR_ADMIN_TOKEN>"
```

## Test Evidence

Automated test suite implemented in [`backend/tests/test_api.py`](backend/tests/test_api.py) using `pytest` and FastAPI `TestClient` against an isolated temporary SQLite database. Full details are documented in [`backend/tests/TEST_CASES.md`](backend/tests/TEST_CASES.md).

**Run command:**

```bash
python -m pytest backend/tests -v
```

*(Or `python -m pytest -v` from the project root.)*

**Suite Size:** **`26` test cases** (25 test functions, 26 parametrized executions; Python 3.14.4, pytest 9.2.0)

![Test Case Status](docs/Test_case_status.png)

| Group | ID | Test Case | Type | Status |
| :--- | :--- | :--- | :--- | :--- |
| **Tenant CRUD** | **TC-01** | `test_tc01_create_tenant_valid` — `POST /api/tenants` returns `201` with `tg_...` key | Positive | PASSED |
| **Tenant CRUD** | **TC-02** | `test_tc02_create_tenant_duplicate_or_invalid_rpm` — rejects duplicate (`400`) or invalid limit (`422`) | Negative | PASSED |
| **Tenant CRUD** | **TC-03** | `test_tc03_list_tenants_returns_masked_keys` — `GET /api/tenants` masks API keys | Positive | PASSED |
| **Tenant CRUD** | **TC-04** | `test_tc04_update_tenant_rpm_limit` — `PATCH /api/tenants/{id}` persists updated limit | Positive | PASSED |
| **Tenant CRUD** | **TC-05** | `test_tc05_delete_tenant_removes_from_db` — `DELETE /api/tenants/{id}` cascades log cleanup | Positive | PASSED |
| **Auth & Gateway** | **TC-06** | `test_tc06_generate_missing_or_invalid_api_key` — rejects missing/bad `X-API-Key` (`401`) | Negative | PASSED |
| **Auth & Gateway** | **TC-07** | `test_tc07_generate_deactivated_tenant_forbidden` — blocks inactive tenant (`403`) | Negative | PASSED |
| **Auth & Gateway** | **TC-08** | `test_tc08_identical_prompt_hits_cache` — same tenant gets `MISS` → `HIT`, faster latency | Positive | PASSED |
| **Auth & Gateway** | **TC-09** | `test_tc09_rate_limit_isolates_noisy_neighbor` — Tenant A gets `429` + `Retry-After`; Tenant B stays `200` | Negative | PASSED |
| **Error Safety** | **TC-10** | `test_tc10_upstream_errors_logged_and_not_cached[mock_500-500]` — `500` logged, not cached | Negative | PASSED |
| **Error Safety** | **TC-11** | `test_tc10_upstream_errors_logged_and_not_cached[mock_429-429]` — `429` logged, not cached | Negative | PASSED |
| **Cache Isolation** | **TC-12** | `test_tc12_cache_isolated_per_tenant` — Tenant B gets `MISS` on Tenant A's cached prompt | Security | PASSED |
| **Generic Proxy** | **TC-13** | `test_tc13_proxy_enforces_auth_and_rate_limit` — `/v1/proxy` enforces `401` and `429` + `Retry-After` | Negative | PASSED |
| **Generic Proxy** | **TC-14** | `test_tc14_proxy_caches_only_200_get_responses` — caches `GET 200` only; skips `POST 200` & `GET 500` | Safety | PASSED |
| **Generic Proxy** | **TC-15** | `test_tc15_proxy_cache_differentiates_by_headers` — different `Authorization` headers produce separate cache entries (`MISS`/`MISS`/`HIT`) | Security | PASSED |
| **Lifecycle** | **TC-16** | `test_tc16_deleted_tenant_key_returns_401_and_removes_cache` — deleted key returns `401`; cascades `prompt_cache` cleanup | Security | PASSED |
| **Lifecycle** | **TC-17** | `test_tc17_deactivate_and_reactivate_tenant` — `PATCH is_active`: `false` → `403`, then `true` → `200` | Positive | PASSED |
| **Quota Policy** | **TC-18** | `test_tc18_cache_hits_count_toward_daily_limit` — cache hits count toward `daily_limit` (`MISS` → `HIT` → `429`) | Policy | PASSED |
| **Quota Policy** | **TC-19** | `test_tc19_upstream_500_counts_toward_daily_limit` — upstream `500`s count toward `daily_limit` (`500` → `429`) | Policy | PASSED |
| **Observability** | **TC-20** | `test_tc20_metrics_limit_clamped` — `/api/metrics` clamps `?limit=0` → `1` and `?limit=9999` → `500` | Bounds | PASSED |
| **Persistence** | **TC-21** | `test_tc21_schema_auto_init_and_persistence` — auto-inits tables and persists across reconnects | Positive | PASSED |
| **Admin Auth** | **TC-22** | `test_tc22_admin_routes_reject_missing_or_wrong_token` — `/api/*` admin routes return `401` without valid `X-Admin-Token`; `/health` stays public | Security | PASSED |
| **Admin Auth** | **TC-23** | `test_tc23_admin_routes_fail_closed_when_env_not_set` — returns `503` when `TOKENGATE_ADMIN_TOKEN` is unset | Security | PASSED |
| **SSRF Protection** | **TC-24** | `test_tc24_proxy_blocks_ssrf_internal_and_metadata_urls` — blocks metadata, localhost, private IPs, and non-HTTP schemes (`403`/`422`) | Security | PASSED |
| **SSRF Protection** | **TC-25** | `test_tc25_proxy_enforces_allowed_hosts_env` — enforces `PROXY_ALLOWED_HOSTS` allowlist (`403` otherwise) | Security | PASSED |
| **SSRF Protection** | **TC-26** | `test_tc26_proxy_blocks_hostname_resolving_to_private_ip` — blocks DNS hostnames resolving to private IPs (`403`) | Security | PASSED |

> **Note:** TC-13, TC-14, and TC-15 call `validate_proxy_url()` against `https://example.com`, which requires DNS resolution when running the test suite.

## Individual Contributions

| Team Member | Role | Key Contributions |
| :--- | :--- | :--- |
| **Soubhanik Patra** | Architect, Backend & DevOps | Designed the 3-tier TokenGate architecture; built FastAPI REST API (`backend/main.py`, refactored `backend/services/` route modules, pure-Python `backend/gateway.py` engine), security guardrails (`backend/security.py`), SQLite WAL schema (`backend/db/database.py`), Pydantic contracts (`backend/db/schemas.py`), per-tenant SHA-256 cache, 24h sliding-window rate limiter, `/v1/generate` & `/v1/proxy`, and retry/mock engine; wrote `backend/tests/test_api.py` (26 test cases) and `backend/tests/TEST_CASES.md`; containerized backend (`backend/Dockerfile.backend`, `backend/.dockerignore`, `docker-compose.yml`). |
| **Abhinav Kumar** | Frontend Engineer | Built the React + Vite dashboard, connected it to FastAPI, and added the Nginx frontend container to Compose. |
