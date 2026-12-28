# TokenGate API Contract (`main` @ `1b37fb7`)

> **Frontend Integration Note:** Use a Vite proxy in `vite.config.js` for `/api`, `/v1`, and `/health` → `http://localhost:8000` so the browser can read `X-Cache` and `Retry-After` headers.

- **Base URL:** `http://localhost:8000`
- **OpenAPI / Swagger:** `http://localhost:8000/docs`
- **Rate-Limit Window:** `86400.0` seconds (rolling 24-hour sliding window log)
- **Rate-Limit Fields:** `daily_limit` / `daily_used_86400s` (replaced `rpm_limit` / `rpm_used_60s`)
- **Upstream Timeout:** `60.0s` (`UPSTREAM_TIMEOUT_SECONDS = 60.0`, hardcoded on line 44 of `api/gateway.py`, overriding the env lookup on line 34)
- **Cache Key Scoping:** SHA-256 hashes are scoped by `tenant_id` (`{tenant_id}:{model}:{prompt}` for `/v1/generate`, `{tenant_id}:{method}:{url}:{body_str}` for `/v1/proxy`).
- **CORS Note:** `CORSMiddleware` sets `allow_origins=["*"]`, `allow_methods=["*"]`, `allow_headers=["*"]`, `allow_credentials=True`, and does not set `expose_headers`. For cross-origin browser `fetch()`, `X-Cache` and `Retry-After` may be hidden unless proxied through Vite (`vite.config.js`) or added to `expose_headers`.

---

## Endpoints Summary

| Method | Path | Query Params | Auth Header | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/health` | — | None | Check API + SQLite readiness |
| `POST` | `/api/tenants` | — | None | Create tenant & return full `api_key` once |
| `GET` | `/api/tenants` | — | None | List all tenants with masked keys & `86400s` stats |
| `GET` | `/api/tenants/{tenant_id}` | — | None | Get one tenant's masked key & stats |
| `PATCH` | `/api/tenants/{tenant_id}` | — | None | Update `daily_limit` and/or `is_active` |
| `DELETE` | `/api/tenants/{tenant_id}` | — | None | Delete tenant (cascades `request_logs`) |
| `POST` | `/v1/generate` | — | `X-API-Key` | Rate-limited, cached LLM gateway proxy |
| `POST` | `/v1/proxy` | — | `X-API-Key` | Generic HTTP proxy (auth, daily limit, retries, optional GET cache) |
| `GET` | `/api/cache` | — | None | List cached entries |
| `DELETE` | `/api/cache` | — | None | Flush entire cache |
| `DELETE` | `/api/cache/{prompt_hash}` | — | None | Delete one cached entry by SHA-256 hash |
| `GET` | `/api/metrics` | `limit` (int, default `50`, clamped `1..500`) | None | Aggregated KPIs + recent request logs |

---

## Required Request Headers & Key Response Headers

### Request Headers (`POST /v1/generate` and `POST /v1/proxy`)
- `X-API-Key`: `tg_<24 hex chars>` (required)
- `Content-Type`: `application/json`

### Response Headers (`POST /v1/generate`)
- `X-Cache: HIT` — served from cache (`200`)
- `X-Cache: MISS` — called upstream (`200` on success, or upstream error status)
- `X-Cache: BYPASS` — blocked by daily rate limiter (`429`)
- `Retry-After: <seconds>` — integer seconds string, returned only on gateway `429`

### Response Headers (`POST /v1/proxy`)
- `X-Cache: HIT` — served from cache (`use_cache: true` and `method: "GET"`)
- `X-Cache: MISS` — cacheable `GET` request forwarded upstream
- `X-Cache: BYPASS` — non-cacheable request (non-`GET` or `use_cache: false`) or blocked by daily rate limiter (`429`)
- `Retry-After: <seconds>` — integer seconds string, returned only on gateway `429`

---

## Endpoints & Exact Schemas

### `GET /health`

**`200 OK` (`HealthResponse`)**
```json
{
  "status": "ok",
  "database": "connected"
}
```

**`503 Service Unavailable`**
```json
{
  "detail": {
    "status": "error",
    "database": "disconnected"
  }
}
```

---

### `POST /api/tenants`

**Request Body (`TenantCreate`)**
```json
{
  "name": "team-alpha",
  "daily_limit": 5,
  "is_active": true
}
```
- `name`: string (required, length `1..100`, trimmed non-empty, unique)
- `daily_limit`: int (required, `1..10000`, rolling `86400s` window)
- `is_active`: bool (optional, default `true`)

**`201 Created` (`TenantCreateResponse`)** — *Full `api_key` is returned ONLY here.*
```json
{
  "id": 1,
  "name": "team-alpha",
  "api_key": "tg_a1b2c3d4e5f678901234569x",
  "daily_limit": 5,
  "is_active": true,
  "created_at": "2026-12-25T07:33:59.000000+00:00"
}
```

- **`400 Bad Request`:** `{ "detail": "Tenant with name '<name>' already exists." }`
- **`422 Unprocessable Entity`:** Pydantic validation failure (e.g. `daily_limit <= 0` or blank name)

---

### `GET /api/tenants`

**`200 OK` — `TenantStatsResponse[]` (ordered by `id ASC`)**
```json
[
  {
    "id": 1,
    "name": "team-alpha",
    "masked_api_key": "tg_a1b2...9x",
    "daily_limit": 5,
    "is_active": true,
    "created_at": "2026-12-25T07:33:59.000000+00:00",
    "daily_used_86400s": 2,
    "total_requests": 14,
    "cache_hits": 6,
    "error_count": 1
  }
]
```

---

### `GET /api/tenants/{tenant_id}`

- **`200 OK`:** single `TenantStatsResponse`
- **`404 Not Found`:** `{ "detail": "Tenant id=<tenant_id> not found." }`

---

### `PATCH /api/tenants/{tenant_id}`

**Request Body (`TenantUpdate`)** — *provide at least one field*
```json
{
  "daily_limit": 10,
  "is_active": false
}
```
- `daily_limit`: `int | null` (optional, `1..10000`)
- `is_active`: `bool | null` (optional, kill switch)

- **`200 OK`:** updated `TenantStatsResponse`
- **`400 Bad Request`:** `{ "detail": "Provide at least one field to update: 'daily_limit' or 'is_active'." }`
- **`404 Not Found`:** `{ "detail": "Tenant id=<tenant_id> not found." }`
- **`422 Unprocessable Entity`:** Pydantic validation failure

---

### `DELETE /api/tenants/{tenant_id}`

**`200 OK`**
```json
{
  "deleted": true,
  "tenant_id": 1
}
```

- **`404 Not Found`:** `{ "detail": "Tenant id=<tenant_id> not found." }`

---

### `POST /v1/generate`

**Required Header:** `X-API-Key: <tenant_api_key>`

**Request Body (`GenerateRequest`)**
```json
{
  "prompt": "Explain sliding window rate limiting in one sentence.",
  "model": "gemini-2.5-flash",
  "bypass_cache": false,
  "upstream_mode": "mock_normal"
}
```
- `prompt`: string (required, trimmed non-empty)
- `model`: string (optional, default `"gemini-2.5-flash"`, trimmed non-empty)
- `bypass_cache`: bool (optional, default `false`)
- `upstream_mode`: `"mock_normal" | "live_gemini" | "mock_429" | "mock_500"` (optional, default `"mock_normal"`)

**Retry Policy:** Retries `{429, 500, 502, 503, 504}`, max `2` retries (`3` attempts total), backoff `0.5s`, `1.0s`, timeout `60.0s`.

**`200 OK` (`GenerateResponse`)** — Header: `X-Cache: HIT` or `X-Cache: MISS`
```json
{
  "response_text": "...",
  "model": "gemini-2.5-flash",
  "prompt_hash": "<64-char sha256 hex>",
  "cache_hit": true,
  "latency_ms": 1.24,
  "est_tokens": 42,
  "upstream_mode": "mock_normal",
  "retries_used": 0
}
```

- **`401 Unauthorized`:** `{ "detail": "Missing or invalid X-API-Key header." }`
- **`403 Forbidden`:** `{ "detail": "Tenant '<name>' is deactivated." }`
- **`422 Unprocessable Entity`:** Pydantic validation failure

**`429 Too Many Requests` (Gateway Daily Limit)** — Headers: `Retry-After: "<seconds>"`, `X-Cache: BYPASS`
```json
{
  "detail": "Rate limit exceeded (5/5 requests in the last 86400s). Retry after 86312s.",
  "tenant": "team-alpha",
  "daily_limit": 5,
  "daily_used_86400s": 5,
  "retry_after_seconds": 86312
}
```

**Upstream Errors (`429`, `500`, `502`, `503`, `504`, or Gemini non-200 status)** — Header: `X-Cache: MISS` *(never cached)*
```json
{
  "detail": "<error message>",
  "upstream_mode": "mock_500",
  "retries_used": 2,
  "cached": false
}
```
- `503`: `GEMINI_API_KEY` not set in `live_gemini` mode (no retry, `retries_used: 0`)
- `504`: `live_gemini` timed out after `60.0s`
- `502`: network error, empty candidates/text, or JSON parse failure from Gemini

---

### `POST /v1/proxy`

**Required Header:** `X-API-Key: <tenant_api_key>`

**Request Body (`ProxyRequest`)**
```json
{
  "method": "GET",
  "url": "https://api.example.com/v1/resource",
  "headers": null,
  "body": null,
  "use_cache": false
}
```
- `method`: `"GET" | "POST" | "PUT" | "PATCH" | "DELETE" | "HEAD" | "OPTIONS"` (optional, default `"GET"`, auto-uppercased & trimmed)
- `url`: string (required, must start with `http://` or `https://`)
- `headers`: `Record<string, string> | null` (optional, default `null`)
- `body`: `any | null` (optional, default `null`; objects/arrays sent as JSON, others as `str(body)`)
- `use_cache`: bool (optional, default `false`; reads/writes cache only when `use_cache: true`, `method: "GET"`, and upstream returns `200` with non-empty text)

**`200 OK` (`ProxyResponse`)** — Header: `X-Cache: HIT | MISS | BYPASS`
*(Note: the gateway always returns HTTP `200` for forwarded upstream outcomes; check `status_code` inside the JSON body for the upstream status including `4xx`/`5xx`/`502`/`504`.)*
```json
{
  "status_code": 200,
  "response_body": "{\"ok\":true}",
  "cache_hit": false,
  "latency_ms": 145.32,
  "retries_used": 0
}
```

- **`401 Unauthorized`:** `{ "detail": "Missing or invalid X-API-Key header." }`
- **`403 Forbidden`:** `{ "detail": "Tenant '<name>' is deactivated." }`
- **`422 Unprocessable Entity`:** invalid method or non-http(s) url

**`429 Too Many Requests` (Gateway Daily Limit)** — Headers: `Retry-After: "<seconds>"`, `X-Cache: BYPASS`
```json
{
  "detail": "Rate limit exceeded (5/5 requests in the last 86400s). Retry after 86312s.",
  "tenant": "team-alpha",
  "daily_limit": 5,
  "daily_used_86400s": 5,
  "retry_after_seconds": 86312
}
```

---

### `GET /api/cache`

**`200 OK` — `CacheEntryResponse[]` (ordered by `hit_count DESC`, `created_at DESC`)**
```json
[
  {
    "prompt_hash": "<64-char sha256 hex>",
    "model": "gemini-2.5-flash",
    "hit_count": 4,
    "created_at": "2026-12-25T07:33:59.000000+00:00"
  }
]
```
*(For cached `/v1/proxy` entries, `model` is `"proxy:GET"`.)*

---

### `DELETE /api/cache`

**`200 OK`**
```json
{
  "flushed": true,
  "entries_removed": 3
}
```

---

### `DELETE /api/cache/{prompt_hash}`

**`200 OK`**
```json
{
  "deleted": true,
  "prompt_hash": "<64-char sha256 hex>"
}
```

- **`404 Not Found`:** `{ "detail": "Cache entry '<prompt_hash>' not found." }`

---

### `GET /api/metrics?limit=50`

**Query param:** `limit` (int, optional, default `50`, clamped to `1..500`)

**`200 OK` (`MetricsResponse`)**
```json
{
  "total_requests": 20,
  "cache_hit_ratio_pct": 45.0,
  "avg_latency_ms": 62.35,
  "error_count": 2,
  "est_tokens_saved": 378,
  "est_api_calls_saved": 9,
  "recent_logs": [
    {
      "id": 20,
      "tenant_id": 1,
      "tenant_name": "team-alpha",
      "prompt_hash": "<64-char sha256 hex>",
      "status_code": 200,
      "cache_hit": true,
      "latency_ms": 1.12,
      "est_tokens": 42,
      "error_message": null,
      "upstream_mode": "mock_normal",
      "created_at": 1798184039.123
    }
  ]
}
```
*(Note: `recent_logs[].upstream_mode` is `"proxy"` for `/v1/proxy` calls. `recent_logs[].created_at` is a Unix timestamp float in seconds, whereas tenant and cache `created_at` fields are ISO-8601 UTC strings.)*