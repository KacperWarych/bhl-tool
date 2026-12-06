"""The only module in `coordinator` allowed to open a network connection (ticket 16, Q16).

It talks to a local Ollama server and refuses any host that is not this
machine's loopback interface, so nothing ever leaves the laptop. The offline
test allows `urllib.request` in this file only.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from urllib.parse import urlsplit

DEFAULT_HOST = "http://127.0.0.1:11434"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
MAX_RESPONSE_BYTES = 1_000_000


class OllamaUnavailable(Exception):
    """Ollama is not running, timed out or replied with something unreadable."""


class OllamaHTTPError(OllamaUnavailable):
    def __init__(self, code: int, body: str):
        super().__init__(f"HTTP {code}: {body[:200]}")
        self.code, self.body = code, body


def loopback_base_url(host: str | None = None) -> str:
    """Return the base URL for `host` (default: OLLAMA_HOST or 127.0.0.1:11434).
    Raises ValueError unless it is plain http on a loopback address."""
    raw = (host or os.environ.get("OLLAMA_HOST") or DEFAULT_HOST).strip()
    if "://" not in raw:
        raw = "http://" + raw
    parts = urlsplit(raw)
    if parts.scheme != "http" or (parts.hostname or "") not in LOOPBACK_HOSTS:
        raise ValueError(f"Ollama must run on this laptop (http://127.0.0.1 or localhost), not {raw!r}")
    if parts.username or parts.password or parts.query or parts.fragment or parts.path not in ("", "/"):
        raise ValueError(f"Ollama host must be a bare address, not {raw!r}")
    host_part = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    return f"http://{host_part}:{parts.port or 11434}"


def chat(body: dict, host: str | None = None, timeout: float = 120) -> dict:
    """POST /api/chat and return the decoded reply."""
    base = loopback_base_url(host)
    req = urllib.request.Request(f"{base}/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as e:
        raise OllamaHTTPError(e.code, e.read(10_000).decode(errors="replace")) from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise OllamaUnavailable(str(e)) from e
    if len(raw) > MAX_RESPONSE_BYTES:
        raise OllamaUnavailable("reply too large")
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise OllamaUnavailable("reply is not JSON") from e
