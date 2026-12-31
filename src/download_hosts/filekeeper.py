"""FileKeeper file pages (countdown + download2 form POST)."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from ..constants import FILEKEEPER_BASE_URL, FILEKEEPER_REFERER
from .base import DownloadHost, HostResult, host_matches, is_cloudflare_challenge

_HOSTS = {"filekeeper.net", "www.filekeeper.net"}
_CF_MESSAGE = "FileKeeper is protected by Cloudflare; try V2 (browser) extraction."
_HREF_RE = re.compile(r'''href=["'](https?://[^"']+)["']''')


def parse_filekeeper_page(html: str | None) -> dict | None:
    """Extract countdown/download form metadata from a FileKeeper file page."""
    if not html:
        return None
    soup = BeautifulSoup(html, "html.parser")
    el = soup.select_one("#download-countdown")
    if el is None:
        return None
    try:
        countdown = int(el.get("data-countdown") or 0)
    except ValueError:
        countdown = 0
    return {
        "code": el.get("data-code") or "",
        "dl_token": el.get("data-dl-token") or "",
        "rand": el.get("data-rand") or "",
        "referer": el.get("data-referer") or "",
        "method": el.get("data-method") or "",
        "countdown": countdown,
        "has_password": (el.get("data-has-password") or "").lower() == "true",
    }


class FileKeeperHost(DownloadHost):
    host_id = "filekeeper"
    name = "FileKeeper"
    link_providers = ("FileKeeper",)

    def matches(self, url: str) -> bool:
        if not host_matches(url, _HOSTS):
            return False
        segments = [s for s in urlsplit(url).path.split("/") if s]
        return bool(segments) and re.fullmatch(r"[A-Za-z0-9_-]+", segments[0]) is not None

    def resolve(self, url: str, session) -> HostResult:
        page_url = url.split("#", 1)[0]
        session.notify("Fetching FileKeeper file page...")
        response = session.request(
            page_url, method="GET", headers={"Referer": FILEKEEPER_REFERER}
        )
        if response is None:
            return HostResult.failure(
                "filekeeper_network",
                "Could not connect to FileKeeper; the request timed out or failed",
            )
        if is_cloudflare_challenge(response):
            return HostResult.failure("filekeeper_cloudflare", _CF_MESSAGE)
        if not 200 <= response.status_code < 300:
            return HostResult.failure(
                "filekeeper_page_status",
                f"FileKeeper returned HTTP {response.status_code} for the file page",
            )
        meta = parse_filekeeper_page(getattr(response, "text", None))
        if not meta or not meta["code"] or not meta["dl_token"]:
            return HostResult.failure(
                "filekeeper_metadata_missing",
                "FileKeeper download metadata is missing from the page",
            )
        if meta["has_password"]:
            return HostResult.failure(
                "filekeeper_password", "FileKeeper file is password-protected"
            )
        # ponytail: the countdown is client-side only — POST immediately
        # instead of waiting it out.

        session.notify("Requesting FileKeeper download link...")
        response = session.request(
            page_url,
            method="POST",
            headers={"Referer": page_url, "Origin": FILEKEEPER_BASE_URL.rstrip("/")},
            data={
                "op": "download2",
                "id": meta["code"],
                "rand": meta["rand"],
                "dl_token": meta["dl_token"],
                "referer": meta["referer"],
                "method_free": meta["method"],
                "down_direct": "1",
            },
            # ponytail: do not follow — the direct URL is taken from the
            # redirect Location; following it would download the file body.
            follow_redirects=False,
        )
        if response is None:
            return HostResult.failure(
                "filekeeper_network",
                "Could not connect to FileKeeper while requesting the download link",
            )
        if is_cloudflare_challenge(response):
            return HostResult.failure("filekeeper_cloudflare", _CF_MESSAGE)
        location = response.headers.get("location") if response.headers else None
        if response.status_code in (301, 302, 303, 307, 308) and location:
            from urllib.parse import urljoin

            return HostResult.success(urljoin(page_url, location))
        if not 200 <= response.status_code < 300:
            return HostResult.failure(
                "filekeeper_download_status",
                f"FileKeeper download request returned HTTP {response.status_code}",
            )
        final_url = str(getattr(response, "url", "") or "")
        if final_url and not host_matches(final_url, _HOSTS):
            return HostResult.success(final_url)
        for href in _HREF_RE.findall(getattr(response, "text", "") or ""):
            if not host_matches(href, _HOSTS):
                return HostResult.success(href)
        return HostResult.failure(
            "filekeeper_no_direct_link",
            "FileKeeper did not return a direct download link (captcha may be required)",
        )
