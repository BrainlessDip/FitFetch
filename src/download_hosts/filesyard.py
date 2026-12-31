"""FilesYard file-page resolver."""

from __future__ import annotations

from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..constants import (
    FILESYARD_BASE_URL,
    FILESYARD_DOWNLOADING_URL,
    FILESYARD_REFERER,
    FILESYARD_WAIT_SECONDS,
)
from .base import DownloadHost, HostResult, host_matches, is_cloudflare_challenge

_HOSTS = {"filesyard.com", "www.filesyard.com"}


def parse_filesyard_metadata(html: str | None) -> dict[str, str] | None:
    if not html:
        return None
    soup = BeautifulSoup(html, "html.parser")
    button = soup.select_one("button.download-button") or soup.select_one(
        "button[data-file-id]"
    )
    if button is None:
        return None
    return {
        "file_id": str(button.get("data-file-id") or "").strip(),
        "file_name": str(button.get("data-file-name") or "").strip(),
        "stat_id": str(button.get("data-stat-id") or "").strip(),
        "file_link": str(button.get("data-file-link") or "").strip(),
    }


def _json_object(response) -> dict | None:
    try:
        data = response.json()
    except Exception:
        return None
    return data if isinstance(data, dict) else None


_CF_MESSAGE = "Cloudflare challenge blocked FilesYard; browser verification is not supported for this host"


def _is_http_url(value) -> bool:
    return isinstance(value, str) and value.strip().lower().startswith(
        ("http://", "https://")
    )


class FilesYardHost(DownloadHost):
    host_id = "filesyard"
    name = "FilesYard"
    link_providers = ("FilesYard",)

    def matches(self, url: str) -> bool:
        return host_matches(url, _HOSTS)

    def resolve(self, url: str, session) -> HostResult:
        page_url = url.split("#", 1)[0]
        session.notify("Fetching FilesYard file page...")
        response = session.request(
            page_url,
            method="GET",
            headers={"Referer": FILESYARD_REFERER},
        )
        if response is None:
            return HostResult.failure(
                "filesyard_network",
                "Could not connect to FilesYard; the request timed out or failed",
            )
        if is_cloudflare_challenge(response):
            return HostResult.failure("filesyard_cloudflare", _CF_MESSAGE)
        if not 200 <= response.status_code < 300:
            return HostResult.failure(
                "filesyard_page_status",
                f"FilesYard returned HTTP {response.status_code} for the file page",
            )
        meta = parse_filesyard_metadata(getattr(response, "text", None))
        if (
            not meta
            or not meta["file_id"]
            or not meta["stat_id"]
            or not meta["file_link"]
        ):
            return HostResult.failure(
                "filesyard_metadata_missing",
                "FilesYard download button metadata is missing",
            )

        wait_message = f"Waiting {FILESYARD_WAIT_SECONDS}s for FilesYard cooldown before downloading..."
        if not session.wait(FILESYARD_WAIT_SECONDS, status=wait_message):
            return HostResult.failure(
                "filesyard_cancelled", "FilesYard extraction was cancelled"
            )

        payload = {
            "u_id": meta["file_id"],
            "s_id": meta["stat_id"],
            "file_link": meta["file_link"],
            "ab": 0,
        }
        session.notify("Requesting FilesYard download link...")
        response = session.request(
            FILESYARD_DOWNLOADING_URL,
            method="POST",
            headers={
                "Referer": page_url,
                "Origin": "https://filesyard.com",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            json=payload,
            follow_redirects=False,
        )
        if response is None:
            return HostResult.failure(
                "filesyard_network",
                "Could not connect to FilesYard while requesting the download link",
            )
        if is_cloudflare_challenge(response):
            return HostResult.failure("filesyard_cloudflare", _CF_MESSAGE)
        if not 200 <= response.status_code < 300:
            return HostResult.failure(
                "filesyard_download_status",
                f"FilesYard returned HTTP {response.status_code} for the download request",
            )
        data = _json_object(response)
        if data is None:
            return HostResult.failure(
                "filesyard_invalid_json",
                "FilesYard returned an invalid JSON response",
            )
        direct_url = data.get("download_url")
        if data.get("success") and _is_http_url(direct_url):
            return HostResult.success(urljoin(FILESYARD_BASE_URL, direct_url.strip()))
        detail = data.get("error") or data.get("message") or "no download URL returned"
        return HostResult.failure(
            "filesyard_download_rejected",
            f"FilesYard rejected the download request: {detail}",
        )
