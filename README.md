# TokenGate

B2B LLM Cost & Latency Proxy Gateway (1-week MVP) built with FastAPI, Pydantic v2, `httpx`, SQLite, React, Vite, and Streamlit.

## Project Layout

```text
.
├── app/
│   ├── __init__.py
│   ├── main.py          # FastAPI app & routes (/health, /v1/chat, /v1/metrics)
│   ├── config.py        # pydantic-settings env configuration
│   ├── schemas.py       # Pydantic v2 request/response models
│   ├── db.py            # SQLite schema init + async-safe CRUD helpers
│   ├── rate_limiter.py  # [TODO] Per-tenant sliding-window/token-bucket limiter
│   ├── cache.py         # [TODO] SHA-256 prompt hashing + SQLite cache orchestration
│   └── upstream.py      # [TODO] Async httpx client for Gemini/Groq + backoff
├── frontend/           # React dashboard (Vite)
├── ui/
│   └── app_ui.py        # Streamlit dashboard (Send Prompt + Metrics)
├── tests/
│   └── test_load.py     # Asyncio burst/cache verification script
├── .env.example
├── .gitignore
├── requirements.txt
├── Dockerfile           # [TODO] Container build checklist
├── .dockerignore        # [TODO] Build context exclusions
└── README.md
```

## Run the frontend

With Node.js 22 and npm installed, run these commands from the repository root.

```sh
cd frontend
npm ci
npm run dev
```

Open [the dashboard](http://localhost:5173) or the URL Vite prints. **Demo workspace** works without a backend. Switch to **API workspace** in the sidebar to use a running gateway at `http://127.0.0.1:8000`.

## Setup (Python 3.12 / Ubuntu WSL2)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Add GEMINI_API_KEY and/or GROQ_API_KEY to .env
```

## Run Locally

Start the FastAPI proxy:

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

Start the Streamlit UI (in a second terminal):

```bash
streamlit run ui/app_ui.py
```

## Seeded Test Tenants

On startup, `app/db.py` seeds two tenants into `tokengate.db` (both with `rpm_limit = 5`):
- `tenant-a` -> `X-Tenant-Key: tenant-a-key`
- `tenant-b` -> `X-Tenant-Key: tenant-b-key`

## API Examples

Health check:

```bash
curl -s http://localhost:8000/health
```

Send a chat prompt (requires `rate_limiter.py`, `cache.py`, and `upstream.py` to be implemented):

```bash
curl -s -X POST http://localhost:8000/v1/chat \
  -H "Content-Type: application/json" \
  -H "X-Tenant-Key: tenant-a-key" \
  -d '{
    "model": "gemini-2.5-flash",
    "prompt": "Summarize what an LLM proxy gateway does in one sentence."
  }'
```

Fetch metrics:

```bash
curl -s http://localhost:8000/v1/metrics
```

## Load & Verification Test

Once the TODO stubs are implemented, run the asyncio load test against the running server:

```bash
python3 tests/test_load.py
```
