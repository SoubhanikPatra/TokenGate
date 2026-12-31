"""
Security guardrails for TokenGate:
    1. Admin token authentication (temporary until #1 Roles replaces it).
    2. SSRF protection for POST /v1/proxy (allowlist + DNS resolution + public-IP pinning).
"""

import ipaddress
import os
import secrets
import socket
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlparse, urlunparse

from fastapi import Header, HTTPException, status


# ==============================================================================
# 1. Admin Token Auth
# ==============================================================================

def require_admin_token(
    x_admin_token: Optional[str] = Header(default=None, alias="X-Admin-Token"),
) -> None:
    """FastAPI dependency protecting /api/tenants, /api/cache, and /api/metrics."""
    expected = os.getenv("TOKENGATE_ADMIN_TOKEN", "").strip()
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin authentication is not configured on the server.",
        )

    if not x_admin_token or not secrets.compare_digest(x_admin_token.strip(), expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid X-Admin-Token header.",
        )


# ==============================================================================
# 2. SSRF Protection for /v1/proxy
# ==============================================================================

class SSRFBlockedError(Exception):
    """Raised when a proxy target URL violates allowlist or public-IP rules."""


@dataclass(frozen=True)
class ValidatedProxyTarget:
    original_url: str
    pinned_url: str
    host_header: str
    sni_hostname: str
    resolved_ip: str


def _is_public_ip(ip_str: str) -> bool:
    ip = ipaddress.ip_address(ip_str)
    # Unwrap IPv4-mapped IPv6 addresses (e.g., ::ffff:127.0.0.1)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global


def _get_allowed_hosts() -> set[str]:
    raw = os.getenv("PROXY_ALLOWED_HOSTS", "").strip()
    if not raw:
        return set()
    return {h.strip().lower() for h in raw.split(",") if h.strip()}


def validate_proxy_url(url: str) -> ValidatedProxyTarget:
    """
    Validate a proxy URL against scheme, optional allowlist, and public-IP rules.
    Returns a pinned target URL pointing directly to the verified IP.
    """
    parsed = urlparse(url.strip())

    if parsed.scheme not in ("http", "https"):
        raise SSRFBlockedError(
            f"Unsupported URL scheme: '{parsed.scheme}'. Only http and https are allowed."
        )

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise SSRFBlockedError("URL must include a valid hostname.")

    allowed_hosts = _get_allowed_hosts()
    if allowed_hosts and hostname not in allowed_hosts:
        raise SSRFBlockedError(f"Host '{hostname}' is not in PROXY_ALLOWED_HOSTS.")

    port = parsed.port or (443 if parsed.scheme == "https" else 80)

    try:
        addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise SSRFBlockedError(f"Could not resolve hostname '{hostname}': {exc}") from exc

    if not addr_infos:
        raise SSRFBlockedError(f"Hostname '{hostname}' resolved to no IP addresses.")

    resolved_ips: list[str] = []
    for _, _, _, _, sockaddr in addr_infos:
        ip_str = sockaddr[0]
        if not _is_public_ip(ip_str):
            raise SSRFBlockedError(
                f"Blocked non-public IP address ({ip_str}) resolved for host '{hostname}'."
            )
        resolved_ips.append(ip_str)

    # Pin connection to the first verified public IP
    pinned_ip = resolved_ips[0]
    ip_obj = ipaddress.ip_address(pinned_ip)
    formatted_ip = f"[{pinned_ip}]" if isinstance(ip_obj, ipaddress.IPv6Address) else pinned_ip

    default_port = 443 if parsed.scheme == "https" else 80
    pinned_netloc = f"{formatted_ip}:{port}" if port != default_port else formatted_ip
    host_header = f"{hostname}:{port}" if port != default_port else hostname

    pinned_url = urlunparse((
        parsed.scheme,
        pinned_netloc,
        parsed.path or "/",
        parsed.params,
        parsed.query,
        "",  # strip fragment
    ))

    return ValidatedProxyTarget(
        original_url=url,
        pinned_url=pinned_url,
        host_header=host_header,
        sni_hostname=hostname,
        resolved_ip=pinned_ip,
    )