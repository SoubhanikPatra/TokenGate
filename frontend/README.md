# TokenGate dashboard

## Run with Docker

From the repository root in PowerShell, start Docker Desktop and run

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
docker compose up -d --build --wait
```

Open [the dashboard](http://localhost:8080). It starts in **API workspace** on first use. Switch workspaces from the sidebar or the status under the page title. **Demo workspace** uses sample data in this tab and resets on reload.

## Try it

1. Go to **Tenants → New tenant**, choose a name and set the rolling 24-hour limit to 2. Copy the key while it is visible. The Playground remembers it until you reload or switch workspaces.
2. Click **Open playground**. Send the same normal mock request twice. Expect `MISS`, then `HIT`. Send it once more to see `429` and the gateway’s retry time. Cache hits and logged errors count toward usage.
3. For more tests, raise the limit in **Tenants → Manage** or use a fresh tenant. **Load test** creates two tenants and leaves their records in the selected workspace.

**HTTP proxy** is in the Playground’s **Upstream** menu. To test inside Compose, try `GET http://backend:8000/health` and enable caching. The result shows both the gateway and destination status. Use only targets you control.

**Live Gemini** is optional. Set `GEMINI_API_KEY` in the root `.env` and run `docker compose up -d --force-recreate --wait backend`. Select **Live · Gemini** with **Bypass cache lookup** checked. The Playground key field takes a TokenGate tenant key. Keep the Google key out of the browser and Git. Live calls can consume quota.

## Develop locally

With FastAPI on port 8000, use Node.js 22 and run these commands from the repository root.

```sh
cd frontend
npm ci
npm run dev
```

Open [Vite](http://localhost:5173) or the address printed in the terminal. Set `GATEWAY_URL` before starting Vite to change its proxy target. Run `npm run build` for the production bundle. See [integration notes](../docs/FRONTEND_INTEGRATION.md) for the file map and tests.
