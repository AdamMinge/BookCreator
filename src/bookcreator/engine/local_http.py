"""HTTP to the local AI engine on this computer, never through the author's proxy.

httpx follows `HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY` by default (`trust_env`), and a proxy that
does not exempt 127.0.0.1 would get every call to the engine: the pictures being checked would
pass through other software, and with a proxy elsewhere the engine never answers. So every call
the app makes to its engine uses `client()`. (The engine's own model downloads are made by the
engine process, which keeps the proxy; so does the engine's own download from GitHub.)
"""

from __future__ import annotations

import ipaddress
from typing import Any
from urllib.parse import urlsplit

import httpx


def client(**kwargs: Any) -> httpx.Client:
    """An `httpx.Client` for the local engine: it ignores the proxy settings of the environment."""
    return httpx.Client(trust_env=False, **kwargs)


def is_loopback(url: str) -> bool:
    """True when `url` names this computer (localhost, 127.0.0.0/8 or ::1)."""
    try:
        host = urlsplit(url).hostname
    except ValueError:
        return False
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
