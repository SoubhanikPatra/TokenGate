# TokenGate — Test Cases & Verification Plan

Automated test suite implemented in `backend/tests/test_api.py` using `pytest` and FastAPI `TestClient` against an isolated temporary SQLite database. It exercises the refactored backend stack (`backend/main.py`, `backend/services/`, `backend/gateway.py`, `backend/database.py`, and `backend/schemas.py`).

**Run commands:**
- `python -m pytest backend/tests -v`
- `python -m pytest -v` *(discovers `backend/tests/test_api.py` automatically)*

**Target:** 20 functions, 21 runs passed — **`21 passed in 5.67s`** (Python 3.14.4, pytest 9.2.0) (RedDust Engineering Hackathon #1 — Test Evidence)

---

## 1. Tenant CRUD Tests

### TC-01 — `test_tc01_create_tenant_valid` (Positive)
- **Scenario:** `POST /api/tenants` with a valid name, `daily_limit > 0`, and `is_active: true`.
- **Expected Result:** Returns `201 Created` with an auto-generated `tg_...` API key and tenant ID.

### TC-02 — `test_tc02_create_tenant_duplicate_or_invalid_rpm` (Negative)
- **Scenario:** `POST /api/tenants` with a duplicate tenant name or `daily_limit <= 0`.
- **Expected Result:** Returns `400 Bad Request` (duplicate name) or `422 Unprocessable Entity` (invalid daily limit).

### TC-03 — `test_tc03_list_tenants_returns_masked_keys` (Positive)
- **Scenario:** `GET /api/tenants` after creating a tenant.
- **Expected Result:** Returns `200 OK` listing the tenant with its API key masked (full secret not exposed).

### TC-04 — `test_tc04_update_tenant_rpm_limit` (Positive)
- **Scenario:** `PATCH /api/tenants/{id}` updating `daily_limit`.
- **Expected Result:** Returns `200 OK` with the updated `daily_limit` persisted.

### TC-05 — `test_tc05_delete_tenant_removes_from_db` (Positive)
- **Scenario:** `DELETE /api/tenants/{id}` followed by `GET /api/tenants`.
- **Expected Result:** Returns `200 OK`; tenant is removed from the database (cascading delete cleans logs).

---

## 2. Gateway Auth, Daily Rate Limiting & Caching Tests

### TC-06 — `test_tc06_generate_missing_or_invalid_api_key` (Negative)
- **Scenario:** `POST /v1/generate` with a missing or invalid `X-API-Key` header.
- **Expected Result:** Returns `401 Unauthorized`.

### TC-07 — `test_tc07_generate_deactivated_tenant_forbidden` (Negative)
- **Scenario:** `POST /v1/generate` using the key of a tenant with `is_active: false`.
- **Expected Result:** Returns `403 Forbidden`.

### TC-08 — `test_tc08_identical_prompt_hits_cache` (Positive)
- **Scenario:** Send two identical requests from the **same tenant** to `POST /v1/generate` with `bypass_cache: false`.
- **Expected Result:** 1st call returns `X-Cache: MISS` (`cache_hit: false`); 2nd call returns `X-Cache: HIT` (`cache_hit: true`) with lower latency and incremented `hit_count`.

### TC-09 — `test_tc09_rate_limit_isolates_noisy_neighbor` (Negative)
- **Scenario:** Tenant A exceeds its 24-hour (`86400s`) sliding-window `daily_limit`; Tenant B sends a request in the same window.
- **Expected Result:** Tenant A receives `429 Too Many Requests` with a `Retry-After` header; Tenant B still receives `200 OK`.

### TC-10 — `test_tc10_upstream_errors_logged_and_not_cached[mock_500-500]` (Negative, parametrized)
- **Scenario:** Simulate an upstream HTTP `500` error via `upstream_mode: "mock_500"`.
- **Expected Result:** Returns clean error JSON, logs the error in `request_logs`, and **does NOT** write the error payload to `prompt_cache`.

### TC-11 — `test_tc10_upstream_errors_logged_and_not_cached[mock_429-429]` (Negative, parametrized)
- **Scenario:** Simulate an upstream HTTP `429` error via `upstream_mode: "mock_429"`.
- **Expected Result:** Returns clean error JSON, logs the error in `request_logs`, and **does NOT** write the error payload to `prompt_cache`.

### TC-12 — `test_tc12_cache_isolated_per_tenant` (Security / Positive) *(NEW)*
- **Scenario:** Tenant A sends prompt `P` to `POST /v1/generate` (`bypass_cache: false`). Independently, Tenant B sends the exact same prompt `P`.
- **Expected Result:** Tenant A's 1st call returns `X-Cache: MISS` and creates a cache entry scoped to Tenant A (`sha256(tenant_id:model:prompt)`). Tenant B's call **also returns `X-Cache: MISS`** (does NOT receive Tenant A's cached response), preventing cross-tenant data leakage.

---

## 3. Generic Proxy (`POST /v1/proxy`) Tests *(NEW)*

### TC-13 — `test_tc13_proxy_enforces_auth_and_rate_limit` (Negative)
- **Scenario:** Call `POST /v1/proxy` (with mocked `httpx` upstream) using (a) a missing/invalid `X-API-Key`, and (b) a valid tenant exceeding its `daily_limit`.
- **Expected Result:** Missing/invalid key returns `401 Unauthorized`; exceeding `daily_limit` returns `429 Too Many Requests` with a `Retry-After` header without forwarding to the upstream URL.

### TC-14 — `test_tc14_proxy_caches_only_200_get_responses` (Positive / Safety)
- **Scenario:** Using a mocked `httpx` upstream:
  1. Send two identical `GET` requests with `use_cache: true` returning `200 OK`.
  2. Send two identical `POST` requests with `use_cache: true` returning `200 OK`.
  3. Send a `GET` request with `use_cache: true` returning `500` error.
- **Expected Result:**
  1. `GET 200` caches cleanly (1st: `MISS`, 2nd: `HIT`).
  2. `POST 200` is **never** cached (both return `BYPASS`, avoiding stale/unsafe write caching).
  3. `GET 500` is **never** cached (error safety rule preserved).

### TC-15 — `test_tc15_proxy_cache_differentiates_by_headers` (Security / Caching) *(NEW)*
- **Scenario:** Same tenant sends `GET /v1/proxy` (`use_cache: true`) to the same URL with `Authorization: Bearer token-a`, then `Authorization: Bearer token-b`, then `authorization: Bearer token-a`.
- **Expected Result:** Both distinct headers return `X-Cache: MISS` with separate responses; repeating `token-a` (even with lowercased header name) returns `X-Cache: HIT` with `token-a`'s response (`call_count == 2`).

### TC-16 — `test_tc16_deleted_tenant_key_returns_401_and_removes_cache` (Security / Lifecycle) *(NEW)*
- **Scenario:** Create Tenant A and Tenant B, populate a cache entry for each via `/v1/generate`, then `DELETE /api/tenants/{tenant_a_id}`.
- **Expected Result:** Calling `/v1/generate` with Tenant A's deleted key returns `401 Unauthorized`; Tenant A's `prompt_cache` row is cascade-deleted while Tenant B's cache entry remains intact.

### TC-17 — `test_tc17_deactivate_and_reactivate_tenant` (Kill Switch Lifecycle) *(NEW)*
- **Scenario:** Toggle a tenant's `is_active` via `PATCH /api/tenants/{id}` to `false`, call `/v1/generate`, then toggle back to `true` and call `/v1/generate` again.
- **Expected Result:** Deactivated call returns `403 Forbidden`; reactivated call returns `200 OK`.

### TC-18 — `test_tc18_cache_hits_count_toward_daily_limit` (Quota Policy) *(NEW)*
- **Scenario:** Tenant with `daily_limit: 2` sends the same prompt three times to `/v1/generate`.
- **Expected Result:** 1st call returns `200` (`MISS`), 2nd returns `200` (`HIT`), 3rd returns `429 Too Many Requests` with `Retry-After` (confirming cache hits count toward `daily_limit`).

### TC-19 — `test_tc19_upstream_500_counts_toward_daily_limit` (Quota Policy) *(NEW)*
- **Scenario:** Tenant with `daily_limit: 1` hits `mock_500`, then sends a normal request.
- **Expected Result:** 1st call returns `500`, 2nd returns `429 Too Many Requests` with `Retry-After` (confirming upstream `500`s count toward `daily_limit`).

### TC-20 — `test_tc20_metrics_limit_clamped` (Bounds) *(NEW)*
- **Scenario:** Seed 505 rows in `request_logs`, then call `GET /api/metrics?limit=0` and `GET /api/metrics?limit=9999`.
- **Expected Result:** `?limit=0` returns `1` log row; `?limit=9999` returns `500` log rows.

---

## 4. Database Lifecycle & Persistence Tests

### TC-21 — `test_tc11_schema_auto_init_and_persistence` (Positive)
- **Scenario:** Initialize a fresh SQLite database, write records, and reconnect.
- **Expected Result:** Tables (`tenants`, `prompt_cache`, `request_logs`) auto-initialize cleanly, and data persists across connections/restarts.