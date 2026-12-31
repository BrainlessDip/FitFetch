"""Pixeldrain direct-link generation."""

from __future__ import annotations

import re

from ..constants import PIXELDRAIN_BASE_URL
from .base import DownloadHost, HostResult, _split, host_matches

_HOSTS = {"pixeldrain.com", "www.pixeldrain.com"}
_PATH_RE = re.compile(r"^/(?:u|api/file)/([A-Za-z0-9_-]+)/?$")


def parse_pixeldrain_id(url: str) -> str | None:
    parts = _split(url)
    if parts is None or not host_matches(url, _HOSTS):
        return None
    match = _PATH_RE.match(parts.path)
    return match.group(1) if match else None


class PixeldrainHost(DownloadHost):
    host_id = "pixeldrain"
    name = "Pixeldrain"
    link_providers = ("Pixeldrain",)

    def matches(self, url: str) -> bool:
        return parse_pixeldrain_id(url) is not None

    def resolve(self, url: str, session) -> HostResult:
        file_id = parse_pixeldrain_id(url)
        if not file_id:
            return HostResult.failure(
                "pixeldrain_invalid_url",
                f"Not a supported Pixeldrain link: {url}",
            )
        return HostResult.success(f"{PIXELDRAIN_BASE_URL}api/file/{file_id}?download")
