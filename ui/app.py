"""
TokenGate Tier 1 — Streamlit Web Dashboard (ui/app.py).

STRICT ARCHITECTURE RULE:
    This frontend NEVER imports `sqlite3` or touches `data/tokengate.db`.
    Every piece of data flows strictly over HTTP to the Tier 2 FastAPI
    REST API (`API_BASE_URL`).

Deployment modes:
    - Mode A (local WSL 2, no Docker): API_BASE_URL defaults to http://localhost:8000
      Run with: streamlit run ui/app.py --server.port 8501
    - Mode B (Docker Compose):         API_BASE_URL is set to http://backend:8000
"""

import os
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import requests
import streamlit as st

from dotenv import load_dotenv

load_dotenv()  # Reads .env into os.environ (does not override existing Docker/system env vars)
CLIENT_TIMEOUT_SECONDS = float(os.getenv("UPSTREAM_TIMEOUT_SECONDS", "60.0")) + 15.0

# ==============================================================================
# Configuration & Session State
# ==============================================================================

# Read the FastAPI base URL from the environment so the exact same code works
# in both Mode A (localhost) and Mode B (Docker service name `backend`).

API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8000").rstrip("/")
HTTP_TIMEOUT_SECONDS = 12

st.set_page_config(
    page_title="TokenGate — LLM API Gateway",
    page_icon="🛡️",
    layout="wide",
)

# Because GET /api/tenants only returns MASKED keys for security, we keep any
# full API keys created during this browser session in `st.session_state`.
# That makes testing in Tab 2 effortless without ever exposing secrets in GET.
if "tenant_keys" not in st.session_state:
    st.session_state["tenant_keys"] = {}  # {tenant_name: full_api_key}

if "last_created_key" not in st.session_state:
    st.session_state["last_created_key"] = None  # {"name": str, "api_key": str}


# ==============================================================================
# Resilient HTTP Helper Functions (No Raw Tracebacks!)
# ==============================================================================

def _extract_error_message(response: requests.Response) -> str:
    """Safely extract a readable error message from a FastAPI error response."""
    try:
        data = response.json()
        if isinstance(data, dict) and "detail" in data:
            return str(data["detail"])
        return str(data)
    except ValueError:
        return response.text[:300] or f"HTTP {response.status_code}"


def api_request(
    method: str,
    path: str,
    *,
    json_body: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = HTTP_TIMEOUT_SECONDS,
) -> Tuple[Optional[requests.Response], Optional[str]]:
    """
    Wrapper around `requests.request` that catches network/connection failures.

    Returns:
        (response, error_message)
        - On success (HTTP round-trip completed): (Response, None)
        - On connection/timeout error:            (None, readable_error_str)
    """
    url = f"{API_BASE_URL}{path}"
    try:
        resp = requests.request(
            method=method,
            url=url,
            json=json_body,
            headers=headers,
            timeout=timeout,
        )
        return resp, None
    except requests.exceptions.ConnectionError:
        return (
            None,
            f"Cannot connect to TokenGate API at `{API_BASE_URL}`. "
            "Make sure the FastAPI backend is running on port 8000.",
        )
    except requests.exceptions.Timeout:
        return (
            None,
            f"Request to `{path}` timed out after {timeout}s.",
        )
    except requests.exceptions.RequestException as exc:
        return None, f"HTTP request error calling `{path}`: {exc}"


def fetch_tenants() -> Optional[List[Dict[str, Any]]]:
    """Fetch all tenants with masked keys and live 86400.0s daily stats."""
    resp, err = api_request("GET", "/api/tenants")
    if err:
        st.error(err)
        return None
    if resp.status_code != 200:
        st.error(f"Failed to load tenants (HTTP {resp.status_code}): {_extract_error_message(resp)}")
        return None
    return resp.json()


def check_backend_health() -> Tuple[bool, str]:
    """Quick health probe used in the sidebar status indicator."""
    resp, err = api_request("GET", "/health", timeout=3)
    if err:
        return False, "Disconnected"
    if resp.status_code == 200:
        data = resp.json()
        return True, f"OK (DB: {data.get('database', 'connected')})"
    return False, f"Unhealthy (HTTP {resp.status_code})"


# ==============================================================================
# Header & Sidebar
# ==============================================================================

st.title("TokenGate — LLM API Gateway & Observability")
st.caption(
    "Three-tier gateway protecting shared LLM API keys with per-tenant daily limits, "
    "SHA-256 prompt caching, bounded retries, and live observability."
)

with st.sidebar:
    st.subheader("System Status")
    st.code(f"API: {API_BASE_URL}", language="text")
    healthy, status_text = check_backend_health()
    if healthy:
        st.success(f"Backend: {status_text}")
    else:
        st.error(f"Backend: {status_text}")

    if st.button("Refresh Dashboard", use_container_width=True):
        st.rerun()

    st.divider()
    st.caption(
        "Tip: Use `mock_normal`, `mock_429`, or `mock_500` to run safe live demos "
        "without burning your real Gemini API quota."
    )


# ==============================================================================
# Main 3-Tab Layout
# ==============================================================================

tab_tenants, tab_playground, tab_observability = st.tabs(
    [
        "Tenants (CRUD)",
        "Playground & Load Test",
        "Observability & Daily Token Budget",
    ]
)


# ------------------------------------------------------------------------------
# TAB 1: Tenants (CRUD)
# ------------------------------------------------------------------------------
with tab_tenants:
    st.header("Tenant Management")
    st.write(
        "Each tenant gets a unique `tg_...` API key and an isolated 86400-second "
        "Requests Per Day (daily) quota. Full API keys are shown **only once** "
        "on creation and masked everywhere else."
    )

    # Show the most recently created full key clearly so the user can copy it.
    if st.session_state["last_created_key"]:
        created = st.session_state["last_created_key"]
        st.success(
            f"Tenant **{created['name']}** created! Copy its full API key now "
            "(it is also saved in this session for Tab 2 Playground):"
        )
        st.code(created["api_key"], language="text")
        if st.button("Dismiss key banner"):
            st.session_state["last_created_key"] = None
            st.rerun()

    # Create Tenant Form
    with st.expander("Create New Tenant", expanded=True):
        with st.form("create_tenant_form", clear_on_submit=True):
            col1, col2, col3 = st.columns([2, 1, 1])
            with col1:
                new_name = st.text_input("Tenant Name", placeholder="e.g. team-alpha")
            with col2:
                new_daily = st.number_input("daily Limit (per 86400s)", min_value=1, max_value=10000, value=5, step=1)
            with col3:
                st.write("")
                st.write("")
                new_active = st.checkbox("Active", value=True)

            submitted = st.form_submit_button("Create Tenant", type="primary")
            if submitted:
                if not new_name.strip():
                    st.warning("Please enter a non-empty tenant name.")
                else:
                    resp, err = api_request(
                        "POST",
                        "/api/tenants",
                        json_body={
                            "name": new_name.strip(),
                            "daily_limit": int(new_daily),
                            "is_active": new_active,
                        },
                    )
                    if err:
                        st.error(err)
                    elif resp.status_code == 201:
                        data = resp.json()
                        st.session_state["tenant_keys"][data["name"]] = data["api_key"]
                        st.session_state["last_created_key"] = {
                            "name": data["name"],
                            "api_key": data["api_key"],
                        }
                        st.rerun()
                    else:
                        st.error(
                            f"Could not create tenant (HTTP {resp.status_code}): "
                            f"{_extract_error_message(resp)}"
                        )

    st.subheader("Registered Tenants")
    tenants = fetch_tenants()
    if tenants is not None:
        if not tenants:
            st.info("No tenants registered yet. Create one above to get started.")
        else:
            # Build a clean summary DataFrame with masked keys and live daily usage.
            rows = []
            for t in tenants:
                rows.append(
                    {
                        "ID": t["id"],
                        "Name": t["name"],
                        "Masked API Key": t["masked_api_key"],
                        "daily Usage (86400s)": f"{t['daily_used_86400s']} / {t['daily_limit']}",
                        "Status": "Active" if t["is_active"] else "Paused",
                        "Total Requests": t["total_requests"],
                        "Cache Hits": t["cache_hits"],
                        "Errors": t["error_count"],
                    }
                )
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

            # Update / Kill-Switch / Delete controls
            st.subheader("Manage Tenant")
            tenant_map = {f"{t['name']} (ID {t['id']})": t for t in tenants}
            selected_label = st.selectbox("Select tenant to update or delete", list(tenant_map.keys()))
            selected_tenant = tenant_map[selected_label]

            m_col1, m_col2, m_col3, m_col4 = st.columns([2, 1, 1, 1])
            with m_col1:
                updated_daily = st.number_input(
                    "New daily Limit",
                    min_value=1,
                    max_value=10000,
                    value=int(selected_tenant["daily_limit"]),
                    step=1,
                    key=f"daily_input_{selected_tenant['id']}",
                )
            with m_col2:
                updated_active = st.checkbox(
                    "Is Active (Kill Switch)",
                    value=bool(selected_tenant["is_active"]),
                    key=f"active_input_{selected_tenant['id']}",
                )
            with m_col3:
                st.write("")
                st.write("")
                if st.button("Save Changes", use_container_width=True):
                    resp, err = api_request(
                        "PATCH",
                        f"/api/tenants/{selected_tenant['id']}",
                        json_body={
                            "daily_limit": int(updated_daily),
                            "is_active": updated_active,
                        },
                    )
                    if err:
                        st.error(err)
                    elif resp.status_code == 200:
                        st.success(f"Updated **{selected_tenant['name']}**.")
                        st.rerun()
                    else:
                        st.error(
                            f"Update failed (HTTP {resp.status_code}): "
                            f"{_extract_error_message(resp)}"
                        )
            with m_col4:
                st.write("")
                st.write("")
                if st.button("Delete Tenant", type="secondary", use_container_width=True):
                    resp, err = api_request("DELETE", f"/api/tenants/{selected_tenant['id']}")
                    if err:
                        st.error(err)
                    elif resp.status_code == 200:
                        st.session_state["tenant_keys"].pop(selected_tenant["name"], None)
                        st.success(f"Deleted **{selected_tenant['name']}**.")
                        st.rerun()
                    else:
                        st.error(
                            f"Delete failed (HTTP {resp.status_code}): "
                            f"{_extract_error_message(resp)}"
                        )


# ------------------------------------------------------------------------------
# TAB 2: Playground & One-Click Noisy Neighbor Load Test
# ------------------------------------------------------------------------------
with tab_playground:
    st.header("Prompt Playground")
    st.write(
        "Send a request through `POST /v1/generate` to verify authentication, "
        "SHA-256 caching (`X-Cache: MISS` vs `HIT`), retries, and error handling."
    )

    session_keys: Dict[str, str] = st.session_state["tenant_keys"]
    tenant_choices = list(session_keys.keys()) + ["(Paste API key manually)"]

    p_col1, p_col2 = st.columns(2)
    with p_col1:
        chosen_tenant = st.selectbox("Select Tenant (from this session)", tenant_choices)
        if chosen_tenant == "(Paste API key manually)":
            active_api_key = st.text_input("X-API-Key", type="password", placeholder="tg_...")
        else:
            active_api_key = session_keys[chosen_tenant]
            st.caption(f"Using session key for **{chosen_tenant}**.")
    with p_col2:
        upstream_mode = st.selectbox(
            "Upstream Mode",
            ["mock_normal", "live_gemini", "mock_429", "mock_500"],
            help="Use mock modes for safe demos; use live_gemini when GEMINI_API_KEY is set.",
        )
        model_name = st.text_input("Model", value="gemini-2.5-flash")

    prompt_text = st.text_area(
        "Prompt",
        value="Explain why a Token Bucket rate limiter scales better than a Sliding Window Log.",
        height=100,
    )
    bypass_cache = st.checkbox("Bypass Cache (force fresh upstream call)", value=False)

    if st.button("Send Request", type="primary"):
        if not active_api_key.strip():
            st.warning("Create a tenant in Tab 1 or paste a valid `X-API-Key`.")
        elif not prompt_text.strip():
            st.warning("Prompt cannot be empty.")
        else:
            with st.spinner("Calling /v1/generate ..."):
                t0 = time.perf_counter()
                resp, err = api_request(
                    "POST",
                    "/v1/generate",
                    headers={"X-API-Key": active_api_key.strip()},
                    json_body={
                        "prompt": prompt_text,
                        "model": model_name.strip() or "gemini-2.5-flash",
                        "bypass_cache": bypass_cache,
                        "upstream_mode": upstream_mode,
                    },
                    timeout=CLIENT_TIMEOUT_SECONDS,
                )
                elapsed_ms = (time.perf_counter() - t0) * 1000.0

            if err:
                st.error(err)
            else:
                x_cache = resp.headers.get("X-Cache", "N/A")
                retry_after = resp.headers.get("Retry-After")

                b1, b2, b3, b4 = st.columns(4)
                b1.metric("HTTP Status", resp.status_code)
                b2.metric("X-Cache", x_cache)
                b3.metric("Round-trip Latency", f"{elapsed_ms:.1f} ms")

                if resp.status_code == 200:
                    body = resp.json()
                    b4.metric("Est. Tokens", body.get("est_tokens", 0))
                    if x_cache == "HIT":
                        st.success("Cache HIT — returned instantly without calling upstream!")
                    else:
                        st.info(
                            f"Cache MISS — served from `{body.get('upstream_mode')}` "
                            f"(retries used: {body.get('retries_used', 0)})."
                        )
                    st.markdown("**Response:**")
                    st.write(body.get("response_text", ""))
                    st.caption(f"SHA-256 prompt_hash: `{body.get('prompt_hash', '')}`")
                elif resp.status_code == 429:
                    b4.metric("Retry-After", f"{retry_after}s" if retry_after else "—")
                    st.warning(f"Throttled (429 Too Many Requests): {_extract_error_message(resp)}")
                else:
                    b4.metric("Cached?", "No (Error)")
                    st.error(f"Request failed (HTTP {resp.status_code}): {_extract_error_message(resp)}")

    st.divider()

    # --- One-Click Noisy Neighbor Load Test ---
    st.header("One-Click Noisy Neighbor Load Test")
    st.write(
        "Automatically provisions two isolated demo tenants (Tenant A with **daily=2**, "
        "Tenant B with **daily=5**), fires a burst of **5 requests** as Tenant A "
        "(triggering `429 Too Many Requests`), then fires **1 request** as Tenant B "
        "to prove Tenant B stays `200 OK`."
    )

    burst_size = st.slider("Tenant A Burst Size", min_value=3, max_value=10, value=5)

    if st.button("Run Noisy Neighbor Load Test", type="primary"):
        run_tag = str(int(time.time()))[-4:]
        name_a = f"noisy-a-{run_tag}"
        name_b = f"quiet-b-{run_tag}"

        with st.spinner("Provisioning Tenant A & Tenant B and running burst..."):
            ra, err_a = api_request("POST", "/api/tenants", json_body={"name": name_a, "daily_limit": 2})
            rb, err_b = api_request("POST", "/api/tenants", json_body={"name": name_b, "daily_limit": 5})

            if err_a or err_b:
                st.error(err_a or err_b)
            elif ra.status_code != 201 or rb.status_code != 201:
                st.error("Failed to create demo tenants for load test.")
            else:
                key_a = ra.json()["api_key"]
                key_b = rb.json()["api_key"]
                st.session_state["tenant_keys"][name_a] = key_a
                st.session_state["tenant_keys"][name_b] = key_b

                results: List[Dict[str, Any]] = []

                # Fire burst from noisy Tenant A
                for i in range(1, burst_size + 1):
                    t0 = time.perf_counter()
                    r, r_err = api_request(
                        "POST",
                        "/v1/generate",
                        headers={"X-API-Key": key_a},
                        json_body={
                            "prompt": f"Noisy neighbor burst #{i}",
                            "model": "gemini-2.5-flash",
                            "upstream_mode": "mock_normal",
                        },
                    )
                    ms = (time.perf_counter() - t0) * 1000.0
                    # Note: Check `r is not None` (NOT `if r`), because `requests.Response`
                    # evaluates to False for HTTP status codes >= 400 such as 429!
                    if r is not None:
                        retry_hdr = r.headers.get("Retry-After")
                        retry_display = f"{retry_hdr}s" if retry_hdr else "—"
                        if r.status_code == 200:
                            outcome = "Allowed"
                        elif r.status_code == 429:
                            outcome = "Rate Limited (Blocked)"
                        else:
                            outcome = f"HTTP {r.status_code}: {_extract_error_message(r)}"
                        results.append(
                            {
                                "Tenant": f"{name_a} (daily=2)",
                                "Request #": i,
                                "Status": r.status_code,
                                "X-Cache": r.headers.get("X-Cache", "—"),
                                "Retry-After": retry_display,
                                "Latency (ms)": round(ms, 1),
                                "Outcome": outcome,
                            }
                        )
                    else:
                        results.append(
                            {
                                "Tenant": f"{name_a} (daily=2)",
                                "Request #": i,
                                "Status": "ERR",
                                "X-Cache": "—",
                                "Retry-After": "—",
                                "Latency (ms)": round(ms, 1),
                                "Outcome": r_err or "Connection Error",
                            }
                        )

                # Fire 1 request from quiet Tenant B
                t0 = time.perf_counter()
                r_b, r_b_err = api_request(
                    "POST",
                    "/v1/generate",
                    headers={"X-API-Key": key_b},
                    json_body={
                        "prompt": "Quiet neighbor health check",
                        "model": "gemini-2.5-flash",
                        "upstream_mode": "mock_normal",
                    },
                )
                ms_b = (time.perf_counter() - t0) * 1000.0
                if r_b is not None:
                    retry_b = r_b.headers.get("Retry-After")
                    retry_b_display = f"{retry_b}s" if retry_b else "—"
                    if r_b.status_code == 200:
                        outcome_b = "Isolated & Healthy!"
                    elif r_b.status_code == 429:
                        outcome_b = "Rate Limited (Blocked)"
                    else:
                        outcome_b = f"HTTP {r_b.status_code}: {_extract_error_message(r_b)}"
                    results.append(
                        {
                            "Tenant": f"{name_b} (daily=5)",
                            "Request #": 1,
                            "Status": r_b.status_code,
                            "X-Cache": r_b.headers.get("X-Cache", "—"),
                            "Retry-After": retry_b_display,
                            "Latency (ms)": round(ms_b, 1),
                            "Outcome": outcome_b,
                        }
                    )
                else:
                    results.append(
                        {
                            "Tenant": f"{name_b} (daily=5)",
                            "Request #": 1,
                            "Status": "ERR",
                            "X-Cache": "—",
                            "Retry-After": "—",
                            "Latency (ms)": round(ms_b, 1),
                            "Outcome": r_b_err or "Connection Error",
                        }
                    )

                st.dataframe(pd.DataFrame(results), use_container_width=True, hide_index=True)

                a_429s = sum(1 for row in results if name_a in row["Tenant"] and row["Status"] == 429)
                b_ok = any(name_b in row["Tenant"] and row["Status"] == 200 for row in results)
                if a_429s > 0 and b_ok:
                    st.success(
                        f"Noisy neighbor isolated: **{name_a}** had **{a_429s}** request(s) blocked "
                        f"with HTTP **429**, while **{name_b}** stayed **200 OK (Isolated & Healthy!)**."
                    )
                else:
                    st.warning("Unexpected load test outcome — inspect the table above.")


# ------------------------------------------------------------------------------
# TAB 3: Observability & Daily Token Budget
# ------------------------------------------------------------------------------
with tab_observability:
    st.header("Observability & Daily Token Budget")

    top_col1, top_col2 = st.columns([3, 1])
    with top_col1:
        daily_budget = st.number_input(
            "Daily Token Budget Target (est. tokens)",
            min_value=100,
            max_value=10_000_000,
            value=10_000,
            step=500,
        )
    with top_col2:
        st.write("")
        st.write("")
        if st.button("Flush Prompt Cache", type="secondary", use_container_width=True):
            resp, err = api_request("DELETE", "/api/cache")
            if err:
                st.error(err)
            elif resp.status_code == 200:
                removed = resp.json().get("entries_removed", 0)
                st.success(f"Flushed {removed} cached entries.")
                st.rerun()
            else:
                st.error(f"Flush failed (HTTP {resp.status_code}): {_extract_error_message(resp)}")

    metrics_resp, m_err = api_request("GET", "/api/metrics")
    if m_err:
        st.error(m_err)
    elif metrics_resp.status_code != 200:
        st.error(f"Failed to load metrics (HTTP {metrics_resp.status_code}): {_extract_error_message(metrics_resp)}")
    else:
        metrics = metrics_resp.json()
        recent_logs = metrics.get("recent_logs", [])

        # KPI Cards
        k1, k2, k3, k4, k5 = st.columns(5)
        k1.metric("Total Requests", metrics["total_requests"])
        k2.metric("Cache Hit %", f"{metrics['cache_hit_ratio_pct']:.1f}%")
        k3.metric("Avg Latency", f"{metrics['avg_latency_ms']:.1f} ms")
        k4.metric("Est. Tokens Saved", metrics["est_tokens_saved"])
        k5.metric("Est. API Calls Saved", metrics["est_api_calls_saved"])

        # Daily Token Budget Progress Bar
        # Total upstream tokens consumed ≈ tokens on non-cached 200 OK logs.
        tokens_consumed = sum(
            int(log["est_tokens"])
            for log in recent_logs
            if not log["cache_hit"] and log["status_code"] == 200
        )
        budget_ratio = min(1.0, tokens_consumed / daily_budget) if daily_budget > 0 else 0.0
        st.subheader("Daily Token Budget Utilization (recent window)")
        st.progress(
            budget_ratio,
            text=(
                f"Est. upstream tokens used: {tokens_consumed:,} / {daily_budget:,} "
                f"({budget_ratio * 100:.1f}%) — Errors logged: {metrics['error_count']}"
            ),
        )

        # Cached Entries Table
        st.subheader("Cached Prompts (SHA-256)")
        cache_resp, c_err = api_request("GET", "/api/cache")
        if c_err:
            st.warning(c_err)
        elif cache_resp.status_code == 200:
            cache_entries = cache_resp.json()
            if not cache_entries:
                st.info("Prompt cache is empty.")
            else:
                st.dataframe(pd.DataFrame(cache_entries), use_container_width=True, hide_index=True)

        # Recent Request Logs Table
        st.subheader("Recent Request Logs")
        if not recent_logs:
            st.info("No requests logged yet. Try Tab 2 Playground or the Load Test!")
        else:
            log_rows = []
            for log in recent_logs:
                ts_str = datetime.fromtimestamp(log["created_at"]).strftime("%H:%M:%S")
                log_rows.append(
                    {
                        "Time": ts_str,
                        "Tenant": log.get("tenant_name") or f"ID {log['tenant_id']}",
                        "Status": log["status_code"],
                        "Cache": "HIT" if log["cache_hit"] else "MISS",
                        "Latency (ms)": round(log["latency_ms"], 1),
                        "Est. Tokens": log["est_tokens"],
                        "Mode": log["upstream_mode"],
                        "Error": log.get("error_message") or "",
                    }
                )
            st.dataframe(pd.DataFrame(log_rows), use_container_width=True, hide_index=True)
