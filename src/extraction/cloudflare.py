"""Cloudflare-protected page fetching with httpx."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import httpx

from ..constants import CF_TIMEOUT, MAX_CF_THREADS
from ..logger import logger

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/153.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
}

RETRY_STATUSES = frozenset({500, 502, 503, 504})
MAX_RETRIES = 5
BACKOFF_FACTOR = 1.5


class CloudflareBypass:
    """Handles Cloudflare-protected pages with httpx and retry strategy."""

    def __init__(self, threads: int = MAX_CF_THREADS) -> None:
        self.threads = threads
        self.local = threading.local()

    def _create_client(self, headers: dict[str, str] | None = None) -> httpx.Client:
        return httpx.Client(
            headers={**HEADERS, **(headers or {})},
            timeout=CF_TIMEOUT,
            transport=httpx.HTTPTransport(retries=3),
        )

    def _get_client(self, headers: dict[str, str] | None = None) -> httpx.Client:
        if not hasattr(self.local, "client"):
            self.local.client = self._create_client(headers)
        return self.local.client

    def request(
        self,
        url: str,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        *,
        json: dict | None = None,
        data: dict | None = None,
        follow_redirects: bool | None = None,
    ) -> httpx.Response | None:
        """Send one HTTP request with retries for transient server errors."""
        merged = {**HEADERS, **(headers or {})}
        client = self._get_client(merged)
        if follow_redirects is None:
            follow_redirects = method.upper() == "GET"
        try:
            for attempt in range(MAX_RETRIES):
                r = client.request(
                    method,
                    url,
                    headers=merged,
                    json=json,
                    data=data,
                    follow_redirects=follow_redirects,
                )
                if r.status_code not in RETRY_STATUSES or attempt >= MAX_RETRIES - 1:
                    break
                time.sleep(BACKOFF_FACTOR * (attempt + 1))
            return r
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            logger.debug("Request failed for %s: %s", url, exc)
            return None

    def fetch(
        self,
        url: str,
        method: str = "GET",
        headers: dict[str, str] | None = None,
    ) -> tuple[str, str | None, int | None, httpx.Headers | None]:
        """Fetch a single URL. Returns ``(url, text, status_code, headers)``."""
        r = self.request(url, method=method, headers=headers)
        if r is None:
            return url, None, None, None
        return url, r.text, r.status_code, r.headers

    def fetch_many(self, urls: list[str]) -> dict:
        """Fetch multiple URLs concurrently."""
        results: dict = {}
        with ThreadPoolExecutor(max_workers=self.threads) as executor:
            futures = {executor.submit(self.fetch, url): url for url in urls}
            for f in as_completed(futures):
                url, data, status, headers = f.result()
                results[url] = {
                    "content": data,
                    "status": status,
                    "url": url,
                    "headers": headers,
                }
        return results
