# TokenGate — Test Cases & Verification Plan

Automated test suite implemented in `tests/test_api.py` using `pytest` and FastAPI `TestClient` with an isolated temporary SQLite database.

**Run command:**
`python -m pytest -v`

**Status:** 12 / 12 passed (RedDust Engineering Hackathon #1 — Test Evidence)

---

## 1. Tenant CRUD Tests

### TC-01 — `test_tc01_create_tenant_valid` (Positive)
* **Scenario:** `POST /api/tenants` with a valid name, `rpm_limit > 0`, and `is_active: true`.
* **Expected Result:** Returns `201 Created` with an auto-generated `tg_...` API key and tenant ID.

### TC-02 — `test_tc02_create_tenant_duplicate_or_invalid_rpm` (Negative)
* **Scenario:** `POST /api/tenants` with a duplicate tenant name or `rpm_limit <= 0`.
* **Expected Result:** Returns `400 Bad Request` (duplicate name) or `422 Unprocessable Entity` (invalid RPM).

### TC-03 — `test_tc03_list_tenants_returns_masked_keys` (Positive)
* **Scenario:** `GET /api/tenants` after creating a tenant.
* **Expected Result:** Returns `200 OK` listing the tenant with its API key masked (full secret not exposed).

### TC-04 — `test_tc04_update_tenant_rpm_limit` (Positive)
* **Scenario:** `PATCH /api/tenants/{id}` updating `rpm_limit`.
* **Expected Result:** Returns `200 OK` with the updated `rpm_limit` persisted.

### TC-05 — `test_tc05_delete_tenant_removes_from_db` (Positive)
* **Scenario:** `DELETE /api/tenants/{id}` followed by `GET /api/tenants`.
* **Expected Result:** Returns `200 OK`; tenant is removed from the database (cascading delete cleans logs).

---

## 2. Gateway Auth, Rate Limiting & Caching Tests

### TC-06 — `test_tc06_generate_missing_or_invalid_api_key` (Negative)
* **Scenario:** `POST /v1/generate` with a missing or invalid `X-API-Key` header.
* **Expected Result:** Returns `401 Unauthorized`.

### TC-07 — `test_tc07_generate_deactivated_tenant_forbidden` (Negative)
* **Scenario:** `POST /v1/generate` using the key of a tenant with `is_active: false`.
* **Expected Result:** Returns `403 Forbidden`.

### TC-08 — `test_tc08_identical_prompt_hits_cache` (Positive)
* **Scenario:** Send two identical requests to `POST /v1/generate` with `bypass_cache: false`.
* **Expected Result:** 1st call returns `X-Cache: MISS` (`cache_hit: false`); 2nd call returns `X-Cache: HIT` (`cache_hit: true`) with lower latency and incremented `hit_count`.

### TC-09 — `test_tc09_rate_limit_isolates_noisy_neighbor` (Negative)
* **Scenario:** Tenant A exceeds its 60-second sliding-window `rpm_limit`; Tenant B sends a request in the same window.
* **Expected Result:** Tenant A receives `429 Too Many Requests` with a `Retry-After` header; Tenant B still receives `200 OK`.

### TC-10a — `test_tc10_upstream_errors_logged_and_not_cached[mock_500-500]` (Negative)
* **Scenario:** Simulate an upstream HTTP `500` error via `upstream_mode: "mock_500"`.
* **Expected Result:** Returns clean error JSON, logs the error in `request_logs`, and **does NOT** write the error payload to `prompt_cache`.

### TC-10b — `test_tc10_upstream_errors_logged_and_not_cached[mock_429-429]` (Negative)
* **Scenario:** Simulate an upstream HTTP `429` error via `upstream_mode: "mock_429"`.
* **Expected Result:** Returns clean error JSON, logs the error in `request_logs`, and **does NOT** write the error payload to `prompt_cache`.

---

## 3. Database Lifecycle & Persistence Tests

### TC-11 — `test_tc11_schema_auto_init_and_persistence` (Positive)
* **Scenario:** Initialize a fresh SQLite database, write records, and reconnect.
* **Expected Result:** Tables (`tenants`, `prompt_cache`, `request_logs`) auto-initialize cleanly, and data persists across connections/restarts.