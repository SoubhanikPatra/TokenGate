# React integration and Docker walkthrough

The `frontend` branch combines the original dashboard (`267e812`) with the backend and project README from `main` (`a4de835`). Compose runs `backend.main:app`. The Python services, SQLite schema, backend image definitions and Streamlit source are unchanged.

## How the container works

1. **Choose the build context.** The new `frontend` service in [docker-compose.yml](../docker-compose.yml) builds from `./frontend`. The root Docker ignore file already excludes that directory from the Python builds. [frontend/.dockerignore](../frontend/.dockerignore) includes only build inputs, leaving out local dependencies, output and environment files.
2. **Install dependencies.** [frontend/Dockerfile](../frontend/Dockerfile) starts a Node 22 Alpine build stage in `/app`. Copying the package files before `npm ci` lets Docker reuse the install layer when only the source changes. The lockfile fixes the dependency versions.
3. **Build once.** `COPY . .` brings in the allowed files. `npm run build` runs Vite and creates `/app/dist`.
4. **Serve the bundle.** The second stage starts from Nginx Alpine and copies the server configuration and built site. Node and the build dependencies stay in the first stage.
5. **Route the requests.** [nginx.conf](../frontend/nginx.conf) serves the app and forwards `/api`, `/v1`, `/health`, `/docs` and `/openapi.json` to `backend:8000` on the Compose network. Docker DNS resolves the service name again after container changes. The browser uses a single origin, so it can read `X-Cache` and `Retry-After`. Vite already handles these routes in development.
6. **Check readiness.** Compose waits for backend health, maps local port 8080 to Nginx port 80 and checks both the homepage and proxied health route. The existing backend owns the SQLite bind mount in `./data`. React receives no environment file.

## Code changes

Paths below are relative to [frontend/src](../frontend/src).

| File | Change and reason |
| --- | --- |
| `main.jsx` | Opens the API dashboard on first use. Keeps the workspace switch and names the shared screen **API cache**. |
| `api.js`, `workspace.js` | Share the backend default model, `gemini-3.5-flash-lite`, from the API client. Read status, cache and retry metadata and format long waits. The 210-second client timeout and 200-second Nginx read timeout allow for three default 60-second attempts plus backoff. |
| `pages/Tenants.jsx` | Create and edit `daily_limit` from 1 to 10,000. Show `daily_used_86400s` and explain which data deletion removes. |
| `pages/Playground.jsx` | Show cache status, retries and latency. Start a countdown only for a gateway cooldown. Display the proxy destination status separately from the outer HTTP status. |
| `pages/ProxyFields.jsx` | Build `/v1/proxy` requests from a method, URL and optional JSON headers and body. Offer caching only for GET. |
| `pages/LoadTest.jsx` | Create two tenants with limits of 2 and 5. Require two successes, then throttling of the first tenant and a successful control request. |
| `pages/Logs.jsx`, `pages/Cache.jsx` | Label proxy traffic and search by hash, model or method. Logs only expose a hit flag, so uncached proxy requests show **No hit**. |
| `demo.js` | Create sample traffic on demand, count rolling usage and keep new cache entries separate per demo tenant. |
| `Settings.jsx`, `ui.jsx`, `style.css` | Update help, submit the selected HTTP method, handle success and redirect statuses, fit the sidebar and constrain long response bodies. |

The root README lists ports and startup commands. The [frontend guide](../frontend/README.md) covers the demo, development and Gemini setup. No new npm dependencies were needed.

## Local verification

| Check | Observed result |
| --- | --- |
| Build and startup | `npm run build` and `docker compose up -d --build --wait` passed. React and FastAPI reported healthy. Streamlit returned `ok`. |
| Backend regression suite | All 21 tests in `tests/test_api.py` passed in a disposable container with temporary databases. |
| React client via port 8080 | Tenant creation, masked keys, edits, deletion, 400/401/403/422 handling, cache eviction, metrics and request logs passed. |
| Isolation and retries | A tenant with a limit of 2 returned MISS, HIT, then 429 with a retry time. Another tenant could use the same prompt independently. Mock 429 and 500 each reported two retries and left the cache unchanged. |
| HTTP proxy | GET to the local backend health endpoint returned BYPASS by default, then MISS and HIT with caching enabled. Changing headers caused a MISS. POST to the same target returned gateway 200 and upstream 405. |
| Persistence | A backend restart preserved the temporary tenant, usage and cached response. Test tenants and their records were then removed. |
| Browser and Vite | Verified the connected dashboard, malformed JSON, rejected test key, demo cache and isolation test in the browser. Checked Vite forwarding separately. |

The Gemini key was blank. The gateway returned the expected 503 with zero retries. A successful live Gemini request remains unverified.

The rolling quota includes logged errors and blocked attempts. The retry time comes from the oldest logged request, so another limit response is possible. The dashboard’s daily token target is a local estimate since midnight. Charts and budget can be partial when the API returns its maximum of 500 recent logs.
