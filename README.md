# TokenGate — Multi-Tenant API Gateway & Observability Dashboard

**RedDust Engineering Hackathon #1** | Three-Tier Full-Stack Application

When multiple applications, scripts, or team members share a single rate-limited upstream API key (e.g., Google Gemini or any REST API), TokenGate prevents noisy-neighbor quota exhaustion, eliminates redundant latency/token waste via per-tenant SHA-256 caching, handles transient upstream failures (`429`/`5xx`/timeouts) safely without caching errors, and logs per-tenant observability metrics.

## Architecture

Strict three-tier separation: **the frontend never accesses SQLite directly**—all data flows through the FastAPI REST API.

```text
+-----------------------------------+
|  Tier 1: Web Frontend             |
|  React + Nginx on port 8080       |
|  (or Streamlit ui/ on port 8501)  |
+-----------------+-----------------+
                  | HTTP / JSON (REST API)
                  v
+-----------------------------------+     +-------------------------+
|  Tier 2: REST API & Gateway       |     |  Upstream APIs          |
|  FastAPI + Uvicorn (Port 8000)    | --> |  Google Gemini API      |
|  - Tenant CRUD (/api/tenants)     |     |  Generic HTTP (/v1/proxy|
|  - LLM Proxy (/v1/generate)       |     |  or Mock Simulator      |
|  - Cache & Metrics (/api/cache,   |     +-------------------------+
|    /api/metrics, /health)         |
+-----------------+-----------------+
                  | SQL (WAL mode)
                  v
+-----------------------------------+
|  Tier 3: Local Database           |
|  SQLite (data/tokengate.db)       |
|  - tenants                        |
|  - prompt_cache                   |
|  - request_logs                   |
+-----------------------------------+
```

* **Interactive OpenAPI / Swagger UI:** `http://localhost:8000/docs`
* **ReDoc:** `http://localhost:8000/redoc`

## Project Layout

```text
.
├── backend/
│   ├── __init__.py
│   ├── main.py              # FastAPI app, routes, CORS, lifespan init_db()
│   ├── database.py          # SQLite connection, WAL mode, schema auto-init
│   ├── schemas.py           # Pydantic v2 request/response models
│   └── gateway.py           # Auth, 24h sliding-window limiter, per-tenant SHA-256 cache, retry/mock engine
├── frontend/                # React, Vite, Dockerfile and Nginx config
├── ui/
│   └── app.py               # Prototype Streamlit dashboard (optional)
├── tests/
│   ├── test_api.py          # Automated pytest suite (isolated temp SQLite DB)
│   └── TEST_CASES.md        # Test case documentation (TC-01 through TC-21)
├── data/                    # Auto-created SQLite volume (gitignored)
├── .env.example             # Safe env template (no secrets committed)
├── .gitignore
├── .dockerignore
├── requirements.txt
├── backend/Dockerfile       # python:3.12-slim, port 8000
├── docker-compose.yml       # Orchestrated containers + bridge network + ./data volume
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

   * Set `GEMINI_API_KEY` in `.env` if testing live Gemini calls (`upstream_mode: "live_gemini"`).
   * Leave it blank to use the built-in mock modes (`mock_normal`, `mock_429`, `mock_500`).

## Mode A: Direct Local Execution (No Docker)

Run the backend, database, and frontend directly on your local machine (WSL 2 / Linux / Windows).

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

* **React + Vite Frontend (primary):**

  ```bash
  cd frontend
  npm ci
  npm run dev
  ```

  Open [the dashboard](http://localhost:5173). Vite forwards gateway requests to `127.0.0.1:8000`.

* **Prototype Streamlit Dashboard (optional):**

  ```bash
  source .venv/bin/activate
  streamlit run ui/app.py --server.port 8501
  ```

## Mode B: Dockerized Execution

Run TokenGate in containers orchestrated by Docker Compose on a shared bridge network (`tokengate-net`), with `./data:/app/data` bind-mounted so SQLite persists across restarts.

Use the root `.env` from setup above. Leave the Gemini key blank for mock requests. Ports `8000`, `8080` and `8501` must be available.

### 1. Build and Start Containers

```bash
docker compose up -d --build --wait
```

Open [React](http://localhost:8080) and look for **Gateway online**. Create a tenant, open the Playground and send the same mock prompt twice to see `MISS` then `HIT`. [API docs](http://localhost:8080/docs) and [Streamlit](http://localhost:8501) are also available.

See the [frontend guide](frontend/README.md) for Gemini setup and the [integration notes](docs/FRONTEND_INTEGRATION.md) for the Docker steps and checks.

### 2. Verify & Inspect

```bash
docker compose ps                              # Check this project's services
docker compose logs -f backend                 # Inspect live backend logs
docker network inspect tokengate_tokengate-net # Verify isolated bridge network
```

### 3. Verify Persistence Across Restarts

1. Create a tenant via `POST /api/tenants` on `http://localhost:8000/docs`.
2. Restart the stack:

   ```bash
   docker compose restart
   ```

3. Call `GET /api/tenants` — the tenant persists via the `./data:/app/data` volume mount.

### 4. Stop Containers

```bash
docker compose down
```

## API Examples

**Health check:**

```bash
curl -s http://localhost:8000/health
```

**1. Create a tenant (returns full `api_key` once):**

```bash
curl -s -X POST http://localhost:8000/api/tenants \
  -H "Content-Type: application/json" \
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

*(Send twice to see `X-Cache: MISS` → `X-Cache: HIT`.)*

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
curl -s http://localhost:8000/api/metrics
```

## Test Evidence

Automated test suite implemented in `tests/test_api.py` using `pytest` and FastAPI `TestClient` against an isolated temporary SQLite database. Full details are documented in [`tests/TEST_CASES.md`](tests/TEST_CASES.md).

**Run command:**

```bash
python -m pytest -v
```

**Verified Result:** **`21 passed in 5.67s`** (20 functions, 21 runs; Python 3.14.4, pytest 9.2.0)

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
| **Persistence** | **TC-21** | `test_tc11_schema_auto_init_and_persistence` — auto-inits tables and persists across reconnects | Positive | PASSED |

*(Add screenshots to `docs/` and link them here before final submission: `pytest -v` output, `docker ps` healthy status, and a `200 OK` vs `429` noisy-neighbor test.)*

## Individual Contributions

| Team Member | Role | Key Contributions |
| :--- | :--- | :--- |
| **Soubhanik Patra** | Architect, Backend & DevOps | Designed the 3-tier TokenGate architecture; built FastAPI REST API (`backend/`), SQLite WAL schema, per-tenant SHA-256 cache, 24h sliding-window rate limiter, `/v1/generate` & `/v1/proxy`, retry/mock engine; wrote `tests/test_api.py` (21/21 passing) and `tests/TEST_CASES.md`; containerized backend (`backend/Dockerfile`, `docker-compose.yml`, `.dockerignore`); built prototype Streamlit dashboard (`ui/`). |
| **Abhinav Kumar** | Frontend Engineer | Built the React dashboard, connected it to FastAPI and added the Nginx frontend container to Compose. |