"""Shared BZZHR link resolution used by V1 extraction and Custom imports."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from ..constants import (
    BZZHR_403_RETRY_DELAY,
    BZZHR_MAX_ATTEMPTS,
    BZZHR_REFERER,
    STEAMRIP_REFERER,
)
from ..extraction.cloudflare import CloudflareBypass
from ..utils import extract_bzzhr_download_link


@dataclass
class BzzhrResult:
    """Outcome of resolving one BZZHR landing page."""

    direct_url: str | None = None
    error: str | None = None
    kind: str = "failed"
    status_code: int | None = None
    retry_after: int | None = None


def _fetch_with_retry(
    cf_bypass: CloudflareBypass,
    url: str,
    headers: dict[str, str],
    log: Callable[[str], None],
) -> tuple[str | None, int | None, httpx.Headers | None]:
    """Fetch a BZZHR URL, retrying only HTTP 403 up to the attempt limit."""
    body = None
    status = None
    resp_headers = None
    for attempt in range(1, BZZHR_MAX_ATTEMPTS + 1):
        _, body, status, resp_headers = cf_bypass.fetch(url, headers=headers)
        if status != 403:
            return body, status, resp_headers

        log("[WARNING] HTTP 403 Forbidden.")
        if attempt < BZZHR_MAX_ATTEMPTS:
            remaining = BZZHR_MAX_ATTEMPTS - attempt
            noun = "attempt" if remaining == 1 else "attempts"
            log(f"[INFO] Retrying... ({remaining} more {noun})")
            time.sleep(BZZHR_403_RETRY_DELAY)

    log(f"[ERROR] BZZHR request failed after {BZZHR_MAX_ATTEMPTS} attempts.")
    log("[ERROR] HTTP 403 Forbidden.")
    return body, status, resp_headers


def resolve_bzzhr_link(
    cf_bypass: CloudflareBypass,
    link: str,
    *,
    log: Callable[[str], None] | None = None,
    on_status: Callable[[str, int | None], None] | None = None,
) -> BzzhrResult:
    """Resolve a BZZHR landing page to its direct download link."""

    def _log(message: str) -> None:
        if log:
            log(message)

    def _status(kind: str, status_code: int | None = None) -> None:
        if on_status:
            on_status(kind, status_code)

    _status("fetching")
    landing_html, landing_status, _ = _fetch_with_retry(
        cf_bypass, link, {"Referer": STEAMRIP_REFERER}, _log
    )
    _status("processing", landing_status)
    if not landing_html or landing_status != 200:
        return BzzhrResult(
            error=f"Status {landing_status}",
            kind="failed",
            status_code=landing_status,
        )

    download_url = extract_bzzhr_download_link(landing_html)
    if not download_url:
        return BzzhrResult(
            error="copyDownloadLink not found",
            kind="failed",
            status_code=landing_status,
        )

    page_source, status_code, headers = _fetch_with_retry(
        cf_bypass,
        download_url,
        {"Referer": BZZHR_REFERER, "HX-Request": "true"},
        _log,
    )
    _status("processing", status_code)

    if status_code == 429:
        retry_after = headers.get("Retry-After") if headers else None
        try:
            retry_seconds = int(retry_after) if retry_after else 60
        except ValueError, TypeError:
            retry_seconds = 60
        return BzzhrResult(
            error=f"Rate limited - retry in {retry_seconds} seconds",
            kind="rate_limited",
            status_code=status_code,
            retry_after=retry_seconds,
        )

    if page_source and status_code == 403:
        lower_src = page_source.lower()
        if (
            "cf-challenge" in lower_src
            or "cloudflare" in lower_src
            or "just a moment" in lower_src
        ):
            return BzzhrResult(
                error="Cloudflare protected - use V2",
                kind="cloudflare",
                status_code=status_code,
            )
        return BzzhrResult(
            error="Status 403", kind="failed", status_code=status_code
        )

    if status_code is not None and 200 <= status_code < 300:
        extracted_url = headers.get("Hx-Redirect") if headers else None
        if extracted_url:
            return BzzhrResult(
                direct_url=extracted_url, kind="success", status_code=status_code
            )
        return BzzhrResult(
            error="No direct link found",
            kind="failed",
            status_code=status_code,
        )

    return BzzhrResult(
        error=f"Status {status_code}", kind="failed", status_code=status_code
    )
