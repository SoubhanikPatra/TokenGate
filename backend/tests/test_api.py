"""
TokenGate Automated Test Suite (tests/test_api.py).

Covers all 25 test functions (TC-01 through TC-26; 26 parametrized test executions):
    - Positive CRUD, caching, and persistence tests
    - Negative validation, auth, kill-switch, rate-limiting, error-caching,
      admin-token auth, and SSRF protection tests

Isolation strategy:
    Every test gets its own fresh, temporary SQLite database via pytest's
    `tmp_path` fixture and the `TOKENGATE_DB_PATH` environment variable.
    This guarantees tests NEVER touch or pollute your demo database in `data/`.

Run with:
    pytest -v
"""
import httpx
import socket
import pytest
from fastapi.testclient import TestClient

from backend.db.database import db_session, init_db
from backend.main import app


# ==============================================================================
# Shared Fixtures
# ==============================================================================

@pytest.fixture()
def isolated_db_path(tmp_path, monkeypatch):
    """
    Point TokenGate's database layer at a brand-new temp SQLite file for each test.

    Because `backend.db.database.get_db_path()` reads `TOKENGATE_DB_PATH` dynamically
    on every call, monkeypatching the environment variable cleanly isolates
    every test without modifying any application code.
    """
    monkeypatch.setenv("TOKENGATE_ADMIN_TOKEN", "test-admin-secret")
    db_file = tmp_path / "test_tokengate.db"
    monkeypatch.setenv("TOKENGATE_DB_PATH", str(db_file))
    return db_file


@pytest.fixture()
def client(isolated_db_path):
    """
    Provide a FastAPI `TestClient` running with `lifespan` startup enabled.

    Using `with TestClient(app) as c:` ensures `init_db()` runs automatically
    before each test, mirroring real server startup behavior.
    """
    with TestClient(app, headers={"X-Admin-Token": "test-admin-secret"}) as test_client:
        yield test_client


def _create_tenant(client: TestClient, name: str, daily_limit: int = 5, is_active: bool = True):
    """Helper to register a tenant and return its full JSON response (incl. `api_key`)."""
    resp = client.post(
        "/api/tenants",
        json={"name": name, "daily_limit": daily_limit, "is_active": is_active},
    )
    assert resp.status_code == 201, f"Failed to create tenant {name}: {resp.text}"
    return resp.json()


# ==============================================================================
# TC-01 to TC-05: Tenant CRUD Tests
# ==============================================================================

def test_tc01_create_tenant_valid(client: TestClient):
    """TC-01 (Positive): POST /api/tenants with valid data returns 201 + `tg_` key."""
    resp = client.post("/api/tenants", json={"name": "team-alpha", "daily_limit": 10})
    assert resp.status_code == 201

    data = resp.json()
    assert data["name"] == "team-alpha"
    assert data["daily_limit"] == 10
    assert data["is_active"] is True
    assert data["api_key"].startswith("tg_")
    assert len(data["api_key"]) > 10
    assert "id" in data and "created_at" in data


def test_tc02_create_tenant_duplicate_or_invalid_rpm(client: TestClient):
    """TC-02 (Negative): Duplicate name -> 400; daily_limit <= 0 -> 422."""
    _create_tenant(client, name="dup-team", daily_limit=5)

    # Duplicate tenant name must be rejected with 400 Bad Request
    dup_resp = client.post("/api/tenants", json={"name": "dup-team", "daily_limit": 5})
    assert dup_resp.status_code == 400

    # Zero or negative daily limit must be rejected by Pydantic validation (422)
    zero_resp = client.post("/api/tenants", json={"name": "zero-limit", "daily_limit": 0})
    assert zero_resp.status_code == 422

    neg_resp = client.post("/api/tenants", json={"name": "neg-limit", "daily_limit": -3})
    assert neg_resp.status_code == 422


def test_tc03_list_tenants_returns_masked_keys(client: TestClient):
    """TC-03 (Positive): GET /api/tenants returns 200 OK with masked API keys."""
    created = _create_tenant(client, name="team-beta", daily_limit=7)
    full_key = created["api_key"]

    resp = client.get("/api/tenants")
    assert resp.status_code == 200

    tenants = resp.json()
    assert len(tenants) == 1
    tenant = tenants[0]

    # Full secret key must never be exposed in GET responses
    assert "api_key" not in tenant
    assert tenant["masked_api_key"] != full_key
    assert tenant["masked_api_key"].startswith("tg_")
    assert "..." in tenant["masked_api_key"]
    assert tenant["daily_used_86400s"] == 0
    assert tenant["total_requests"] == 0


def test_tc04_update_tenant_rpm_limit(client: TestClient):
    """TC-04 (Positive): PATCH /api/tenants/{id} updates daily_limit and returns 200."""
    created = _create_tenant(client, name="team-gamma", daily_limit=5)
    tenant_id = created["id"]

    patch_resp = client.patch(f"/api/tenants/{tenant_id}", json={"daily_limit": 25})
    assert patch_resp.status_code == 200
    assert patch_resp.json()["daily_limit"] == 25

    # Confirm the change persisted in the database
    get_resp = client.get(f"/api/tenants/{tenant_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["daily_limit"] == 25


def test_tc05_delete_tenant_removes_from_db(client: TestClient):
    """TC-05 (Positive): DELETE /api/tenants/{id} removes tenant and cascades logs."""
    created = _create_tenant(client, name="team-temp", daily_limit=5)
    tenant_id = created["id"]

    # Generate one request log so we also verify ON DELETE CASCADE
    gen_resp = client.post(
        "/v1/generate",
        headers={"X-API-Key": created["api_key"]},
        json={"prompt": "cascade test", "upstream_mode": "mock_normal"},
    )
    assert gen_resp.status_code == 200

    del_resp = client.delete(f"/api/tenants/{tenant_id}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] is True

    # Subsequent GET must return 404 Not Found
    assert client.get(f"/api/tenants/{tenant_id}").status_code == 404

    # Associated request_logs rows must have been removed by ON DELETE CASCADE
    with db_session() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM request_logs WHERE tenant_id = ?",
            (tenant_id,),
        ).fetchone()[0]
    assert count == 0


# ==============================================================================
# TC-06 & TC-07: Auth & Kill-Switch Tests
# ==============================================================================

def test_tc06_generate_missing_or_invalid_api_key(client: TestClient):
    """TC-06 (Negative): Missing or unknown X-API-Key -> 401 Unauthorized."""
    missing_resp = client.post("/v1/generate", json={"prompt": "hello"})
    assert missing_resp.status_code == 401

    invalid_resp = client.post(
        "/v1/generate",
        headers={"X-API-Key": "tg_does_not_exist_123456"},
        json={"prompt": "hello"},
    )
    assert invalid_resp.status_code == 401


def test_tc07_generate_deactivated_tenant_forbidden(client: TestClient):
    """TC-07 (Negative): Deactivated tenant (is_active=False) -> 403 Forbidden."""
    created = _create_tenant(client, name="team-paused", daily_limit=5, is_active=True)

    # Flip the kill switch OFF via PATCH
    patch_resp = client.patch(f"/api/tenants/{created['id']}", json={"is_active": False})
    assert patch_resp.status_code == 200
    assert patch_resp.json()["is_active"] is False

    gen_resp = client.post(
        "/v1/generate",
        headers={"X-API-Key": created["api_key"]},
        json={"prompt": "should be blocked", "upstream_mode": "mock_normal"},
    )
    assert gen_resp.status_code == 403


# ==============================================================================
# TC-08: SHA-256 Caching Test
# ==============================================================================

def test_tc08_identical_prompt_hits_cache(client: TestClient):
    """TC-08 (Positive): 1st call -> X-Cache: MISS; 2nd identical -> X-Cache: HIT + hit_count=1."""
    tenant = _create_tenant(client, name="team-cache", daily_limit=10)
    payload = {
        "prompt": "What is a SHA-256 hash?",
        "model": "gemini-3.5-flash-lite",
        "bypass_cache": False,
        "upstream_mode": "mock_normal",
    }
    headers = {"X-API-Key": tenant["api_key"]}

    first = client.post("/v1/generate", headers=headers, json=payload)
    assert first.status_code == 200
    assert first.headers["X-Cache"] == "MISS"
    assert first.json()["cache_hit"] is False

    second = client.post("/v1/generate", headers=headers, json=payload)
    assert second.status_code == 200
    assert second.headers["X-Cache"] == "HIT"
    assert second.json()["cache_hit"] is True
    assert second.json()["response_text"] == first.json()["response_text"]

    # Confirm hit_count incremented in GET /api/cache
    cache_entries = client.get("/api/cache").json()
    assert len(cache_entries) == 1
    assert cache_entries[0]["prompt_hash"] == first.json()["prompt_hash"]
    assert cache_entries[0]["hit_count"] == 1


# ==============================================================================
# TC-09: Noisy Neighbor / Per-Tenant Rate Limiting Test
# ==============================================================================

def test_tc09_rate_limit_isolates_noisy_neighbor(client: TestClient):
    """
    TC-09 (Negative): Tenant A exceeding rpm_limit receives 429 + Retry-After,
    while Tenant B remains unaffected and receives 200 OK.
    """
    tenant_a = _create_tenant(client, name="noisy-a", daily_limit=2)
    tenant_b = _create_tenant(client, name="quiet-b", daily_limit=2)

    headers_a = {"X-API-Key": tenant_a["api_key"]}
    headers_b = {"X-API-Key": tenant_b["api_key"]}

    # Tenant A consumes its full 2 RPM quota
    for i in range(2):
        ok_resp = client.post(
            "/v1/generate",
            headers=headers_a,
            json={"prompt": f"burst request {i}", "upstream_mode": "mock_normal"},
        )
        assert ok_resp.status_code == 200

    # 3rd request from Tenant A must be throttled with 429 + Retry-After
    throttled = client.post(
        "/v1/generate",
        headers=headers_a,
        json={"prompt": "one too many", "upstream_mode": "mock_normal"},
    )
    assert throttled.status_code == 429
    assert "Retry-After" in throttled.headers
    assert int(throttled.headers["Retry-After"]) >= 1

    # Tenant B must STILL receive 200 OK (no noisy neighbor bleed!)
    b_resp = client.post(
        "/v1/generate",
        headers=headers_b,
        json={"prompt": "quiet request", "upstream_mode": "mock_normal"},
    )
    assert b_resp.status_code == 200


# ==============================================================================
# TC-10: Error Handling & Non-Caching of Errors Test
# ==============================================================================

@pytest.mark.parametrize("error_mode,expected_status", [("mock_500", 500), ("mock_429", 429)])
def test_tc10_upstream_errors_logged_and_not_cached(
    client: TestClient,
    error_mode: str,
    expected_status: int,
):
    """
    TC-10 (Negative): Simulated upstream errors return clean JSON, are logged
    in `request_logs`, and are NEVER saved into `prompt_cache`.
    """
    tenant = _create_tenant(client, name=f"team-{error_mode}", daily_limit=10)

    resp = client.post(
        "/v1/generate",
        headers={"X-API-Key": tenant["api_key"]},
        json={"prompt": f"trigger {error_mode}", "upstream_mode": error_mode},
    )
    assert resp.status_code == expected_status

    body = resp.json()
    assert "detail" in body
    assert body["cached"] is False
    assert body["retries_used"] == 2  # Confirm bounded retry policy executed

    # Cache Safety Rule: zero entries may be written on failure
    assert client.get("/api/cache").json() == []

    # Observability check: the failed request MUST be recorded in metrics/logs
    metrics = client.get("/api/metrics").json()
    assert metrics["error_count"] == 1
    assert metrics["recent_logs"][0]["status_code"] == expected_status
    assert metrics["recent_logs"][0]["error_message"] is not None


# ==============================================================================
# TC-21: Schema Auto-Initialization & Persistence Across Restarts
# ==============================================================================

def test_tc21_schema_auto_init_and_persistence(isolated_db_path):
    """
    TC-21 (Persistence): Schema initializes automatically on startup and data
    persists across closing and re-opening the app / fresh SQLite connections.
    """
    # Simulate first server boot
    with TestClient(app, headers={"X-Admin-Token": "test-admin-secret"}) as client1:
        health = client1.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok", "database": "connected"}

        created = _create_tenant(client1, name="persistent-team", daily_limit=12)
        gen = client1.post(
            "/v1/generate",
            headers={"X-API-Key": created["api_key"]},
            json={"prompt": "persist me", "upstream_mode": "mock_normal"},
        )
        assert gen.status_code == 200

    # Confirm the SQLite file exists on disk and WAL mode is enabled
    assert isolated_db_path.exists()
    init_db()  # Idempotent re-init must never wipe existing rows
    with db_session() as conn:
        journal_mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        assert journal_mode.lower() == "wal"

    # Simulate a brand-new server restart connected to the same DB file
    with TestClient(app, headers={"X-Admin-Token": "test-admin-secret"}) as client2:
        tenants = client2.get("/api/tenants").json()
        assert len(tenants) == 1
        assert tenants[0]["name"] == "persistent-team"
        assert tenants[0]["daily_limit"] == 12
        assert tenants[0]["total_requests"] == 1

        cache_entries = client2.get("/api/cache").json()
        assert len(cache_entries) == 1


# ==============================================================================
# TC-12: Cross-Tenant Cache Isolation
# ==============================================================================

def test_tc12_cache_isolated_per_tenant(client: TestClient):
    """
    TC-12 (Security): Tenant A and Tenant B sending the exact same prompt must
    NOT share a cache entry; Tenant B receives X-Cache: MISS and a distinct hash.
    """
    tenant_a = _create_tenant(client, name="cache-tenant-a", daily_limit=10)
    tenant_b = _create_tenant(client, name="cache-tenant-b", daily_limit=10)
    payload = {
        "prompt": "Secret tenant prompt",
        "model": "gemini-3.5-flash-lite",
        "bypass_cache": False,
        "upstream_mode": "mock_normal",
    }

    resp_a = client.post("/v1/generate", headers={"X-API-Key": tenant_a["api_key"]}, json=payload)
    assert resp_a.status_code == 200
    assert resp_a.headers["X-Cache"] == "MISS"

    resp_b = client.post("/v1/generate", headers={"X-API-Key": tenant_b["api_key"]}, json=payload)
    assert resp_b.status_code == 200
    assert resp_b.headers["X-Cache"] == "MISS"
    assert resp_b.json()["cache_hit"] is False
    assert resp_b.json()["prompt_hash"] != resp_a.json()["prompt_hash"]


# ==============================================================================
# TC-13 & TC-14: Generic POST /v1/proxy Tests (Mocked httpx)
# ==============================================================================

def test_tc13_proxy_enforces_auth_and_rate_limit(client: TestClient, monkeypatch):
    """
    TC-13 (Security/Rate Limit): /v1/proxy enforces 401/403 auth and 429 rate limiting.
    """
    # Missing and invalid keys must be rejected with 401
    missing = client.post("/v1/proxy", json={"method": "GET", "url": "https://example.com/data"})
    assert missing.status_code == 401

    invalid = client.post(
        "/v1/proxy",
        headers={"X-API-Key": "tg_invalid_proxy_key"},
        json={"method": "GET", "url": "https://example.com/data"},
    )
    assert invalid.status_code == 401

    # Deactivated tenant must be rejected with 403
    paused = _create_tenant(client, name="proxy-paused", daily_limit=5, is_active=False)
    forbidden = client.post(
        "/v1/proxy",
        headers={"X-API-Key": paused["api_key"]},
        json={"method": "GET", "url": "https://example.com/data"},
    )
    assert forbidden.status_code == 403

    # Mock upstream httpx.AsyncClient.request so no network call is made
    async def mock_request(self, method, url, **kwargs):
        return httpx.Response(status_code=200, text='{"ok": true}')

    monkeypatch.setattr(httpx.AsyncClient, "request", mock_request)

    tenant = _create_tenant(client, name="proxy-limited", daily_limit=1)
    headers = {"X-API-Key": tenant["api_key"]}

    ok = client.post("/v1/proxy", headers=headers, json={"method": "GET", "url": "https://example.com/data"})
    assert ok.status_code == 200
    assert ok.json()["status_code"] == 200
    assert ok.json()["response_body"] == '{"ok": true}'

    throttled = client.post("/v1/proxy", headers=headers, json={"method": "GET", "url": "https://example.com/data"})
    assert throttled.status_code == 429
    assert "Retry-After" in throttled.headers


def test_tc14_proxy_caches_only_200_get_responses(client: TestClient, monkeypatch):
    """
    TC-14 (Caching Safety): /v1/proxy only caches HTTP 200 GET responses with
    non-empty text when use_cache=True; POST 200 and GET 500 are not cached.
    """
    call_count = {"get_ok": 0, "post_ok": 0, "get_500": 0}

    async def mock_request(self, method, url, **kwargs):
        if url.endswith("/ok") and method == "GET":
            call_count["get_ok"] += 1
            return httpx.Response(status_code=200, text="cached-get-body")
        if url.endswith("/submit") and method == "POST":
            call_count["post_ok"] += 1
            return httpx.Response(status_code=200, text="post-body")
        if url.endswith("/fail") and method == "GET":
            call_count["get_500"] += 1
            return httpx.Response(status_code=500, text="server-error")
        return httpx.Response(status_code=404, text="not-found")

    # Disable backoff sleeps in this test so the retry assertions run instantly.
    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(httpx.AsyncClient, "request", mock_request)
    monkeypatch.setattr("backend.gateway.asyncio.sleep", no_sleep)

    tenant = _create_tenant(client, name="proxy-cache-team", daily_limit=20)
    headers = {"X-API-Key": tenant["api_key"]}

    # 1. GET 200 with use_cache=True -> MISS then HIT, upstream called only once
    g1 = client.post(
        "/v1/proxy",
        headers=headers,
        json={"method": "GET", "url": "https://example.com/ok", "use_cache": True},
    )
    assert g1.status_code == 200
    assert g1.headers["X-Cache"] == "MISS"
    assert g1.json()["cache_hit"] is False

    g2 = client.post(
        "/v1/proxy",
        headers=headers,
        json={"method": "GET", "url": "https://example.com/ok", "use_cache": True},
    )
    assert g2.status_code == 200
    assert g2.headers["X-Cache"] == "HIT"
    assert g2.json()["cache_hit"] is True
    assert g2.json()["response_body"] == "cached-get-body"
    assert call_count["get_ok"] == 1

    # 2. POST 200 with use_cache=True -> never cached (BYPASS), upstream called twice
    for _ in range(2):
        p = client.post(
            "/v1/proxy",
            headers=headers,
            json={"method": "POST", "url": "https://example.com/submit", "body": {"a": 1}, "use_cache": True},
        )
        assert p.status_code == 200
        assert p.headers["X-Cache"] == "BYPASS"
        assert p.json()["cache_hit"] is False
    assert call_count["post_ok"] == 2

    # 3. GET 500 with use_cache=True -> never cached, upstream retried each call
    f1 = client.post(
        "/v1/proxy",
        headers=headers,
        json={"method": "GET", "url": "https://example.com/fail", "use_cache": True},
    )
    assert f1.status_code == 200
    assert f1.json()["status_code"] == 500
    assert f1.json()["retries_used"] == 2
    assert f1.headers["X-Cache"] == "MISS"
    assert call_count["get_500"] == 3

    # Only the single GET 200 entry should exist in prompt_cache
    cache_entries = client.get("/api/cache").json()
    assert len(cache_entries) == 1
    assert cache_entries[0]["model"] == "proxy:GET"


# ==============================================================================
# TC-15 to TC-20: Header Cache Key, Auth Lifecycle, Quota Rules & Metrics Bounds
# ==============================================================================

def test_tc15_proxy_cache_differentiates_by_headers(client: TestClient, monkeypatch):
    """
    TC-15 (Security/Caching): Same tenant and URL with different Authorization
    headers must produce separate cache entries (MISS, MISS, then HIT).
    """
    call_count = 0

    async def mock_request(self, method, url, **kwargs):
        nonlocal call_count
        call_count += 1
        auth = (kwargs.get("headers") or {}).get("Authorization", "")
        return httpx.Response(status_code=200, text=f"resp-for:{auth}")

    monkeypatch.setattr(httpx.AsyncClient, "request", mock_request)

    tenant = _create_tenant(client, name="proxy-header-cache", daily_limit=10)
    gw_headers = {"X-API-Key": tenant["api_key"]}

    r1 = client.post(
        "/v1/proxy",
        headers=gw_headers,
        json={
            "method": "GET",
            "url": "https://example.com/profile",
            "headers": {"Authorization": "Bearer token-a"},
            "use_cache": True,
        },
    )
    assert r1.status_code == 200
    assert r1.headers["X-Cache"] == "MISS"
    assert r1.json()["response_body"] == "resp-for:Bearer token-a"

    # Different Authorization header must NOT reuse token-a's cached response
    r2 = client.post(
        "/v1/proxy",
        headers=gw_headers,
        json={
            "method": "GET",
            "url": "https://example.com/profile",
            "headers": {"Authorization": "Bearer token-b"},
            "use_cache": True,
        },
    )
    assert r2.status_code == 200
    assert r2.headers["X-Cache"] == "MISS"
    assert r2.json()["response_body"] == "resp-for:Bearer token-b"
    assert call_count == 2

    # Repeating token-a (with lowercase header name) hits token-a's cache entry
    r3 = client.post(
        "/v1/proxy",
        headers=gw_headers,
        json={
            "method": "GET",
            "url": "https://example.com/profile",
            "headers": {"authorization": "Bearer token-a"},
            "use_cache": True,
        },
    )
    assert r3.status_code == 200
    assert r3.headers["X-Cache"] == "HIT"
    assert r3.json()["response_body"] == "resp-for:Bearer token-a"
    assert call_count == 2


def test_tc16_deleted_tenant_key_returns_401_and_removes_cache(client: TestClient):
    """
    TC-16 (Security/Lifecycle): Deleting a tenant invalidates its API key (401)
    and cascades deletion of its `prompt_cache` rows without affecting other tenants.
    """
    tenant_a = _create_tenant(client, name="del-cache-a", daily_limit=10)
    tenant_b = _create_tenant(client, name="keep-cache-b", daily_limit=10)

    gen_a = client.post(
        "/v1/generate",
        headers={"X-API-Key": tenant_a["api_key"]},
        json={"prompt": "tenant a cached", "upstream_mode": "mock_normal"},
    )
    gen_b = client.post(
        "/v1/generate",
        headers={"X-API-Key": tenant_b["api_key"]},
        json={"prompt": "tenant b cached", "upstream_mode": "mock_normal"},
    )
    assert gen_a.status_code == 200 and gen_b.status_code == 200
    assert len(client.get("/api/cache").json()) == 2

    del_resp = client.delete(f"/api/tenants/{tenant_a['id']}")
    assert del_resp.status_code == 200

    # Deleted tenant's API key must return 401
    after_del = client.post(
        "/v1/generate",
        headers={"X-API-Key": tenant_a["api_key"]},
        json={"prompt": "after delete", "upstream_mode": "mock_normal"},
    )
    assert after_del.status_code == 401

    # Only tenant B's cache entry should remain
    remaining_cache = client.get("/api/cache").json()
    assert len(remaining_cache) == 1
    assert remaining_cache[0]["prompt_hash"] == gen_b.json()["prompt_hash"]


def test_tc17_deactivate_and_reactivate_tenant(client: TestClient):
    """
    TC-17 (Kill Switch Lifecycle): PATCH is_active=False -> 403;
    PATCH is_active=True -> 200.
    """
    tenant = _create_tenant(client, name="toggle-tenant", daily_limit=10, is_active=True)
    headers = {"X-API-Key": tenant["api_key"]}

    off_resp = client.patch(f"/api/tenants/{tenant['id']}", json={"is_active": False})
    assert off_resp.status_code == 200
    assert off_resp.json()["is_active"] is False

    blocked = client.post(
        "/v1/generate",
        headers=headers,
        json={"prompt": "while off", "upstream_mode": "mock_normal"},
    )
    assert blocked.status_code == 403

    on_resp = client.patch(f"/api/tenants/{tenant['id']}", json={"is_active": True})
    assert on_resp.status_code == 200
    assert on_resp.json()["is_active"] is True

    allowed = client.post(
        "/v1/generate",
        headers=headers,
        json={"prompt": "while on", "upstream_mode": "mock_normal"},
    )
    assert allowed.status_code == 200


def test_tc18_cache_hits_count_toward_daily_limit(client: TestClient):
    """
    TC-18 (Quota Policy): Cache hits are logged in `request_logs` and currently
    count toward the tenant's `daily_limit`.
    """
    tenant = _create_tenant(client, name="cache-quota-team", daily_limit=2)
    headers = {"X-API-Key": tenant["api_key"]}
    payload = {"prompt": "repeat me", "upstream_mode": "mock_normal"}

    first = client.post("/v1/generate", headers=headers, json=payload)
    assert first.status_code == 200 and first.headers["X-Cache"] == "MISS"

    second = client.post("/v1/generate", headers=headers, json=payload)
    assert second.status_code == 200 and second.headers["X-Cache"] == "HIT"

    third = client.post("/v1/generate", headers=headers, json=payload)
    assert third.status_code == 429
    assert "Retry-After" in third.headers


def test_tc19_upstream_500_counts_toward_daily_limit(client: TestClient, monkeypatch):
    """
    TC-19 (Quota Policy): Failed upstream 500 calls are logged in `request_logs`
    and currently count toward the tenant's `daily_limit`.
    """
    # Disable backoff sleeps in this test so the retry assertions run instantly.
    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr("backend.gateway.asyncio.sleep", no_sleep)

    tenant = _create_tenant(client, name="err-quota-team", daily_limit=1)
    headers = {"X-API-Key": tenant["api_key"]}

    err_resp = client.post(
        "/v1/generate",
        headers=headers,
        json={"prompt": "fail once", "upstream_mode": "mock_500"},
    )
    assert err_resp.status_code == 500

    next_resp = client.post(
        "/v1/generate",
        headers=headers,
        json={"prompt": "should be limited", "upstream_mode": "mock_normal"},
    )
    assert next_resp.status_code == 429
    assert "Retry-After" in next_resp.headers


def test_tc20_metrics_limit_clamped(client: TestClient):
    """
    TC-20 (Bounds): GET /api/metrics clamps `limit=0` to 1 and `limit=9999` to 500.
    """
    tenant = _create_tenant(client, name="metrics-clamp-team", daily_limit=1000)

    # Seed 505 log rows directly so we can verify both lower (1) and upper (500) clamps
    with db_session() as conn:
        conn.executemany(
            """
            INSERT INTO request_logs (
                tenant_id, prompt_hash, status_code, cache_hit,
                latency_ms, est_tokens, error_message, upstream_mode, created_at
            )
            VALUES (?, NULL, 200, 0, 1.0, 10, NULL, 'mock_normal', ?)
            """,
            [(tenant["id"], float(1700000000 + i)) for i in range(505)],
        )

    low_resp = client.get("/api/metrics?limit=0")
    assert low_resp.status_code == 200
    assert len(low_resp.json()["recent_logs"]) == 1

    high_resp = client.get("/api/metrics?limit=9999")
    assert high_resp.status_code == 200
    assert len(high_resp.json()["recent_logs"]) == 500

# ==============================================================================
# TC-22 & TC-23: Admin Authentication Tests
# ==============================================================================

def test_tc22_admin_routes_reject_missing_or_wrong_token(isolated_db_path, monkeypatch):
    """TC-22 (Security): All /api/* admin routes must return 401 without a valid X-Admin-Token."""
    monkeypatch.setenv("TOKENGATE_ADMIN_TOKEN", "super-secret-admin-token")

    with TestClient(app) as unauth_client:
        # 1. Missing header -> 401
        assert unauth_client.get("/api/tenants").status_code == 401
        assert unauth_client.post("/api/tenants", json={"name": "unauth", "daily_limit": 5}).status_code == 401
        assert unauth_client.get("/api/cache").status_code == 401
        assert unauth_client.delete("/api/cache").status_code == 401
        assert unauth_client.get("/api/metrics").status_code == 401

        # 2. Wrong header -> 401
        bad_headers = {"X-Admin-Token": "wrong-token"}
        assert unauth_client.get("/api/tenants", headers=bad_headers).status_code == 401
        assert unauth_client.get("/api/metrics", headers=bad_headers).status_code == 401

        # 3. Valid header -> 200
        good_headers = {"X-Admin-Token": "super-secret-admin-token"}
        assert unauth_client.get("/api/tenants", headers=good_headers).status_code == 200
        assert unauth_client.get("/api/cache", headers=good_headers).status_code == 200
        assert unauth_client.get("/api/metrics", headers=good_headers).status_code == 200

        # 4. /health stays public (no token needed)
        assert unauth_client.get("/health").status_code == 200


def test_tc23_admin_routes_fail_closed_when_env_not_set(client, monkeypatch):
    """TC-23 (Security): If TOKENGATE_ADMIN_TOKEN is missing/blank, admin routes must return 503."""
    monkeypatch.delenv("TOKENGATE_ADMIN_TOKEN", raising=False)
    resp = client.get("/api/tenants", headers={"X-Admin-Token": "anything"})
    assert resp.status_code == 503


# ==============================================================================
# TC-24 to TC-26: SSRF Protection Tests for /v1/proxy
# ==============================================================================

def test_tc24_proxy_blocks_ssrf_internal_and_metadata_urls(client, monkeypatch):
    """TC-24 (Security): POST /v1/proxy must block cloud metadata, localhost, private IPs, and non-HTTP schemes."""
    monkeypatch.setenv("TOKENGATE_ADMIN_TOKEN", "super-secret-admin-token")
    admin_headers = {"X-Admin-Token": "super-secret-admin-token"}

    t_resp = client.post(
        "/api/tenants",
        json={"name": "ssrf-tester", "daily_limit": 20},
        headers=admin_headers,
    )
    assert t_resp.status_code == 201
    api_key = t_resp.json()["api_key"]

    async def should_not_be_called(*args, **kwargs):
        raise AssertionError("httpx was called for a blocked SSRF URL!")

    monkeypatch.setattr(httpx.AsyncClient, "request", should_not_be_called)

    blocked_urls = [
        "http://169.254.169.254/latest/meta-data/",  # Cloud metadata
        "http://127.0.0.1:8000/health",              # Loopback IPv4
        "http://localhost:8000/health",              # Localhost
        "http://172.19.0.2:8000/health",             # Private Docker bridge IP
        "http://10.0.0.1/admin",                     # Private RFC1918
        "file:///etc/passwd",                        # Non-HTTP scheme
    ]

    for bad_url in blocked_urls:
        resp = client.post(
            "/v1/proxy",
            headers={"X-API-Key": api_key},
            json={"method": "GET", "url": bad_url, "use_cache": False},
        )
        assert resp.status_code in (403, 422), f"Expected 403 or 422 for {bad_url}, got {resp.status_code}"


def test_tc25_proxy_enforces_allowed_hosts_env(client, monkeypatch):
    """TC-25 (Security): When PROXY_ALLOWED_HOSTS is set, only listed hostnames are allowed."""
    monkeypatch.setenv("TOKENGATE_ADMIN_TOKEN", "super-secret-admin-token")
    monkeypatch.setenv("PROXY_ALLOWED_HOSTS", "httpbin.org")
    admin_headers = {"X-Admin-Token": "super-secret-admin-token"}

    t_resp = client.post(
        "/api/tenants",
        json={"name": "allowlist-tester", "daily_limit": 20},
        headers=admin_headers,
    )
    api_key = t_resp.json()["api_key"]

    async def should_not_be_called(*args, **kwargs):
        raise AssertionError("httpx was called for a blocked SSRF URL!")

    monkeypatch.setattr(httpx.AsyncClient, "request", should_not_be_called)

    resp = client.post(
        "/v1/proxy",
        headers={"X-API-Key": api_key},
        json={"method": "GET", "url": "https://example.com/test", "use_cache": False},
    )
    assert resp.status_code == 403


def test_tc26_proxy_blocks_hostname_resolving_to_private_ip(client, monkeypatch):
    """TC-26 (Security): A public-looking hostname that resolves via DNS to a private IP must be blocked."""
    monkeypatch.setenv("TOKENGATE_ADMIN_TOKEN", "super-secret-admin-token")
    monkeypatch.delenv("PROXY_ALLOWED_HOSTS", raising=False)
    admin_headers = {"X-Admin-Token": "super-secret-admin-token"}

    t_resp = client.post(
        "/api/tenants",
        json={"name": "dns-tester", "daily_limit": 20},
        headers=admin_headers,
    )
    api_key = t_resp.json()["api_key"]

    def fake_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    async def should_not_be_called(*args, **kwargs):
        raise AssertionError("httpx was called for a blocked SSRF URL!")

    monkeypatch.setattr(httpx.AsyncClient, "request", should_not_be_called)

    resp = client.post(
        "/v1/proxy",
        headers={"X-API-Key": api_key},
        json={"method": "GET", "url": "http://evil.example.com/secret", "use_cache": False},
    )
    assert resp.status_code == 403