"""
TokenGate Tier 1 — Streamlit Developer Gateway Console (ui/app.py).

STRICT ARCHITECTURE RULE:
    This frontend ONLY communicates with the Tier 2 FastAPI REST API over HTTP
    using `API_BASE_URL`. It NEVER imports `sqlite3` or any `backend.*` module.

Deployment modes:
    - Mode A (local):          API_BASE_URL defaults to http://localhost:8000
      Run with: streamlit run ui/app.py --server.port 8501
    - Mode B (Docker Compose): API_BASE_URL is set to http://backend:8000
"""

from datetime import datetime
import html
import json
import os
import time
from typing import Any, Dict, List, Optional, Tuple

from dotenv import load_dotenv
import httpx
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

load_dotenv()

# ==============================================================================
# Configuration & Session State
# ==============================================================================

API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8000").rstrip("/")
CLIENT_TIMEOUT_SECONDS = float(os.getenv("UPSTREAM_TIMEOUT_SECONDS", "60.0")) + 15.0

st.set_page_config(
    page_title="TokenGate — Developer Gateway Console",
    page_icon="🛡️",
    layout="wide",
    initial_sidebar_state="expanded",
)

if "tenant_keys" not in st.session_state:
    st.session_state["tenant_keys"] = {}  # {tenant_name: unmasked_api_key}

if "last_created_key" not in st.session_state:
    st.session_state["last_created_key"] = None  # {"name": str, "api_key": str, "daily_limit": int}

if "last_generate_result" not in st.session_state:
    st.session_state["last_generate_result"] = None

if "last_proxy_result" not in st.session_state:
    st.session_state["last_proxy_result"] = None

if "last_load_test" not in st.session_state:
    st.session_state["last_load_test"] = None

if "confirm_flush_cache" not in st.session_state:
    st.session_state["confirm_flush_cache"] = False

if "proxy_method" not in st.session_state:
    st.session_state["proxy_method"] = "GET"
if "proxy_url" not in st.session_state:
    st.session_state["proxy_url"] = "https://jsonplaceholder.typicode.com/posts/1"
if "proxy_headers" not in st.session_state:
    st.session_state["proxy_headers"] = "{}"
if "proxy_body" not in st.session_state:
    st.session_state["proxy_body"] = ""
if "proxy_use_cache" not in st.session_state:
    st.session_state["proxy_use_cache"] = True


# ==============================================================================
# Custom 2026 SaaS Developer Console CSS (Vercel / Linear / Datadog Aesthetic)
# ==============================================================================

CUSTOM_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600&display=swap');

:root {
    --tg-bg: #070B14;
    --tg-surface: rgba(15, 23, 42, 0.54);
    --tg-surface-elevated: rgba(22, 31, 49, 0.68);
    --tg-border: rgba(255, 255, 255, 0.10);
    --tg-border-hover: rgba(45, 212, 191, 0.52);
    --tg-highlight: inset 0 1px 0 rgba(255, 255, 255, 0.08);
    --tg-text: #F8FAFC;
    --tg-muted: #94A3B8;
    --tg-accent: #14B8A6;
    --tg-accent-text: #5EEAD4;
    --tg-code-bg: #0B0F19;
    --tg-ok-text: #34D399;
    --tg-err-text: #FB7185;
    --tg-emerald: #10B981;
    --tg-amber: #F59E0B;
    --tg-rose: #F43F5E;
    --tg-crimson: #EF4444;
    --tg-slate: #64748B;
}

/* Base typography & ambient glowing backdrop */
html, body, [class*="css"] {
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
}

.stApp {
    background-color: var(--tg-bg);
    background-image:
        radial-gradient(ellipse 55% 42% at 10% 4%, rgba(20, 184, 166, 0.18), transparent 62%),
        radial-gradient(ellipse 50% 38% at 90% 8%, rgba(56, 189, 248, 0.14), transparent 60%),
        radial-gradient(ellipse 46% 36% at 52% 96%, rgba(99, 102, 241, 0.13), transparent 62%),
        radial-gradient(circle at 75% 58%, rgba(20, 184, 166, 0.07), transparent 45%);
    background-attachment: fixed;
    color: var(--tg-text);
}

/* Hide default Streamlit clutter & tighten top padding */
header[data-testid="stHeader"] {
    display: none !important;
    background: transparent !important;
    height: 0px !important;
    min-height: 0px !important;
}

#MainMenu, footer, .stDeployButton, [data-testid="stDecoration"], [data-testid="stToolbar"] {
    display: none !important;
    visibility: hidden !important;
}

/* Collapse zero-height components.v1.html iframe container */
[data-testid="stElementContainer"]:has(iframe[height="0"]) {
    display: none !important;
    margin: 0 !important;
    padding: 0 !important;
}

.block-container {
    padding-top: 1rem !important;
    padding-bottom: 2.5rem !important;
    max-width: 1440px;
}

/* Sidebar styling — frosted glass */
[data-testid="stSidebar"] {
    background: linear-gradient(180deg, rgba(11, 17, 32, 0.72) 0%, rgba(7, 11, 20, 0.80) 100%) !important;
    backdrop-filter: blur(22px) saturate(160%);
    -webkit-backdrop-filter: blur(22px) saturate(160%);
    border-right: 1px solid rgba(255, 255, 255, 0.09);
    box-shadow: 4px 0 32px rgba(0, 0, 0, 0.35);
}

[data-testid="stSidebar"] .block-container {
    padding-top: 1.25rem !important;
}

/* Monospace helpers */
.tg-mono, code, pre {
    font-family: 'JetBrains Mono', ui-monospace, SFMono-Regular, monospace !important;
}

/* Top header bar — translucent glass with teal aura */
.tg-topbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
    padding: 0.95rem 1.3rem;
    margin-bottom: 1.15rem;
    background: linear-gradient(135deg, rgba(15, 23, 42, 0.62) 0%, rgba(17, 24, 39, 0.44) 100%);
    border: 1px solid rgba(255, 255, 255, 0.11);
    border-radius: 14px;
    backdrop-filter: blur(20px) saturate(170%);
    -webkit-backdrop-filter: blur(20px) saturate(170%);
    box-shadow:
        var(--tg-highlight),
        0 10px 36px rgba(0, 0, 0, 0.35),
        0 0 28px rgba(20, 184, 166, 0.10);
}

.tg-brand-row {
    display: flex;
    align-items: center;
    gap: 0.75rem;
}

.tg-logo-mark {
    width: 34px;
    height: 34px;
    border-radius: 9px;
    background: linear-gradient(135deg, #2DD4BF 0%, #0EA5E9 100%);
    display: flex;
    align-items: center;
    justify-content: center;
    font-weight: 700;
    font-size: 0.95rem;
    color: #041016;
    font-family: 'JetBrains Mono', monospace;
    box-shadow:
        0 0 22px rgba(20, 184, 166, 0.55),
        0 0 42px rgba(14, 165, 233, 0.25),
        inset 0 1px 1px rgba(255, 255, 255, 0.55);
    flex-shrink: 0;
}

.tg-title {
    font-size: 1.22rem;
    font-weight: 700;
    letter-spacing: -0.02em;
    color: var(--tg-text);
    line-height: 1.15;
}

.tg-subtitle {
    font-size: 0.8rem;
    color: var(--tg-muted);
    margin-top: 2px;
}

/* Live pulsing status pill */
@keyframes tg-pulse {
    0% { box-shadow: 0 0 0 0 rgba(16, 185, 129, 0.65); }
    70% { box-shadow: 0 0 0 7px rgba(16, 185, 129, 0); }
    100% { box-shadow: 0 0 0 0 rgba(16, 185, 129, 0); }
}

@keyframes tg-pulse-err {
    0% { box-shadow: 0 0 0 0 rgba(244, 63, 94, 0.65); }
    70% { box-shadow: 0 0 0 7px rgba(244, 63, 94, 0); }
    100% { box-shadow: 0 0 0 0 rgba(244, 63, 94, 0); }
}

.tg-status-pill {
    display: inline-flex;
    align-items: center;
    gap: 0.45rem;
    padding: 0.36rem 0.78rem;
    border-radius: 999px;
    font-size: 0.76rem;
    font-weight: 600;
    letter-spacing: 0.01em;
    white-space: nowrap;
}

.tg-status-online {
    color: #34D399;
    background: rgba(16, 185, 129, 0.14);
    border: 1px solid rgba(52, 211, 153, 0.38);
    backdrop-filter: blur(10px);
    box-shadow: 0 0 18px rgba(16, 185, 129, 0.18);
}

.tg-status-offline {
    color: #FB7185;
    background: rgba(244, 63, 94, 0.14);
    border: 1px solid rgba(251, 113, 133, 0.38);
    backdrop-filter: blur(10px);
    box-shadow: 0 0 18px rgba(244, 63, 94, 0.18);
}

.tg-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    display: inline-block;
}

.tg-dot-online {
    background: #10B981;
    animation: tg-pulse 2s infinite;
}

.tg-dot-offline {
    background: #F43F5E;
    animation: tg-pulse-err 2s infinite;
}

/* KPI Cards — frosted glass with hover glow */
.tg-kpi-card {
    background: linear-gradient(155deg, rgba(22, 32, 52, 0.58) 0%, rgba(11, 17, 32, 0.44) 100%);
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 14px;
    padding: 0.98rem 1.08rem;
    backdrop-filter: blur(18px) saturate(160%);
    -webkit-backdrop-filter: blur(18px) saturate(160%);
    box-shadow: var(--tg-highlight), 0 8px 24px rgba(0, 0, 0, 0.28);
    transition: transform 0.2s ease, border-color 0.2s ease, box-shadow 0.2s ease;
    height: 100%;
}

.tg-kpi-card:hover {
    transform: translateY(-3px);
    border-color: var(--tg-border-hover);
    box-shadow:
        var(--tg-highlight),
        0 14px 32px rgba(0, 0, 0, 0.42),
        0 0 24px rgba(20, 184, 166, 0.18);
}

.tg-kpi-label {
    font-size: 0.72rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--tg-muted);
    margin-bottom: 0.45rem;
}

.tg-kpi-value {
    font-family: 'JetBrains Mono', monospace;
    font-size: 1.48rem;
    font-weight: 600;
    color: var(--tg-text);
    line-height: 1.15;
    text-shadow: 0 0 18px rgba(45, 212, 191, 0.16);
}

.tg-kpi-sub {
    font-size: 0.73rem;
    color: #7A8BA3;
    margin-top: 0.3rem;
}

/* Generic Card Surface */
.tg-card {
    background: linear-gradient(155deg, rgba(22, 32, 52, 0.56) 0%, rgba(11, 17, 32, 0.42) 100%);
    border: 1px solid var(--tg-border);
    border-radius: 14px;
    padding: 1rem 1.15rem;
    margin-bottom: 0.85rem;
    backdrop-filter: blur(18px) saturate(160%);
    -webkit-backdrop-filter: blur(18px) saturate(160%);
    box-shadow: var(--tg-highlight), 0 8px 26px rgba(0, 0, 0, 0.28);
    transition: border-color 0.18s ease, box-shadow 0.18s ease;
}

.tg-card:hover {
    border-color: rgba(45, 212, 191, 0.35);
    box-shadow: var(--tg-highlight), 0 10px 30px rgba(0, 0, 0, 0.36), 0 0 20px rgba(20, 184, 166, 0.10);
}

.tg-card-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.5rem;
    margin-bottom: 0.6rem;
}

.tg-card-title {
    font-size: 0.95rem;
    font-weight: 600;
    color: var(--tg-text);
}

.tg-section-title {
    font-size: 0.8rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.07em;
    color: var(--tg-muted);
    margin: 0.25rem 0 0.6rem 0;
}

/* Pill Badges */
.tg-badge {
    display: inline-flex;
    align-items: center;
    gap: 0.3rem;
    padding: 0.18rem 0.55rem;
    border-radius: 999px;
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.71rem;
    font-weight: 600;
    letter-spacing: 0.03em;
    border: 1px solid transparent;
    white-space: nowrap;
}

.tg-badge-emerald {
    color: #34D399;
    background: rgba(16, 185, 129, 0.14);
    border-color: rgba(52, 211, 153, 0.36);
    box-shadow: 0 0 12px rgba(16, 185, 129, 0.18);
}

.tg-badge-amber {
    color: #FBBF24;
    background: rgba(245, 158, 11, 0.14);
    border-color: rgba(251, 191, 36, 0.36);
    box-shadow: 0 0 12px rgba(245, 158, 11, 0.16);
}

.tg-badge-slate {
    color: #CBD5E1;
    background: rgba(100, 116, 139, 0.18);
    border-color: rgba(148, 163, 184, 0.28);
}

.tg-badge-rose {
    color: #FB7185;
    background: rgba(244, 63, 94, 0.16);
    border-color: rgba(251, 113, 133, 0.38);
    box-shadow: 0 0 12px rgba(244, 63, 94, 0.20);
}

.tg-badge-crimson {
    color: #F87171;
    background: rgba(239, 68, 68, 0.18);
    border-color: rgba(248, 113, 113, 0.42);
    box-shadow: 0 0 14px rgba(239, 68, 68, 0.22);
}

.tg-badge-teal {
    color: #2DD4BF;
    background: rgba(20, 184, 166, 0.14);
    border-color: rgba(45, 212, 191, 0.36);
    box-shadow: 0 0 12px rgba(20, 184, 166, 0.18);
}

/* Styled alert banners — tinted frosted glass */
.tg-alert {
    padding: 0.8rem 1rem;
    border-radius: 11px;
    font-size: 0.85rem;
    line-height: 1.45;
    margin: 0.5rem 0 0.85rem 0;
    border: 1px solid var(--tg-border);
    backdrop-filter: blur(14px) saturate(140%);
    -webkit-backdrop-filter: blur(14px) saturate(140%);
    box-shadow: var(--tg-highlight);
}

.tg-alert-success {
    background: rgba(16, 185, 129, 0.10);
    border-color: rgba(52, 211, 153, 0.32);
    color: #A7F3D0;
    box-shadow: var(--tg-highlight), 0 0 18px rgba(16, 185, 129, 0.10);
}

.tg-alert-warning {
    background: rgba(245, 158, 11, 0.10);
    border-color: rgba(251, 191, 36, 0.32);
    color: #FDE68A;
    box-shadow: var(--tg-highlight), 0 0 18px rgba(245, 158, 11, 0.09);
}

.tg-alert-error {
    background: rgba(244, 63, 94, 0.11);
    border-color: rgba(251, 113, 133, 0.36);
    color: #FECDD3;
    box-shadow: var(--tg-highlight), 0 0 18px rgba(244, 63, 94, 0.12);
}

.tg-alert-info {
    background: rgba(20, 184, 166, 0.10);
    border-color: rgba(45, 212, 191, 0.30);
    color: #99F6E4;
    box-shadow: var(--tg-highlight), 0 0 18px rgba(20, 184, 166, 0.10);
}

/* Tenant quota progress bar */
.tg-quota-track {
    width: 100%;
    height: 7px;
    background: rgba(255, 255, 255, 0.07);
    border-radius: 999px;
    overflow: hidden;
    margin: 0.4rem 0 0.5rem 0;
}

.tg-quota-fill {
    height: 100%;
    border-radius: 999px;
    transition: width 0.25s ease;
}

/* Metadata row inside response panels */
.tg-meta-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(115px, 1fr));
    gap: 0.6rem;
    margin: 0.7rem 0;
}

.tg-meta-item {
    background: rgba(255, 255, 255, 0.025);
    border: 1px solid var(--tg-border);
    border-radius: 8px;
    padding: 0.5rem 0.7rem;
}

.tg-meta-k {
    font-size: 0.68rem;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--tg-muted);
    margin-bottom: 0.2rem;
}

.tg-meta-v {
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.85rem;
    font-weight: 600;
    color: var(--tg-text);
}

/* Sidebar compact pill & key rows */
.tg-url-pill {
    font-family: 'JetBrains Mono', monospace;
    font-size: 0.72rem;
    color: #5EEAD4;
    background: rgba(20, 184, 166, 0.11);
    border: 1px solid rgba(45, 212, 191, 0.32);
    border-radius: 8px;
    padding: 0.42rem 0.62rem;
    word-break: break-all;
    margin: 0.35rem 0 0.6rem 0;
    backdrop-filter: blur(10px);
    box-shadow: 0 0 14px rgba(20, 184, 166, 0.12);
}

.tg-session-key-item {
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 8px;
    padding: 0.42rem 0.6rem;
    margin-bottom: 0.4rem;
    font-size: 0.76rem;
    backdrop-filter: blur(10px);
    transition: border-color 0.15s ease;
}

.tg-session-key-item:hover {
    border-color: rgba(45, 212, 191, 0.38);
}

/* Tabs polish */
.stTabs [data-baseweb="tab-list"] {
    gap: 0.35rem;
    border-bottom: 1px solid rgba(255, 255, 255, 0.09);
    padding-bottom: 0.15rem;
    margin-bottom: 0.9rem;
}

.stTabs [data-baseweb="tab"] {
    background: transparent;
    border-radius: 8px 8px 0 0;
    padding: 0.55rem 0.95rem;
    color: var(--tg-muted);
    font-weight: 500;
    font-size: 0.88rem;
    transition: color 0.15s ease, background 0.15s ease;
}

.stTabs [aria-selected="true"] {
    color: var(--tg-text) !important;
    background: rgba(20, 184, 166, 0.11) !important;
    box-shadow: inset 0 -2px 0 #14B8A6, 0 -2px 16px rgba(20, 184, 166, 0.14);
}

/* Buttons polish */
.stButton > button, .stFormSubmitButton > button {
    border-radius: 9px;
    font-weight: 500;
    background: rgba(15, 23, 42, 0.52);
    border: 1px solid rgba(255, 255, 255, 0.11);
    backdrop-filter: blur(12px);
    transition: border-color 0.18s ease, box-shadow 0.18s ease, transform 0.12s ease;
}

.stButton > button:hover, .stFormSubmitButton > button:hover {
    border-color: rgba(45, 212, 191, 0.58);
    box-shadow: 0 0 18px rgba(20, 184, 166, 0.22);
    transform: translateY(-1px);
}

.stButton > button[kind="primary"], .stFormSubmitButton > button[kind="primary"] {
    background: linear-gradient(135deg, #14B8A6 0%, #0D9488 100%);
    color: #031517;
    border: 1px solid rgba(94, 234, 212, 0.45);
    box-shadow: 0 0 22px rgba(20, 184, 166, 0.30), inset 0 1px 0 rgba(255, 255, 255, 0.35);
    font-weight: 600;
}

.stButton > button[kind="primary"]:hover, .stFormSubmitButton > button[kind="primary"]:hover {
    box-shadow: 0 0 30px rgba(20, 184, 166, 0.48), inset 0 1px 0 rgba(255, 255, 255, 0.45);
}

/* Text inputs / textareas / code blocks */
.stTextInput input, .stTextArea textarea, .stNumberInput input {
    background-color: rgba(8, 13, 25, 0.62) !important;
    border: 1px solid rgba(255, 255, 255, 0.10) !important;
    border-radius: 9px !important;
    color: var(--tg-text) !important;
    backdrop-filter: blur(10px);
    transition: border-color 0.16s ease, box-shadow 0.16s ease;
}

.stTextInput input:focus, .stTextArea textarea:focus, .stNumberInput input:focus {
    border-color: rgba(45, 212, 191, 0.58) !important;
    box-shadow: 0 0 0 3px rgba(20, 184, 166, 0.14), 0 0 16px rgba(20, 184, 166, 0.16) !important;
}

.stTextArea textarea {
    font-family: 'JetBrains Mono', monospace !important;
    font-size: 0.82rem !important;
}

/* Containers with borders — frosted glass panels */
[data-testid="stVerticalBlockBorderWrapper"] {
    background: linear-gradient(155deg, rgba(17, 24, 39, 0.56) 0%, rgba(11, 17, 32, 0.42) 100%) !important;
    border: 1px solid rgba(255, 255, 255, 0.10) !important;
    border-radius: 14px !important;
    backdrop-filter: blur(18px) saturate(160%);
    -webkit-backdrop-filter: blur(18px) saturate(160%);
    box-shadow: var(--tg-highlight), 0 10px 30px rgba(0, 0, 0, 0.30);
}

/* DataFrames */
[data-testid="stDataFrame"] {
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 12px;
    overflow: hidden;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.28);
}

/* Load test styled HTML table — frosted glass */
.tg-table-wrap {
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 12px;
    overflow-x: auto;
    background: rgba(15, 23, 42, 0.50);
    backdrop-filter: blur(16px) saturate(150%);
    -webkit-backdrop-filter: blur(16px) saturate(150%);
    box-shadow: var(--tg-highlight), 0 8px 24px rgba(0, 0, 0, 0.28);
    margin: 0.65rem 0;
}

.tg-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.82rem;
}

.tg-table th {
    text-align: left;
    padding: 0.62rem 0.8rem;
    font-size: 0.7rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--tg-muted);
    background: rgba(255, 255, 255, 0.025);
    border-bottom: 1px solid var(--tg-border);
}

.tg-table td {
    padding: 0.56rem 0.8rem;
    border-bottom: 1px solid rgba(255, 255, 255, 0.045);
    color: var(--tg-text);
    vertical-align: middle;
}

.tg-table tr:last-child td {
    border-bottom: none;
}

.tg-table tr.tg-row-429 {
    background: rgba(244, 63, 94, 0.07);
}

.tg-table tr.tg-row-ok {
    background: rgba(16, 185, 129, 0.05);
}
</style>
"""

st.markdown(CUSTOM_CSS, unsafe_allow_html=True)

# Ambient mouse pointer glow + ColorOS-style click ripple (non-buttons only)
_orb_color = "rgba(20, 184, 166, 0.14)"
_ripple_border = "rgba(45, 212, 191, 0.62)"
_ripple_glow = "rgba(20, 184, 166, 0.34)"

FX_SCRIPT = f"""
<script>
(function() {{
    const pWin = window.parent;
    const pDoc = pWin.document;

    pWin.__tgFxTheme = {{
        orb: "{_orb_color}",
        rippleBorder: "{_ripple_border}",
        rippleGlow: "{_ripple_glow}"
    }};

    const existingOrb = pDoc.getElementById("tg-pointer-glow");
    if (existingOrb) {{
        existingOrb.style.background =
            "radial-gradient(circle, " + pWin.__tgFxTheme.orb + " 0%, transparent 68%)";
    }}

    if (pWin.__tgFxInit) return;
    pWin.__tgFxInit = true;

    const styleEl = pDoc.createElement("style");
    styleEl.id = "tg-fx-styles";
    styleEl.textContent = `
        @keyframes tg-coloros-ripple {{
            0% {{
                transform: translate(-50%, -50%) scale(0.15);
                opacity: 0.75;
            }}
            100% {{
                transform: translate(-50%, -50%) scale(2.2);
                opacity: 0;
            }}
        }}
        .tg-click-ripple {{
            position: fixed;
            width: 72px;
            height: 72px;
            border-radius: 50%;
            pointer-events: none;
            z-index: 999999;
            background: transparent;
            border: 1.5px solid rgba(45, 212, 191, 0.62);
            animation: tg-coloros-ripple 480ms cubic-bezier(0.22, 1, 0.36, 1) forwards;
            will-change: transform, opacity;
        }}
    `;
    pDoc.head.appendChild(styleEl);

    const orb = pDoc.createElement("div");
    orb.id = "tg-pointer-glow";
    orb.style.cssText =
        "position:fixed;top:0;left:0;width:260px;height:260px;border-radius:50%;" +
        "pointer-events:none;z-index:999998;transform:translate3d(-999px,-999px,0);" +
        "transition:opacity 0.25s ease;will-change:transform;opacity:0;" +
        "background:radial-gradient(circle, " + pWin.__tgFxTheme.orb + " 0%, transparent 68%);";
    pDoc.body.appendChild(orb);

    pDoc.addEventListener("mousemove", function(e) {{
        orb.style.opacity = "1";
        orb.style.transform = "translate3d(" + (e.clientX - 130) + "px, " + (e.clientY - 130) + "px, 0)";
    }}, {{ passive: true }});

    pDoc.addEventListener("mouseleave", function() {{
        orb.style.opacity = "0";
    }}, {{ passive: true }});

    pDoc.addEventListener("pointerdown", function(e) {{
        if (e.target && e.target.closest && e.target.closest('button, [role="button"], a, input, textarea, select, [data-baseweb="tab"]')) {{
            return;
        }}
        const ripple = pDoc.createElement("div");
        ripple.className = "tg-click-ripple";
        const theme = pWin.__tgFxTheme || {{
            rippleBorder: "rgba(45, 212, 191, 0.62)",
            rippleGlow: "rgba(20, 184, 166, 0.34)"
        }};
        ripple.style.left = e.clientX + "px";
        ripple.style.top = e.clientY + "px";
        ripple.style.borderColor = theme.rippleBorder;
        ripple.style.boxShadow = "0 0 18px " + theme.rippleGlow + ", inset 0 0 10px " + theme.rippleGlow;
        pDoc.body.appendChild(ripple);
        ripple.addEventListener("animationend", function() {{
            ripple.remove();
        }});
    }}, {{ passive: true }});
}})();
</script>
"""

components.html(FX_SCRIPT, height=0, width=0)


# ==============================================================================
# Reusable HTML Badge, KPI & Alert Helpers
# ==============================================================================

def badge_cache(x_cache: str) -> str:
    val = (x_cache or "N/A").upper()
    if val == "HIT":
        cls = "tg-badge-emerald"
    elif val == "MISS":
        cls = "tg-badge-amber"
    else:
        cls = "tg-badge-slate"
    return f'<span class="tg-badge {cls}">X-CACHE: {html.escape(val)}</span>'


def badge_status(code: Any) -> str:
    try:
        num = int(code)
    except (TypeError, ValueError):
        return f'<span class="tg-badge tg-badge-crimson">{html.escape(str(code))}</span>'
    if 200 <= num < 300:
        cls = "tg-badge-emerald"
    elif num == 429:
        cls = "tg-badge-rose"
    elif 400 <= num < 500:
        cls = "tg-badge-amber"
    elif num >= 500:
        cls = "tg-badge-crimson"
    else:
        cls = "tg-badge-slate"
    return f'<span class="tg-badge {cls}">{num}</span>'


def badge_tenant(is_active: bool) -> str:
    if is_active:
        return '<span class="tg-badge tg-badge-emerald">ACTIVE</span>'
    return '<span class="tg-badge tg-badge-rose">PAUSED</span>'


def render_kpi_card(label: str, value: Any, subtitle: str = "") -> None:
    sub_html = f'<div class="tg-kpi-sub">{html.escape(subtitle)}</div>' if subtitle else ""
    st.markdown(
        f'<div class="tg-kpi-card">'
        f'<div class="tg-kpi-label">{html.escape(label)}</div>'
        f'<div class="tg-kpi-value">{html.escape(str(value))}</div>'
        f'{sub_html}'
        f'</div>',
        unsafe_allow_html=True,
    )


def render_latency_svg_chart(recent_logs: List[Dict[str, Any]]) -> None:
    """Pure inline SVG area/line chart (avoids altair/Python 3.14 TypedDict bug)."""
    ordered = list(reversed(recent_logs))
    if not ordered:
        return

    latencies = [max(0.0, float(log.get("latency_ms", 0.0))) for log in ordered]
    max_lat = max(max(latencies), 1.0)
    # Round top axis slightly up for clean gridlines
    y_max = max_lat * 1.15

    w, h = 680, 210
    pad_l, pad_r, pad_t, pad_b = 54, 18, 18, 30
    plot_w = w - pad_l - pad_r
    plot_h = h - pad_t - pad_b
    n = len(ordered)

    def x_pos(i: int) -> float:
        return pad_l + (plot_w / 2.0 if n == 1 else (i / (n - 1)) * plot_w)

    def y_pos(val: float) -> float:
        return pad_t + plot_h - (val / y_max) * plot_h

    grid_stroke = "rgba(255,255,255,0.07)"
    axis_fill = "#64748B"
    dot_stroke = "#0B0F19"
    line_color = "#2DD4BF"
    grad_start = "0.38"
    panel_bg = "linear-gradient(155deg, rgba(17,24,39,0.56) 0%, rgba(11,17,32,0.42) 100%)"
    panel_border = "rgba(255,255,255,0.10)"
    panel_shadow = "inset 0 1px 0 rgba(255,255,255,0.08), 0 10px 30px rgba(0,0,0,0.30)"

    # Horizontal gridlines + Y labels
    grid_parts = []
    for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
        gv = y_max * frac
        gy = y_pos(gv)
        grid_parts.append(
            f'<line x1="{pad_l}" y1="{gy:.1f}" x2="{w - pad_r}" y2="{gy:.1f}" '
            f'stroke="{grid_stroke}" stroke-width="1"/>'
            f'<text x="{pad_l - 8}" y="{gy + 3.5:.1f}" text-anchor="end" '
            f'fill="{axis_fill}" font-family="JetBrains Mono, monospace" font-size="10">'
            f'{gv:.0f}</text>'
        )

    pts = [(x_pos(i), y_pos(lat)) for i, lat in enumerate(latencies)]
    line_d = " ".join(f"{'M' if i == 0 else 'L'} {px:.1f} {py:.1f}" for i, (px, py) in enumerate(pts))
    area_d = f"{line_d} L {pts[-1][0]:.1f} {pad_t + plot_h:.1f} L {pts[0][0]:.1f} {pad_t + plot_h:.1f} Z"

    # Data point circles with hover tooltips
    dot_parts = []
    for i, (px, py) in enumerate(pts):
        log = ordered[i]
        ts_str = datetime.fromtimestamp(float(log["created_at"])).strftime("%H:%M:%S")
        code = int(log.get("status_code", 200))
        cache_lbl = "HIT" if log.get("cache_hit") else "MISS"
        dot_color = "#10B981" if (200 <= code < 300 and cache_lbl == "HIT") else (
            line_color if 200 <= code < 300 else ("#F43F5E" if code == 429 else "#F59E0B")
        )
        tip = html.escape(f"{ts_str} • {latencies[i]:.1f} ms • HTTP {code} • {cache_lbl}")
        dot_parts.append(
            f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3.4" fill="{dot_color}" '
            f'stroke="{dot_stroke}" stroke-width="1.2"><title>{tip}</title></circle>'
        )

    # Sparse X-axis timestamp labels (first, middle, last)
    label_indices = sorted({0, n // 2, n - 1}) if n > 2 else list(range(n))
    x_labels = []
    for i in label_indices:
        ts_short = datetime.fromtimestamp(float(ordered[i]["created_at"])).strftime("%H:%M:%S")
        x_labels.append(
            f'<text x="{pts[i][0]:.1f}" y="{h - 8}" text-anchor="middle" '
            f'fill="{axis_fill}" font-family="JetBrains Mono, monospace" font-size="10">'
            f'{ts_short}</text>'
        )

    svg_html = (
        f'<div style="background:{panel_bg};'
        f'border:1px solid {panel_border};border-radius:14px;'
        'padding:0.75rem 0.9rem 0.45rem 0.9rem;'
        'backdrop-filter:blur(18px) saturate(160%);-webkit-backdrop-filter:blur(18px) saturate(160%);'
        f'box-shadow:{panel_shadow};">'
        f'<svg viewBox="0 0 {w} {h}" width="100%" height="220" preserveAspectRatio="xMidYMid meet">'
        '<defs>'
        '<linearGradient id="tgAreaGrad" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0%" stop-color="{line_color}" stop-opacity="{grad_start}"/>'
        f'<stop offset="100%" stop-color="{line_color}" stop-opacity="0.02"/>'
        '</linearGradient>'
        '<filter id="tgLineGlow" x="-20%" y="-20%" width="140%" height="140%">'
        '<feGaussianBlur stdDeviation="2.5" result="blur"/>'
        '<feMerge><feMergeNode in="blur"/><feMergeNode in="SourceGraphic"/></feMerge>'
        '</filter>'
        '</defs>'
        f'{"".join(grid_parts)}'
        f'<path d="{area_d}" fill="url(#tgAreaGrad)"/>'
        f'<path d="{line_d}" fill="none" stroke="{line_color}" stroke-width="2.2" '
        f'stroke-linejoin="round" stroke-linecap="round" filter="url(#tgLineGlow)"/>'
        f'{"".join(dot_parts)}'
        f'{"".join(x_labels)}'
        '</svg>'
        '</div>'
    )
    st.markdown(svg_html, unsafe_allow_html=True)


def render_alert(kind: str, message: str, title: str = "") -> None:
    cls_map = {
        "success": "tg-alert-success",
        "warning": "tg-alert-warning",
        "error": "tg-alert-error",
        "info": "tg-alert-info",
    }
    cls = cls_map.get(kind, "tg-alert-info")
    prefix = f"<strong>{html.escape(title)}:</strong> " if title else ""
    st.markdown(
        f'<div class="tg-alert {cls}">{prefix}{html.escape(message)}</div>',
        unsafe_allow_html=True,
    )


def mask_key_local(api_key: str) -> str:
    if len(api_key) <= 10:
        return api_key[:4] + "..."
    return f"{api_key[:7]}...{api_key[-4:]}"


def extract_error_message(response: httpx.Response) -> str:
    try:
        data = response.json()
        if isinstance(data, dict) and "detail" in data:
            return str(data["detail"])
        return json.dumps(data)
    except ValueError:
        return (response.text or "").strip()[:400] or f"HTTP {response.status_code}"


def render_http_error_banner(status_code: int, detail: str, retry_after: Optional[str] = None) -> None:
    label_map = {
        400: "400 Bad Request",
        401: "401 Unauthorized",
        403: "403 Forbidden",
        404: "404 Not Found",
        422: "422 Validation Error",
        429: "429 Too Many Requests",
        500: "500 Internal Server Error",
        502: "502 Bad Gateway",
        503: "503 Service Unavailable",
    }
    title = label_map.get(status_code, f"HTTP {status_code}")
    extra = f" (Retry-After: {retry_after}s)" if retry_after else ""
    kind = "warning" if status_code in (400, 422, 429) else "error"
    render_alert(kind, f"{detail}{extra}", title=title)


# ==============================================================================
# Resilient httpx Client Wrapper (Zero Raw Tracebacks)
# ==============================================================================

def api_request(
    method: str,
    path: str,
    *,
    json_body: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 15.0,
) -> Tuple[Optional[httpx.Response], Optional[str]]:
    url = f"{API_BASE_URL}{path}"
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.request(
                method=method,
                url=url,
                json=json_body,
                headers=headers,
            )
        return resp, None
    except httpx.TimeoutException:
        return (
            None,
            f"Request to {path} timed out after {timeout:.0f}s. "
            "The upstream service may be slow or retrying.",
        )
    except httpx.ConnectError:
        return (
            None,
            f"Unable to reach TokenGate API at {API_BASE_URL}. "
            "Verify the FastAPI backend is running and accessible.",
        )
    except httpx.HTTPError as exc:
        return None, f"HTTP transport error while calling {path}: {exc}"


def check_backend_health() -> Tuple[bool, str]:
    resp, err = api_request("GET", "/health", timeout=3.0)
    if err or resp is None:
        return False, "Disconnected"
    if resp.status_code == 200:
        try:
            db_state = resp.json().get("database", "connected")
        except ValueError:
            db_state = "connected"
        return True, f"Connected ({db_state})"
    return False, f"Unhealthy (HTTP {resp.status_code})"


def fetch_tenants() -> Optional[List[Dict[str, Any]]]:
    resp, err = api_request("GET", "/api/tenants")
    if err or resp is None:
        render_alert("error", err or "Connection failed.", title="Backend Unreachable")
        return None
    if resp.status_code != 200:
        render_http_error_banner(resp.status_code, extract_error_message(resp))
        return None
    return resp.json()


def render_tenant_key_selector(key_prefix: str) -> str:
    """Shared selector allowing session tenants or a manually pasted X-API-Key."""
    session_keys: Dict[str, str] = st.session_state["tenant_keys"]
    manual_opt = "Paste API key manually"
    options = list(session_keys.keys()) + [manual_opt]
    chosen = st.selectbox(
        "Tenant / API Key",
        options,
        key=f"{key_prefix}_tenant_select",
        help="Tenants created in this browser session appear here automatically.",
    )
    if chosen == manual_opt:
        return st.text_input(
            "X-API-Key",
            type="password",
            placeholder="tg_...",
            key=f"{key_prefix}_manual_key",
        ).strip()
    st.markdown(
        f'<div style="font-size:0.75rem;color:var(--tg-muted);margin:-0.35rem 0 0.65rem 0;">'
        f'Using session key <span class="tg-mono" style="color:var(--tg-accent-text);">'
        f'{html.escape(mask_key_local(session_keys[chosen]))}</span></div>',
        unsafe_allow_html=True,
    )
    return session_keys[chosen].strip()


# ==============================================================================
# Health Probe, Top Header Bar & Sidebar
# ==============================================================================

is_healthy, health_label = check_backend_health()

pill_cls = "tg-status-online" if is_healthy else "tg-status-offline"
dot_cls = "tg-dot-online" if is_healthy else "tg-dot-offline"
pill_text = "Backend Connected" if is_healthy else "Backend Disconnected"

st.markdown(
    f'<div class="tg-topbar">'
    f'<div class="tg-brand-row">'
    f'<div class="tg-logo-mark">TG</div>'
    f'<div>'
    f'<div class="tg-title">TokenGate</div>'
    f'<div class="tg-subtitle">Multi-Tenant API Gateway &amp; Observability Console</div>'
    f'</div>'
    f'</div>'
    f'<div class="tg-status-pill {pill_cls}">'
    f'<span class="tg-dot {dot_cls}"></span>'
    f'<span>{html.escape(pill_text)}</span>'
    f'</div>'
    f'</div>',
    unsafe_allow_html=True,
)

with st.sidebar:
    st.markdown(
        '<div style="display:flex;align-items:center;gap:0.55rem;margin-bottom:0.6rem;">'
        '<div class="tg-logo-mark" style="width:28px;height:28px;font-size:0.78rem;">TG</div>'
        '<div>'
        '<div style="font-weight:700;font-size:0.98rem;line-height:1.1;color:var(--tg-text);">TokenGate</div>'
        '<div style="font-size:0.68rem;color:var(--tg-muted);">Gateway Console</div>'
        '</div>'
        '</div>',
        unsafe_allow_html=True,
    )

    st.markdown(
        f'<div class="tg-status-pill {pill_cls}" style="width:100%;justify-content:center;margin:0.35rem 0 0.6rem 0;">'
        f'<span class="tg-dot {dot_cls}"></span>'
        f'<span>{html.escape(health_label)}</span>'
        f'</div>',
        unsafe_allow_html=True,
    )

    st.markdown('<div class="tg-section-title">API Endpoint</div>', unsafe_allow_html=True)
    st.markdown(f'<div class="tg-url-pill">{html.escape(API_BASE_URL)}</div>', unsafe_allow_html=True)

    st.markdown(
        f'<div style="font-size:0.72rem;color:var(--tg-muted);margin-bottom:0.75rem;">'
        f'Client timeout: <span class="tg-mono" style="color:var(--tg-text);">{CLIENT_TIMEOUT_SECONDS:.0f}s</span>'
        f'</div>',
        unsafe_allow_html=True,
    )

    if st.button("Refresh Console", use_container_width=True):
        st.rerun()

    st.divider()

    with st.expander(f"Session Keys ({len(st.session_state['tenant_keys'])})", expanded=True):
        if not st.session_state["tenant_keys"]:
            st.caption("No keys saved in this session yet. Create a tenant in Tab 1.")
        else:
            for t_name, t_key in st.session_state["tenant_keys"].items():
                st.markdown(
                    f'<div class="tg-session-key-item">'
                    f'<div style="font-weight:600;color:var(--tg-text);">{html.escape(t_name)}</div>'
                    f'<div class="tg-mono" style="color:var(--tg-accent-text);font-size:0.7rem;margin-top:2px;">'
                    f'{html.escape(mask_key_local(t_key))}</div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )

    st.caption(
        "Tip: `mock_normal`, `mock_429`, and `mock_500` simulate upstream behavior "
        "without consuming live Gemini quota."
    )


# ==============================================================================
# Main 4-Tab Console Layout
# ==============================================================================

tab_tenants, tab_playground, tab_proxy, tab_observability = st.tabs(
    [
        "Tenants (CRUD)",
        "LLM Playground & Load Test",
        "Universal API Proxy",
        "Observability & Cache",
    ]
)


# ------------------------------------------------------------------------------
# TAB 1: Tenants (CRUD)
# ------------------------------------------------------------------------------
with tab_tenants:
    if st.session_state["last_created_key"]:
        created = st.session_state["last_created_key"]
        render_alert(
            "success",
            f"Tenant '{created['name']}' created (daily_limit={created.get('daily_limit', '—')}). "
            "Copy its unmasked API key now — it is shown only once and has been saved to this session.",
            title="New API Key Issued",
        )
        c_key, c_dismiss = st.columns([5, 1])
        with c_key:
            st.code(created["api_key"], language="text")
        with c_dismiss:
            if st.button("Dismiss", key="dismiss_new_key", use_container_width=True):
                st.session_state["last_created_key"] = None
                st.rerun()

    left_col, right_col = st.columns([1, 2], gap="large")

    with left_col:
        st.markdown('<div class="tg-section-title">Create Tenant</div>', unsafe_allow_html=True)
        with st.container(border=True):
            with st.form("create_tenant_form", clear_on_submit=True):
                new_name = st.text_input("Tenant Name", placeholder="e.g. team-alpha")
                new_daily_limit = st.number_input(
                    "Daily Limit (rolling 86400s)",
                    min_value=1,
                    max_value=10000,
                    value=10,
                    step=1,
                )
                new_active = st.toggle("Active on creation", value=True)
                submitted = st.form_submit_button("Create Tenant", type="primary", use_container_width=True)

                if submitted:
                    if not new_name.strip():
                        render_alert("warning", "Please enter a non-empty tenant name.", title="Validation")
                    else:
                        resp, err = api_request(
                            "POST",
                            "/api/tenants",
                            json_body={
                                "name": new_name.strip(),
                                "daily_limit": int(new_daily_limit),
                                "is_active": new_active,
                            },
                        )
                        if err or resp is None:
                            render_alert("error", err or "Connection failed.", title="Request Error")
                        elif resp.status_code == 201:
                            data = resp.json()
                            st.session_state["tenant_keys"][data["name"]] = data["api_key"]
                            st.session_state["last_created_key"] = {
                                "name": data["name"],
                                "api_key": data["api_key"],
                                "daily_limit": data["daily_limit"],
                            }
                            st.rerun()
                        else:
                            render_http_error_banner(resp.status_code, extract_error_message(resp))

    with right_col:
        tenants = fetch_tenants()
        count_label = f" ({len(tenants)})" if tenants is not None else ""
        st.markdown(f'<div class="tg-section-title">Active Tenants{count_label}</div>', unsafe_allow_html=True)

        if tenants is not None:
            if not tenants:
                render_alert(
                    "info",
                    "No tenants registered yet. Create your first tenant on the left to generate an API key.",
                    title="Empty Workspace",
                )
            else:
                for t in tenants:
                    tid = int(t["id"])
                    used = int(t.get("daily_used_86400s", 0))
                    limit = max(1, int(t.get("daily_limit", 1)))
                    pct = min(100.0, (used / limit) * 100.0)
                    bar_color = "#10B981" if pct < 70 else ("#F59E0B" if pct < 100 else "#F43F5E")
                    is_active = bool(t.get("is_active", False))

                    with st.container(border=True):
                        st.markdown(
                            f'<div class="tg-card-header">'
                            f'<div style="display:flex;align-items:center;gap:0.6rem;flex-wrap:wrap;">'
                            f'<span class="tg-card-title">{html.escape(t["name"])}</span>'
                            f'<span class="tg-badge tg-badge-slate">ID {tid}</span>'
                            f'{badge_tenant(is_active)}'
                            f'</div>'
                            f'<span class="tg-mono" style="font-size:0.78rem;color:var(--tg-accent-text);">'
                            f'{html.escape(t["masked_api_key"])}</span>'
                            f'</div>'
                            f'<div style="display:flex;justify-content:space-between;font-size:0.76rem;color:var(--tg-muted);">'
                            f'<span>Rolling 24h Quota (86400s)</span>'
                            f'<span class="tg-mono" style="color:var(--tg-text);">{used} / {limit} ({pct:.0f}%)</span>'
                            f'</div>'
                            f'<div class="tg-quota-track">'
                            f'<div class="tg-quota-fill" style="width:{pct:.1f}%;background:{bar_color};"></div>'
                            f'</div>'
                            f'<div style="display:flex;gap:1.1rem;font-size:0.74rem;color:var(--tg-muted);margin-bottom:0.6rem;">'
                            f'<span>Requests: <strong class="tg-mono" style="color:var(--tg-text);">{t.get("total_requests", 0)}</strong></span>'
                            f'<span>Cache Hits: <strong class="tg-mono" style="color:var(--tg-ok-text);">{t.get("cache_hits", 0)}</strong></span>'
                            f'<span>Errors: <strong class="tg-mono" style="color:var(--tg-err-text);">{t.get("error_count", 0)}</strong></span>'
                            f'</div>',
                            unsafe_allow_html=True,
                        )

                        ctrl1, ctrl2, ctrl3, ctrl4 = st.columns([2.2, 1.3, 1.3, 1.1])
                        with ctrl1:
                            new_lim = st.number_input(
                                "daily_limit",
                                min_value=1,
                                max_value=10000,
                                value=limit,
                                step=1,
                                key=f"t_limit_{tid}",
                                label_visibility="collapsed",
                            )
                        with ctrl2:
                            if st.button("Update Limit", key=f"t_save_{tid}", use_container_width=True):
                                resp, err = api_request(
                                    "PATCH",
                                    f"/api/tenants/{tid}",
                                    json_body={"daily_limit": int(new_lim)},
                                )
                                if err or resp is None:
                                    render_alert("error", err or "Connection failed.", title="PATCH Failed")
                                elif resp.status_code == 200:
                                    st.rerun()
                                else:
                                    render_http_error_banner(resp.status_code, extract_error_message(resp))
                        with ctrl3:
                            toggle_label = "Pause" if is_active else "Activate"
                            if st.button(toggle_label, key=f"t_toggle_{tid}", use_container_width=True):
                                resp, err = api_request(
                                    "PATCH",
                                    f"/api/tenants/{tid}",
                                    json_body={"is_active": not is_active},
                                )
                                if err or resp is None:
                                    render_alert("error", err or "Connection failed.", title="PATCH Failed")
                                elif resp.status_code == 200:
                                    st.rerun()
                                else:
                                    render_http_error_banner(resp.status_code, extract_error_message(resp))
                        with ctrl4:
                            if st.button("Delete", key=f"t_del_{tid}", use_container_width=True):
                                resp, err = api_request("DELETE", f"/api/tenants/{tid}")
                                if err or resp is None:
                                    render_alert("error", err or "Connection failed.", title="DELETE Failed")
                                elif resp.status_code == 200:
                                    st.session_state["tenant_keys"].pop(t["name"], None)
                                    st.rerun()
                                else:
                                    render_http_error_banner(resp.status_code, extract_error_message(resp))


# ------------------------------------------------------------------------------
# TAB 2: LLM Playground & One-Click Noisy Neighbor Load Test
# ------------------------------------------------------------------------------
with tab_playground:
    pg_left, pg_right = st.columns([1.05, 1.15], gap="large")

    with pg_left:
        st.markdown('<div class="tg-section-title">Request Builder — POST /v1/generate</div>', unsafe_allow_html=True)
        with st.container(border=True):
            active_api_key = render_tenant_key_selector("pg")
            m_col1, m_col2 = st.columns(2)
            with m_col1:
                model_name = st.text_input("Model", value="gemini-3.5-flash-lite", key="pg_model")
            with m_col2:
                upstream_mode = st.selectbox(
                    "Upstream Mode",
                    ["mock_normal", "live_gemini", "mock_429", "mock_500"],
                    key="pg_mode",
                )
            prompt_text = st.text_area(
                "Prompt",
                value="Explain why a Token Bucket rate limiter scales better than a Sliding Window Log.",
                height=130,
                key="pg_prompt",
            )
            bypass_cache = st.toggle("Bypass cache (force fresh upstream call)", value=False, key="pg_bypass")

            if st.button("Send Request", type="primary", use_container_width=True, key="pg_send"):
                if not active_api_key:
                    render_alert("warning", "Create a tenant in Tab 1 or paste a valid X-API-Key.", title="Missing Key")
                elif not prompt_text.strip():
                    render_alert("warning", "Prompt cannot be empty.", title="Validation")
                else:
                    with st.spinner("Calling /v1/generate..."):
                        t0 = time.perf_counter()
                        resp, err = api_request(
                            "POST",
                            "/v1/generate",
                            headers={"X-API-Key": active_api_key},
                            json_body={
                                "prompt": prompt_text,
                                "model": model_name.strip() or "gemini-3.5-flash-lite",
                                "bypass_cache": bypass_cache,
                                "upstream_mode": upstream_mode,
                            },
                            timeout=CLIENT_TIMEOUT_SECONDS,
                        )
                        elapsed_ms = (time.perf_counter() - t0) * 1000.0

                    if err or resp is None:
                        st.session_state["last_generate_result"] = {
                            "error": err or "Connection failed.",
                            "elapsed_ms": elapsed_ms,
                        }
                    else:
                        payload_json: Dict[str, Any] = {}
                        try:
                            payload_json = resp.json()
                        except ValueError:
                            payload_json = {"detail": resp.text}
                        st.session_state["last_generate_result"] = {
                            "status_code": resp.status_code,
                            "x_cache": resp.headers.get("X-Cache", "BYPASS" if bypass_cache else "N/A"),
                            "retry_after": resp.headers.get("Retry-After"),
                            "elapsed_ms": elapsed_ms,
                            "body": payload_json,
                        }

    with pg_right:
        st.markdown('<div class="tg-section-title">Response Inspector</div>', unsafe_allow_html=True)
        with st.container(border=True):
            res = st.session_state["last_generate_result"]
            if res is None:
                st.markdown(
                    '<div style="padding:2.2rem 1rem;text-align:center;color:var(--tg-muted);font-size:0.85rem;">'
                    'Send a request from the builder to inspect gateway status, cache headers, '
                    'latency, token estimates, and prompt hashes.'
                    '</div>',
                    unsafe_allow_html=True,
                )
            elif "error" in res:
                render_alert("error", res["error"], title="Gateway Request Failed")
            else:
                code = res["status_code"]
                x_cache = res["x_cache"]
                retry_after = res.get("retry_after")
                body = res["body"]
                latency_val = body.get("latency_ms", res["elapsed_ms"])

                st.markdown(
                    f'<div style="display:flex;align-items:center;gap:0.5rem;flex-wrap:wrap;margin-bottom:0.4rem;">'
                    f'{badge_status(code)} {badge_cache(x_cache)}'
                    f'{(f"<span class=\"tg-badge tg-badge-rose\">RETRY-AFTER: {html.escape(str(retry_after))}s</span>") if retry_after else ""}'
                    f'</div>',
                    unsafe_allow_html=True,
                )

                est_tokens = body.get("est_tokens", 0) if code == 200 else 0
                retries_used = body.get("retries_used", 0)
                prompt_hash = body.get("prompt_hash", "—")
                short_hash = f"{prompt_hash[:16]}..." if isinstance(prompt_hash, str) and len(prompt_hash) > 16 else prompt_hash

                st.markdown(
                    f'<div class="tg-meta-grid">'
                    f'<div class="tg-meta-item"><div class="tg-meta-k">Latency</div><div class="tg-meta-v">{latency_val:.1f} ms</div></div>'
                    f'<div class="tg-meta-item"><div class="tg-meta-k">Est. Tokens</div><div class="tg-meta-v">{est_tokens}</div></div>'
                    f'<div class="tg-meta-item"><div class="tg-meta-k">Retries Used</div><div class="tg-meta-v">{retries_used}</div></div>'
                    f'<div class="tg-meta-item"><div class="tg-meta-k">Round-Trip</div><div class="tg-meta-v">{res["elapsed_ms"]:.1f} ms</div></div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )

                if code == 200:
                    if x_cache == "HIT":
                        render_alert("success", "Served from SHA-256 cache without calling upstream.", title="Cache HIT")
                    else:
                        render_alert(
                            "info",
                            f"Served via {body.get('upstream_mode', 'upstream')} (retries: {retries_used}).",
                            title="Cache MISS",
                        )
                    st.markdown('<div class="tg-section-title">Response Text</div>', unsafe_allow_html=True)
                    st.markdown(
                        f'<div style="background:var(--tg-code-bg);border:1px solid var(--tg-border);'
                        f'border-radius:8px;padding:0.85rem 1rem;font-size:0.88rem;line-height:1.55;'
                        f'color:var(--tg-text);white-space:pre-wrap;">{html.escape(str(body.get("response_text", "")))}</div>',
                        unsafe_allow_html=True,
                    )
                    st.markdown(
                        f'<div style="margin-top:0.6rem;font-size:0.74rem;color:var(--tg-muted);">'
                        f'prompt_hash: <span class="tg-mono" style="color:var(--tg-accent-text);">{html.escape(str(prompt_hash))}</span>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )
                else:
                    render_http_error_banner(
                        code,
                        str(body.get("detail", "Request failed.")),
                        retry_after=retry_after,
                    )
                    st.json(body)

    st.divider()

    # --- One-Click Noisy Neighbor Load Test ---
    st.markdown('<div class="tg-section-title">One-Click Noisy Neighbor Load Test</div>', unsafe_allow_html=True)
    with st.container(border=True):
        lt_col1, lt_col2 = st.columns([2.2, 1])
        with lt_col1:
            st.markdown(
                '<div style="font-size:0.85rem;color:var(--tg-text);margin-bottom:0.4rem;">'
                'Provisions two isolated tenants (<span class="tg-mono" style="color:var(--tg-err-text);">noisy-a</span> with '
                '<span class="tg-mono">daily_limit=2</span> and <span class="tg-mono" style="color:var(--tg-ok-text);">quiet-b</span> '
                'with <span class="tg-mono">daily_limit=5</span>), fires a burst as Tenant A to trigger '
                '<span class="tg-mono">429 Too Many Requests</span>, then sends 1 request as Tenant B to prove isolation.'
                '</div>',
                unsafe_allow_html=True,
            )
            burst_size = st.slider("Tenant A Burst Size", min_value=3, max_value=10, value=5, key="lt_burst")
        with lt_col2:
            st.write("")
            run_lt = st.button("Run Load Test", type="primary", use_container_width=True, key="lt_run")

        if run_lt:
            run_tag = str(int(time.time()))[-4:]
            name_a = f"noisy-a-{run_tag}"
            name_b = f"quiet-b-{run_tag}"

            with st.spinner("Provisioning tenants and executing burst..."):
                ra, err_a = api_request("POST", "/api/tenants", json_body={"name": name_a, "daily_limit": 2})
                rb, err_b = api_request("POST", "/api/tenants", json_body={"name": name_b, "daily_limit": 5})

                if err_a or err_b or ra is None or rb is None:
                    render_alert("error", err_a or err_b or "Connection failed.", title="Load Test Error")
                elif ra.status_code != 201 or rb.status_code != 201:
                    render_alert("error", "Could not create demo tenants for load test.", title="Provisioning Failed")
                else:
                    key_a = ra.json()["api_key"]
                    key_b = rb.json()["api_key"]
                    st.session_state["tenant_keys"][name_a] = key_a
                    st.session_state["tenant_keys"][name_b] = key_b

                    rows: List[Dict[str, Any]] = []
                    for i in range(1, burst_size + 1):
                        t0 = time.perf_counter()
                        r, r_err = api_request(
                            "POST",
                            "/v1/generate",
                            headers={"X-API-Key": key_a},
                            json_body={
                                "prompt": f"Noisy neighbor burst #{i} ({run_tag})",
                                "model": "gemini-3.5-flash-lite",
                                "upstream_mode": "mock_normal",
                            },
                            timeout=CLIENT_TIMEOUT_SECONDS,
                        )
                        ms = (time.perf_counter() - t0) * 1000.0
                        if r is not None:
                            retry_hdr = r.headers.get("Retry-After")
                            outcome = (
                                "Allowed"
                                if r.status_code == 200
                                else ("Throttled (Blocked)" if r.status_code == 429 else extract_error_message(r))
                            )
                            rows.append(
                                {
                                    "tenant": f"{name_a} (daily_limit=2)",
                                    "req": f"#{i}",
                                    "status": r.status_code,
                                    "x_cache": r.headers.get("X-Cache", "—"),
                                    "retry_after": f"{retry_hdr}s" if retry_hdr else "—",
                                    "latency_ms": round(ms, 1),
                                    "outcome": outcome,
                                }
                            )
                        else:
                            rows.append(
                                {
                                    "tenant": f"{name_a} (daily_limit=2)",
                                    "req": f"#{i}",
                                    "status": "ERR",
                                    "x_cache": "—",
                                    "retry_after": "—",
                                    "latency_ms": round(ms, 1),
                                    "outcome": r_err or "Connection Error",
                                }
                            )

                    t0 = time.perf_counter()
                    rb_resp, rb_err = api_request(
                        "POST",
                        "/v1/generate",
                        headers={"X-API-Key": key_b},
                        json_body={
                            "prompt": f"Quiet neighbor health check ({run_tag})",
                            "model": "gemini-3.5-flash-lite",
                            "upstream_mode": "mock_normal",
                        },
                        timeout=CLIENT_TIMEOUT_SECONDS,
                    )
                    ms_b = (time.perf_counter() - t0) * 1000.0
                    if rb_resp is not None:
                        retry_b = rb_resp.headers.get("Retry-After")
                        outcome_b = (
                            "Isolated & Healthy"
                            if rb_resp.status_code == 200
                            else ("Throttled (Blocked)" if rb_resp.status_code == 429 else extract_error_message(rb_resp))
                        )
                        rows.append(
                            {
                                "tenant": f"{name_b} (daily_limit=5)",
                                "req": "#1",
                                "status": rb_resp.status_code,
                                "x_cache": rb_resp.headers.get("X-Cache", "—"),
                                "retry_after": f"{retry_b}s" if retry_b else "—",
                                "latency_ms": round(ms_b, 1),
                                "outcome": outcome_b,
                            }
                        )
                    else:
                        rows.append(
                            {
                                "tenant": f"{name_b} (daily_limit=5)",
                                "req": "#1",
                                "status": "ERR",
                                "x_cache": "—",
                                "retry_after": "—",
                                "latency_ms": round(ms_b, 1),
                                "outcome": rb_err or "Connection Error",
                            }
                        )

                    st.session_state["last_load_test"] = {
                        "name_a": name_a,
                        "name_b": name_b,
                        "rows": rows,
                    }

        if st.session_state["last_load_test"]:
            lt = st.session_state["last_load_test"]
            rows = lt["rows"]
            name_a = lt["name_a"]
            name_b = lt["name_b"]

            html_rows = []
            for r in rows:
                row_cls = "tg-row-429" if r["status"] == 429 else ("tg-row-ok" if r["status"] == 200 else "")
                html_rows.append(
                    f'<tr class="{row_cls}">'
                    f'<td class="tg-mono">{html.escape(r["tenant"])}</td>'
                    f'<td class="tg-mono">{html.escape(r["req"])}</td>'
                    f'<td>{badge_status(r["status"])}</td>'
                    f'<td>{badge_cache(r["x_cache"]) if r["x_cache"] != "—" else "—"}</td>'
                    f'<td class="tg-mono">{html.escape(r["retry_after"])}</td>'
                    f'<td class="tg-mono">{r["latency_ms"]} ms</td>'
                    f'<td>{html.escape(str(r["outcome"]))}</td>'
                    f'</tr>'
                )

            st.markdown(
                '<div class="tg-table-wrap"><table class="tg-table">'
                '<thead><tr>'
                '<th>Tenant</th><th>Req</th><th>Status</th><th>X-Cache</th>'
                '<th>Retry-After</th><th>Latency</th><th>Outcome</th>'
                '</tr></thead>'
                f'<tbody>{"".join(html_rows)}</tbody>'
                '</table></div>',
                unsafe_allow_html=True,
            )

            a_429s = sum(1 for r in rows if name_a in r["tenant"] and r["status"] == 429)
            b_ok = any(name_b in r["tenant"] and r["status"] == 200 for r in rows)
            if a_429s > 0 and b_ok:
                render_alert(
                    "success",
                    f"{name_a} had {a_429s} request(s) throttled with HTTP 429, while {name_b} stayed 200 OK.",
                    title="Isolation Verified",
                )
            else:
                render_alert(
                    "warning",
                    "Unexpected load test outcome — inspect the comparison table above.",
                    title="Check Results",
                )


# ------------------------------------------------------------------------------
# TAB 3: Universal API Proxy (POST /v1/proxy)
# ------------------------------------------------------------------------------
with tab_proxy:
    st.markdown('<div class="tg-section-title">One-Click Live Demo Presets</div>', unsafe_allow_html=True)

    PROXY_PRESETS: List[Dict[str, Any]] = [
        {
            "label": "GET Cache Test (JSONPlaceholder)",
            "method": "GET",
            "url": "https://jsonplaceholder.typicode.com/posts/1",
            "headers": "{}",
            "body": "",
            "use_cache": True,
        },
        {
            "label": "Live Weather (Open-Meteo)",
            "method": "GET",
            "url": "https://api.open-meteo.com/v1/forecast?latitude=22.44&longitude=88.43&current_weather=true",
            "headers": "{}",
            "body": "",
            "use_cache": True,
        },
        {
            "label": "POST Bypass Safety",
            "method": "POST",
            "url": "https://jsonplaceholder.typicode.com/posts",
            "headers": json.dumps({"Content-Type": "application/json"}, indent=2),
            "body": json.dumps({"title": "TokenGate test", "body": "hello", "userId": 1}, indent=2),
            "use_cache": True,
        },
        {
            "label": "Upstream 500 Retry",
            "method": "GET",
            "url": "https://httpbin.org/status/500",
            "headers": "{}",
            "body": "",
            "use_cache": True,
        },
        {
            "label": "Upstream 404 Fail-Fast",
            "method": "GET",
            "url": "https://httpbin.org/status/404",
            "headers": "{}",
            "body": "",
            "use_cache": True,
        },
        {
            "label": "Custom Header Forwarding",
            "method": "GET",
            "url": "https://httpbin.org/headers",
            "headers": json.dumps(
                {"X-Custom-Test": "hello-from-tokengate", "User-Agent": "TokenGate/1.0"},
                indent=2,
            ),
            "body": "",
            "use_cache": False,
        },
    ]

    p_row1 = st.columns(3)
    p_row2 = st.columns(3)
    preset_cols = p_row1 + p_row2

    for idx, preset in enumerate(PROXY_PRESETS):
        with preset_cols[idx]:
            if st.button(preset["label"], key=f"preset_{idx}", use_container_width=True):
                st.session_state["proxy_method"] = preset["method"]
                st.session_state["proxy_url"] = preset["url"]
                st.session_state["proxy_headers"] = preset["headers"]
                st.session_state["proxy_body"] = preset["body"]
                st.session_state["proxy_use_cache"] = preset["use_cache"]
                st.rerun()

    st.write("")
    pr_left, pr_right = st.columns([1.05, 1.15], gap="large")

    with pr_left:
        st.markdown('<div class="tg-section-title">Proxy Request — POST /v1/proxy</div>', unsafe_allow_html=True)
        with st.container(border=True):
            proxy_api_key = render_tenant_key_selector("px")

            u_col1, u_col2 = st.columns([1, 2.7])
            with u_col1:
                proxy_method = st.selectbox(
                    "Method",
                    ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
                    key="proxy_method",
                )
            with u_col2:
                proxy_url = st.text_input("Target URL", key="proxy_url", placeholder="https://...")

            proxy_headers_raw = st.text_area(
                "Headers (JSON object)",
                key="proxy_headers",
                height=90,
                placeholder='{"Content-Type": "application/json"}',
            )
            proxy_body_raw = st.text_area(
                "Body (JSON or plain text, optional)",
                key="proxy_body",
                height=110,
                placeholder='{"title": "TokenGate test"}',
            )
            proxy_use_cache = st.toggle(
                "use_cache (caches HTTP 200 GET responses only)",
                key="proxy_use_cache",
            )

            if st.button("Send Proxy Request", type="primary", use_container_width=True, key="px_send"):
                if not proxy_api_key:
                    render_alert("warning", "Create a tenant in Tab 1 or paste a valid X-API-Key.", title="Missing Key")
                elif not proxy_url.strip():
                    render_alert("warning", "Target URL cannot be empty.", title="Validation")
                else:
                    parsed_headers: Optional[Dict[str, str]] = None
                    header_err = None
                    if proxy_headers_raw.strip():
                        try:
                            h_obj = json.loads(proxy_headers_raw)
                            if not isinstance(h_obj, dict):
                                header_err = "Headers must be a valid JSON object."
                            else:
                                parsed_headers = {str(k): str(v) for k, v in h_obj.items()}
                        except json.JSONDecodeError as exc:
                            header_err = f"Invalid headers JSON: {exc.msg}"

                    parsed_body: Any = None
                    if proxy_body_raw.strip():
                        try:
                            parsed_body = json.loads(proxy_body_raw)
                        except json.JSONDecodeError:
                            parsed_body = proxy_body_raw

                    if header_err:
                        render_alert("warning", header_err, title="Invalid JSON")
                    else:
                        req_payload: Dict[str, Any] = {
                            "method": proxy_method,
                            "url": proxy_url.strip(),
                            "use_cache": proxy_use_cache,
                        }
                        if parsed_headers is not None:
                            req_payload["headers"] = parsed_headers
                        if parsed_body is not None:
                            req_payload["body"] = parsed_body

                        with st.spinner(f"Proxying {proxy_method} {proxy_url.strip()}..."):
                            t0 = time.perf_counter()
                            resp, err = api_request(
                                "POST",
                                "/v1/proxy",
                                headers={"X-API-Key": proxy_api_key},
                                json_body=req_payload,
                                timeout=CLIENT_TIMEOUT_SECONDS,
                            )
                            elapsed_ms = (time.perf_counter() - t0) * 1000.0

                        if err or resp is None:
                            st.session_state["last_proxy_result"] = {
                                "error": err or "Connection failed.",
                                "elapsed_ms": elapsed_ms,
                            }
                        else:
                            try:
                                p_data = resp.json()
                            except ValueError:
                                p_data = {"detail": resp.text}
                            st.session_state["last_proxy_result"] = {
                                "gateway_status": resp.status_code,
                                "x_cache": resp.headers.get("X-Cache", "BYPASS"),
                                "retry_after": resp.headers.get("Retry-After"),
                                "elapsed_ms": elapsed_ms,
                                "body": p_data,
                            }

    with pr_right:
        st.markdown('<div class="tg-section-title">Proxy Response Panel</div>', unsafe_allow_html=True)
        with st.container(border=True):
            px_res = st.session_state["last_proxy_result"]
            if px_res is None:
                st.markdown(
                    '<div style="padding:2.2rem 1rem;text-align:center;color:var(--tg-muted);font-size:0.85rem;">'
                    'Pick a preset above or configure a custom request to inspect gateway status, '
                    'upstream status_code, X-Cache behavior, retries, and response payload.'
                    '</div>',
                    unsafe_allow_html=True,
                )
            elif "error" in px_res:
                render_alert("error", px_res["error"], title="Proxy Request Failed")
            else:
                gw_code = px_res["gateway_status"]
                x_cache = px_res["x_cache"]
                retry_after = px_res.get("retry_after")
                body = px_res["body"]

                upstream_status = body.get("status_code", "—") if gw_code == 200 else gw_code
                retries_used = body.get("retries_used", 0)
                latency_ms = body.get("latency_ms", px_res["elapsed_ms"])

                retry_badge = (
                    f'<span class="tg-badge tg-badge-rose">RETRY-AFTER: {html.escape(str(retry_after))}s</span>'
                    if retry_after
                    else ""
                )
                st.markdown(
                    f'<div style="display:flex;align-items:center;gap:0.5rem;flex-wrap:wrap;margin-bottom:0.4rem;">'
                    f'<span style="font-size:0.72rem;color:var(--tg-muted);font-weight:600;">GATEWAY</span> {badge_status(gw_code)}'
                    f'<span style="font-size:0.72rem;color:var(--tg-muted);font-weight:600;margin-left:0.3rem;">UPSTREAM</span> '
                    f'{badge_status(upstream_status)}'
                    f'{badge_cache(x_cache)} {retry_badge}'
                    f'</div>',
                    unsafe_allow_html=True,
                )

                st.markdown(
                    f'<div class="tg-meta-grid">'
                    f'<div class="tg-meta-item"><div class="tg-meta-k">Latency</div><div class="tg-meta-v">{latency_ms:.1f} ms</div></div>'
                    f'<div class="tg-meta-item"><div class="tg-meta-k">Retries Used</div><div class="tg-meta-v">{retries_used}</div></div>'
                    f'<div class="tg-meta-item"><div class="tg-meta-k">Round-Trip</div><div class="tg-meta-v">{px_res["elapsed_ms"]:.1f} ms</div></div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )

                if gw_code == 200:
                    raw_body = body.get("response_body", "")
                    st.markdown('<div class="tg-section-title">response_body</div>', unsafe_allow_html=True)
                    if not raw_body:
                        render_alert("info", "Upstream returned an empty response body.", title="Empty Body")
                    else:
                        try:
                            parsed_resp_json = json.loads(raw_body)
                            st.json(parsed_resp_json)
                        except (ValueError, TypeError):
                            st.code(str(raw_body), language="text")
                else:
                    render_http_error_banner(
                        gw_code,
                        str(body.get("detail", "Proxy request failed.")),
                        retry_after=retry_after,
                    )
                    st.json(body)


# ------------------------------------------------------------------------------
# TAB 4: Observability & Cache (/api/metrics & /api/cache)
# ------------------------------------------------------------------------------
with tab_observability:
    metrics_resp, m_err = api_request("GET", "/api/metrics")
    if m_err or metrics_resp is None:
        render_alert("error", m_err or "Connection failed.", title="Metrics Unavailable")
    elif metrics_resp.status_code != 200:
        render_http_error_banner(metrics_resp.status_code, extract_error_message(metrics_resp))
    else:
        metrics = metrics_resp.json()
        recent_logs = metrics.get("recent_logs", [])

        # Top row of 6 styled KPI cards
        k1, k2, k3, k4, k5, k6 = st.columns(6)
        with k1:
            render_kpi_card("Total Requests", f"{metrics['total_requests']:,}", "Logged calls")
        with k2:
            render_kpi_card("Cache Hit Ratio", f"{metrics['cache_hit_ratio_pct']:.1f}%", "Exact SHA-256")
        with k3:
            render_kpi_card("Avg Latency", f"{metrics['avg_latency_ms']:.1f} ms", "Mean round-trip")
        with k4:
            render_kpi_card("Error Count", f"{metrics['error_count']:,}", "HTTP ≥ 400")
        with k5:
            render_kpi_card("Est. Tokens Saved", f"{metrics['est_tokens_saved']:,}", "Via cache hits")
        with k6:
            render_kpi_card("Est. API Calls Saved", f"{metrics['est_api_calls_saved']:,}", "Upstream avoided")

        st.write("")
        obs_left, obs_right = st.columns([1.35, 1], gap="large")

        with obs_left:
            st.markdown('<div class="tg-section-title">Recent Request Logs</div>', unsafe_allow_html=True)
            if not recent_logs:
                render_alert(
                    "info",
                    "No requests logged yet. Run a request in Tab 2 or Tab 3 to populate observability.",
                    title="No Telemetry",
                )
            else:
                log_rows = []
                for log in recent_logs:
                    ts_local = datetime.fromtimestamp(float(log["created_at"])).strftime("%Y-%m-%d %H:%M:%S")
                    log_rows.append(
                        {
                            "Time": ts_local,
                            "Tenant": log.get("tenant_name") or f"ID {log['tenant_id']}",
                            "Mode": log.get("upstream_mode", "—"),
                            "Status": int(log["status_code"]),
                            "Cache": "HIT" if log["cache_hit"] else "MISS",
                            "Latency (ms)": round(float(log["latency_ms"]), 1),
                            "Est. Tokens": int(log["est_tokens"]),
                            "Error": log.get("error_message") or "",
                        }
                    )
                st.dataframe(
                    pd.DataFrame(log_rows),
                    use_container_width=True,
                    hide_index=True,
                    column_config={
                        "Latency (ms)": st.column_config.NumberColumn(format="%.1f ms"),
                        "Status": st.column_config.NumberColumn(format="%d"),
                    },
                )

                # Latency chart (chronological order, pure SVG — no altair dependency)
                st.markdown('<div class="tg-section-title" style="margin-top:0.85rem;">Recent Request Latency (ms)</div>', unsafe_allow_html=True)
                render_latency_svg_chart(recent_logs)

        with obs_right:
            hdr_c, btn_c = st.columns([1.4, 1])
            with hdr_c:
                st.markdown('<div class="tg-section-title" style="margin-top:0.35rem;">Cached Entries (SHA-256)</div>', unsafe_allow_html=True)
            with btn_c:
                if st.button("Flush Cache", key="flush_cache_trigger", use_container_width=True):
                    st.session_state["confirm_flush_cache"] = True

            if st.session_state["confirm_flush_cache"]:
                render_alert(
                    "warning",
                    "This will permanently delete all cached prompt and proxy responses (DELETE /api/cache).",
                    title="Confirm Flush",
                )
                cf1, cf2 = st.columns(2)
                with cf1:
                    if st.button("Confirm Flush", type="primary", key="confirm_flush_yes", use_container_width=True):
                        f_resp, f_err = api_request("DELETE", "/api/cache")
                        st.session_state["confirm_flush_cache"] = False
                        if f_err or f_resp is None:
                            render_alert("error", f_err or "Connection failed.", title="Flush Failed")
                        elif f_resp.status_code == 200:
                            removed = f_resp.json().get("entries_removed", 0)
                            render_alert("success", f"Removed {removed} cached entries.", title="Cache Flushed")
                            st.rerun()
                        else:
                            render_http_error_banner(f_resp.status_code, extract_error_message(f_resp))
                with cf2:
                    if st.button("Cancel", key="confirm_flush_no", use_container_width=True):
                        st.session_state["confirm_flush_cache"] = False
                        st.rerun()

            cache_resp, c_err = api_request("GET", "/api/cache")
            if c_err or cache_resp is None:
                render_alert("warning", c_err or "Unable to fetch cache entries.", title="Cache Lookup")
            elif cache_resp.status_code != 200:
                render_http_error_banner(cache_resp.status_code, extract_error_message(cache_resp))
            else:
                entries = cache_resp.json()
                if not entries:
                    render_alert("info", "Cache is currently empty.", title="No Cached Entries")
                else:
                    cache_rows = []
                    for e in entries:
                        p_hash = str(e.get("prompt_hash", ""))
                        truncated = f"{p_hash[:14]}..." if len(p_hash) > 14 else p_hash
                        cache_rows.append(
                            {
                                "Model": e.get("model", "—"),
                                "Hits": int(e.get("hit_count", 0)),
                                "prompt_hash": truncated,
                                "Created": e.get("created_at", "—"),
                            }
                        )
                    st.dataframe(pd.DataFrame(cache_rows), use_container_width=True, hide_index=True)
