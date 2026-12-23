# TokenGate dashboard

The React dashboard opens directly in a demo workspace on first use. It simulates traffic in memory and works without a backend. Reloading resets demo tenants, cache and logs. The browser remembers the selected workspace and daily budget targets.

## Run locally

Use Node.js 22 and npm. In this folder, run

```sh
npm ci
npm run dev
```

Open [the dashboard](http://localhost:5173) or the URL printed by Vite. Run `npm run build` to create the production files in `dist/`.

## Use a running TokenGate API

Vite forwards requests to `http://127.0.0.1:8000` by default. To use another address, set the `GATEWAY_URL` shell variable before starting Vite. The backend is maintained separately.

- Select **Demo workspace → API workspace** in the sidebar. On mobile, tap the status under the title.
- Open **Tenants → New tenant**, set a limit of 2 requests per minute, and copy the new key. Full keys are shown once. Keys created here stay available in the playground until a reload or workspace change.
- Choose **Open playground**. Send the same mock prompt twice to see a miss and a hit. A third request within a minute starts a 429 countdown. Use a fresh prompt if the cache already has the answer.
- **Load test** creates two tenants and sends a short burst using mock responses. Test records remain in the selected workspace.

For live requests, set `GEMINI_API_KEY` on the backend only. Choose **Live · Gemini** and leave cache bypass enabled for the first request. The gateway shares cached responses across upstream modes and tenants for each model and prompt. Successful bypass requests can replace that cache entry.

## Files to edit

| File under src | Responsibility |
| --- | --- |
| main.jsx | Sidebar, header and page routes |
| pages/ | One file per screen. Dashboard, Logs, Tenants, Cache, Playground and LoadTest |
| workspace.js | Refresh interval, default model and temporary tenant keys |
| Settings.jsx | Workspace switcher, budget form and API reference |
| ui.jsx | Shared buttons, tables, forms and dialogs |
| style.css and Wave.jsx | Theme variables at the top of the CSS file, responsive rules at the end and the neon header in Wave |
| api.js and demo.js | HTTP client and in-memory sample data |

The API accepts `POST /v1/generate` with `X-API-Key` and serves `/api/metrics`, `/api/tenants`, `/api/cache` and `/health`. The dashboard refreshes every 15 seconds while visible. The gateway returns up to 500 recent logs, so time ranges and estimated daily usage can be partial. The daily budget is a display target only.
