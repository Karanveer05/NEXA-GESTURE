"""
Small, careful web helper shared by the knowledge tools (wikipedia, dictionary, web_reader).
The leading underscore keeps the action loader from treating this file as a tool.

* standard library only (no new dependency)
* every request has a timeout and a size cap
* is_public_url() refuses anything that is not plain http(s) to a PUBLIC address, and the same check
  is repeated on every redirect, so a tool that is handed a URL (by the user, or by a web page the
  model read) can never be turned into a way of reaching localhost, the router, or files on this PC.
"""
from __future__ import annotations

import ipaddress
import json
import socket
import urllib.error
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/120.0 Safari/537.36 NEXA")
TIMEOUT = 12
MAX_BYTES = 2_500_000


def is_public_url(url: str) -> tuple[bool, str]:
    """(ok, reason). Only http/https URLs whose host resolves exclusively to public addresses pass."""
    try:
        parts = urllib.parse.urlsplit((url or "").strip())
    except ValueError:
        return False, "that is not a valid web address"
    if parts.scheme not in ("http", "https"):
        return False, "only http and https addresses are allowed"
    if not parts.hostname:
        return False, "that address has no host name"
    if parts.username or parts.password:
        return False, "addresses with a login in them are not allowed"
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80),
                                   proto=socket.IPPROTO_TCP)
    except OSError:
        return False, f"I couldn't find {parts.hostname}"
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global:                       # loopback, private, link-local, reserved, multicast …
            return False, "that address points to a private or local network, which I won't open"
    return True, ""


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        ok, why = is_public_url(urllib.parse.urljoin(req.full_url, newurl))
        if not ok:
            raise urllib.error.URLError(f"redirect blocked: {why}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url: str, timeout: float = TIMEOUT, max_bytes: int = MAX_BYTES, check: bool = True,
          headers: dict | None = None) -> tuple[bytes, str, str]:
    """Download `url`. Returns (body, content_type, final_url). Raises ValueError for blocked
    addresses and urllib/OSError for network problems."""
    if check:
        ok, why = is_public_url(url)
        if not ok:
            raise ValueError(why)
    opener = urllib.request.build_opener(_SafeRedirect)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9",
                                               **(headers or {})})
    with opener.open(req, timeout=timeout) as resp:
        body = resp.read(max_bytes + 1)
        ctype = resp.headers.get("Content-Type", "")
        final = resp.geturl()
    return body[:max_bytes], ctype, final


def get_json(url: str, timeout: float = TIMEOUT):
    body, _, _ = fetch(url, timeout=timeout, check=False)       # our own fixed API hosts only
    return json.loads(body.decode("utf-8", "replace"))


def friendly_error(e: Exception) -> str:
    if isinstance(e, urllib.error.HTTPError):
        return f"the site answered with an error ({e.code})"
    if isinstance(e, (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError)):
        return "I couldn't reach it — check the internet connection"
    return f"{type(e).__name__}: {e}"
