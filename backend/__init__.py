"""
TokenGate Tier 2 — FastAPI Gateway & REST API Package.

Architecture overview:
    - Tier 1 (ui/app.py):     Streamlit dashboard (HTTP client only; never touches SQLite)
    - Tier 2 (backend/):      FastAPI backend, rate limiter, cache, retry engine, logging
    - Tier 3 (data/*.db):     Local SQLite database running in WAL mode

This __init__.py marks `backend/` as a Python package so commands like
`uvicorn backend.main:app --reload --port 8000` can import its modules cleanly.
"""
