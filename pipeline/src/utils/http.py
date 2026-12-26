"""Polite, anti-ban HTTP client with per-host rate limiting and exponential backoff."""

from __future__ import annotations

import logging
import random
import threading
import time
from typing import Any
from urllib.parse import urlparse

import requests

from src.config import HttpConfig

logger = logging.getLogger(__name__)


class PoliteHttpClient:
    """Thread-safe HTTP client enforcing User-Agent, Referer, rate limits, and retries."""

    def __init__(self, config: HttpConfig | None = None) -> None:
        self.config = config or HttpConfig()
        self._local = threading.local()
        self._host_locks: dict[str, threading.Lock] = {}
        self._host_last_ts: dict[str, float] = {}
        self._registry_lock = threading.Lock()

    def _get_session(self) -> requests.Session:
        session: requests.Session | None = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            session.headers.update(
                {
                    "User-Agent": self.config.user_agent,
                    "Accept": "application/json, text/plain, text/html, application/xml;q=0.9, */*;q=0.8",
                    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
                    "Connection": "keep-alive",
                }
            )
            self._local.session = session
        return session

    def _throttle_host(self, url: str) -> None:
        host = urlparse(url).netloc or "default"
        with self._registry_lock:
            if host not in self._host_locks:
                self._host_locks[host] = threading.Lock()
                self._host_last_ts[host] = 0.0
            host_lock = self._host_locks[host]

        with host_lock:
            now = time.monotonic()
            elapsed = now - self._host_last_ts[host]
            target_gap = self.config.min_interval_sec + random.uniform(0.0, self.config.jitter_sec)
            if elapsed < target_gap:
                time.sleep(target_gap - elapsed)
            self._host_last_ts[host] = time.monotonic()

    def request(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        referer: str = "https://stock.naver.com/",
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> requests.Response:
        """Execute a GET request with automatic rate limiting and retry backoff."""
        merged_headers = {"Referer": referer}
        if headers:
            merged_headers.update(headers)

        req_timeout = timeout or self.config.timeout_sec
        last_exc: Exception | None = None

        for attempt in range(1, self.config.max_retries + 1):
            self._throttle_host(url)
            try:
                resp = self._get_session().get(
                    url,
                    params=params,
                    headers=merged_headers,
                    timeout=req_timeout,
                )
                if resp.status_code in (429, 500, 502, 503, 504):
                    raise requests.HTTPError(
                        f"Retryable HTTP {resp.status_code} for {url}",
                        response=resp,
                    )
                resp.raise_for_status()
                return resp
            except requests.RequestException as exc:
                last_exc = exc
                status_code = getattr(getattr(exc, "response", None), "status_code", None)
                if status_code in (400, 401, 403, 404, 410):
                    raise
                if attempt < self.config.max_retries:
                    sleep_sec = self.config.backoff_factor * (2 ** (attempt - 1)) + random.uniform(
                        0.05, 0.25
                    )
                    logger.warning(
                        "HTTP retry %d/%d for %s after error (%s), sleeping %.2fs",
                        attempt,
                        self.config.max_retries,
                        url,
                        exc,
                        sleep_sec,
                    )
                    time.sleep(sleep_sec)

        assert last_exc is not None
        raise last_exc

    def get_json(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        referer: str = "https://stock.naver.com/",
        headers: dict[str, str] | None = None,
    ) -> Any:
        """Fetch and decode JSON response."""
        resp = self.request(url, params=params, referer=referer, headers=headers)
        return resp.json()

    def get_text(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        referer: str = "https://finance.naver.com/",
        encoding_hint: str | None = None,
    ) -> str:
        """Fetch text/HTML/XML with automatic EUC-KR / CP949 / UTF-8 decoding."""
        resp = self.request(url, params=params, referer=referer)
        raw = resp.content
        content_type = resp.headers.get("Content-Type", "").lower()

        candidates: list[str] = []
        if encoding_hint:
            candidates.append(encoding_hint)
        if "euc-kr" in content_type or "cp949" in content_type:
            candidates.extend(["cp949", "euc-kr", "utf-8"])
        else:
            candidates.extend(["utf-8", "cp949", "euc-kr"])

        for enc in candidates:
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace")
