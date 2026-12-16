"""Security primitives: token hashing, SSRF guard, and rate limiting."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import secrets
import socket
import threading
import time
from pathlib import Path
from urllib.parse import urlparse
import re

from .domain import ValidationError


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_invite_token() -> str:
    return "inv_" + secrets.token_urlsafe(24)


class AdminTokenProvider:
    """Environment token wins; otherwise a local 0600 file is used."""

    def __init__(self, token_file: Path):
        self._token_file = token_file

    def token(self) -> str:
        env_token = os.environ.get("ADMIN_TOKEN", "").strip()
        if env_token:
            return env_token
        self._token_file.parent.mkdir(parents=True, exist_ok=True)
        if self._token_file.exists():
            return self._token_file.read_text(encoding="utf-8").strip()
        token = "admin_" + secrets.token_urlsafe(32)
        self._token_file.write_text(token, encoding="utf-8")
        os.chmod(self._token_file, 0o600)
        return token

    def matches(self, given: str) -> bool:
        return bool(given) and hmac.compare_digest(given, self.token())


class UrlValidator:
    """Block SSRF destinations while allowing an explicit local fake-IP mode."""

    _FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")

    def __init__(self, allow_fake_ip_dns: bool = False):
        self._allow_fake_ip_dns = allow_fake_ip_dns

    def validate(self, url: str) -> str:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValidationError("連結必須是 http/https 網址")
        host = parsed.hostname.lower()
        if host == "localhost" or host.endswith(".local"):
            raise ValidationError("不允許抓取內部網路位址")
        try:
            infos = socket.getaddrinfo(host, None)
        except socket.gaierror:
            raise ValidationError("找不到這個網站")
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if self._allow_fake_ip_dns and ip in self._FAKE_IP_NET:
                continue
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                raise ValidationError("不允許抓取內部網路位址")
        return url

    @staticmethod
    def host_of(url: str) -> str:
        return (urlparse(url).hostname or "unknown").lower()


class RateLimiter:
    """Small in-memory failed-auth limiter, appropriate for one instance."""

    def __init__(self, limit: int = 20, window_seconds: int = 600):
        self._limit = limit
        self._window = window_seconds
        self._hits: dict[str, list[float]] = {}
        self._guard = threading.Lock()

    def is_limited(self, key: str) -> bool:
        now = time.time()
        with self._guard:
            hits = [t for t in self._hits.get(key, []) if now - t < self._window]
            self._hits[key] = hits
            return len(hits) >= self._limit

    def record_failure(self, key: str) -> None:
        with self._guard:
            self._hits.setdefault(key, []).append(time.time())


def normalize_media_url(url: str) -> str:
    """Canonicalize share URLs that platforms gate behind login walls.

    Instagram /reel/<code>/ with tracking query (and /reels/) extracts
    anonymously, while /share/... redirects to /accounts/login/ for
    anonymous clients (verified 2026-12-16). Strip tracking parameters
    from known platforms; leave unknown URLs untouched.
    """
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host.endswith("instagram.com"):
        m = re.match(r"^/(reel|reels|p|tv)/([A-Za-z0-9_-]+)", parsed.path)
        if m:
            kind = "reel" if m.group(1) in ("reel", "reels") else m.group(1)
            return f"https://www.instagram.com/{kind}/{m.group(2)}/"
    if host.endswith("tiktok.com") and "/video/" in parsed.path:
        return f"https://www.tiktok.com{parsed.path}"
    if host.endswith("bilibili.com") and parsed.path.startswith("/video/"):
        # Keep ?p= (multi-part selection), drop tracking params.
        from urllib.parse import parse_qs
        part = parse_qs(parsed.query).get("p", [""])[0]
        base = f"https://www.bilibili.com{parsed.path.rstrip('/')}"
        return f"{base}?p={part}" if part.isdigit() and part != "1" else base
    return url
