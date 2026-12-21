"""
TokenGate Automated Test Suite (tests/test_api.py).

Covers all 11 specification test cases (TC-01 through TC-11):
    - Positive CRUD, caching, and persistence tests
    - Negative validation, auth, kill-switch, rate-limiting, and error-caching tests

Isolation strategy:
    Every test gets its own fresh, temporary SQLite database via pytest's
    `tmp_path` fixture and the `TOKENGATE_DB_PATH` environment variable.
    This guarantees tests NEVER touch or pollute your demo database in `data/`.

Run with:
    pytest -v
"""

import pytest
from fastapi.testclient import TestClient

from api.database import db_session, init_db
from api.main import app


# ==============================================================================
# Shared Fixtures
# ==============================================================================

@pytest.fixture()
def isolated_db_path(tmp_path, monkeypatch):
    """
    Point TokenGate's database layer at a brand-new temp SQLite file for each test.

    Because `api.database.get_db_path()` reads `TOKENGATE_DB_PATH` dynamically
    on every call, monkeypatching the environment variable cleanly isolates
    every test without modifying any application code.
    """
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
    with TestClient(app) as test_client:
        yield test_client


def _create_tenant(client: TestClient, name: str, rpm_limit: int = 5, is_active: bool = True):
    """Helper to register a tenant and return its full JSON response (incl. `api_key`)."""
    resp = client.post(
        "/api/tenants",
        json={"name": name, "rpm_limit": rpm_limit, "is_active": is_active},
    )
    assert resp.status_code == 201, f"Failed to create tenant {name}: {resp.text}"
    return resp.json()


# ==============================================================================
# TC-01 to TC-05: Tenant CRUD Tests
# ==============================================================================

def test_tc01_create_tenant_valid(client: TestClient):
    """TC-01 (Positive): POST /api/tenants with valid data returns 201 + `tg_` key."""
    resp = client.post("/api/tenants", json={"name": "team-alpha", "rpm_limit": 10})
    assert resp.status_code == 201

    data = resp.json()
    assert data["name"] == "team-alpha"
    assert data["rpm_limit"] == 10
    assert data["is_active"] is True
    assert data["api_key"].startswith("tg_")
    assert len(data["api_key"]) > 10
    assert "id" in data and "created_at" in data


def test_tc02_create_tenant_duplicate_or_invalid_rpm(client: TestClient):
    """TC-02 (Negative): Duplicate name -> 400; rpm_limit <= 0 -> 422."""
    _create_tenant(client, name="dup-team", rpm_limit=5)

    # Duplicate tenant name must be rejected with 400 Bad Request
    dup_resp = client.post("/api/tenants", json={"name": "dup-team", "rpm_limit": 5})
    assert dup_resp.status_code == 400

    # Zero or negative RPM limit must be rejected by Pydantic validation (422)
    zero_resp = client.post("/api/tenants", json={"name": "zero-rpm", "rpm_limit": 0})
    assert zero_resp.status_code == 422

    neg_resp = client.post("/api/tenants", json={"name": "neg-rpm", "rpm_limit": -3})
    assert neg_resp.status_code == 422


def test_tc03_list_tenants_returns_masked_keys(client: TestClient):
    """TC-03 (Positive): GET /api/tenants returns 200 OK with masked API keys."""
    created = _create_tenant(client, name="team-beta", rpm_limit=7)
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
    assert tenant["rpm_used_60s"] == 0
    assert tenant["total_requests"] == 0


def test_tc04_update_tenant_rpm_limit(client: TestClient):
    """TC-04 (Positive): PATCH /api/tenants/{id} updates rpm_limit and returns 200."""
    created = _create_tenant(client, name="team-gamma", rpm_limit=5)
    tenant_id = created["id"]

    patch_resp = client.patch(f"/api/tenants/{tenant_id}", json={"rpm_limit": 25})
    assert patch_resp.status_code == 200
    assert patch_resp.json()["rpm_limit"] == 25

    # Confirm the change persisted in the database
    get_resp = client.get(f"/api/tenants/{tenant_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["rpm_limit"] == 25


def test_tc05_delete_tenant_removes_from_db(client: TestClient):
    """TC-05 (Positive): DELETE /api/tenants/{id} removes tenant and cascades logs."""
    created = _create_tenant(client, name="team-temp", rpm_limit=5)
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
    created = _create_tenant(client, name="team-paused", rpm_limit=5, is_active=True)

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
    tenant = _create_tenant(client, name="team-cache", rpm_limit=10)
    payload = {
        "prompt": "What is a SHA-256 hash?",
        "model": "gemini-2.5-flash",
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
    tenant_a = _create_tenant(client, name="noisy-a", rpm_limit=2)
    tenant_b = _create_tenant(client, name="quiet-b", rpm_limit=2)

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
    tenant = _create_tenant(client, name=f"team-{error_mode}", rpm_limit=10)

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
# TC-11: Schema Auto-Initialization & Persistence Across Restarts
# ==============================================================================

def test_tc11_schema_auto_init_and_persistence(isolated_db_path):
    """
    TC-11 (Persistence): Schema initializes automatically on startup and data
    persists across closing and re-opening the app / fresh SQLite connections.
    """
    # Simulate first server boot
    with TestClient(app) as client1:
        health = client1.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok", "database": "connected"}

        created = _create_tenant(client1, name="persistent-team", rpm_limit=12)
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
    with TestClient(app) as client2:
        tenants = client2.get("/api/tenants").json()
        assert len(tenants) == 1
        assert tenants[0]["name"] == "persistent-team"
        assert tenants[0]["rpm_limit"] == 12
        assert tenants[0]["total_requests"] == 1

        cache_entries = client2.get("/api/cache").json()
        assert len(cache_entries) == 1
