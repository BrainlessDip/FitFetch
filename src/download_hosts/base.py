"""Shared types and URL helpers for download hosts."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit, urlunsplit

if TYPE_CHECKING:
    from .session import DownloadSession


@dataclass(frozen=True)
class HostError:
    code: str
    message: str


@dataclass(frozen=True)
class HostResult:
    direct_url: str | None = None
    error: HostError | None = None

    @classmethod
    def success(cls, direct_url: str) -> HostResult:
        return cls(direct_url=direct_url)

    @classmethod
    def failure(cls, code: str, message: str) -> HostResult:
        return cls(error=HostError(code, message))

    @property
    def ok(self) -> bool:
        return self.direct_url is not None and self.error is None


class DownloadHost(ABC):
    """Resolves one host's file-page links into direct download URLs."""

    host_id: str
    name: str
    link_providers: tuple[str, ...]

    @abstractmethod
    def matches(self, url: str) -> bool:
        """Return whether this host handles ``url``."""

    @abstractmethod
    def resolve(self, url: str, session: DownloadSession) -> HostResult:
        """Resolve ``url`` to a direct download URL or a structured error."""


def _split(url: str):
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    return parts


def host_matches(url: str, domains: set[str]) -> bool:
    parts = _split(url)
    if parts is None:
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    return host in domains


def is_magnet_link(url: str) -> bool:
    """Return whether *url* is a ``magnet:?`` link (no HTTP resolution needed)."""
    return isinstance(url, str) and url.strip().lower().startswith("magnet:?")


def magnet_base_link(url: str) -> str:
    """Return the magnet link without any appended ``#label`` fragment."""
    return url.strip().split("#", 1)[0]


def countable_link_count(urls) -> int:
    """Count links toward displayed link totals (magnet parts are excluded)."""
    return sum(1 for url in urls if not is_magnet_link(url))


def label_fragment(url: str) -> str:
    """Return a link's part label: its fragment, else its last path segment."""
    parts = _split(url)
    if parts is None:
        return ""
    if parts.fragment:
        return unquote(parts.fragment)
    segments = [segment for segment in parts.path.split("/") if segment]
    return unquote(segments[-1]) if segments else ""


def with_label_fragment(url: str, label: str) -> str:
    """Attach a display/check label to a resolved URL."""
    cleaned = "_".join(str(label).replace("#", " ").split())
    if not cleaned:
        return url
    return f"{url.split('#', 1)[0]}#{cleaned}"


def canonical_url(url: str) -> str:
    """Normalize a URL for deduplication, ignoring fragments."""
    parts = _split(url)
    if parts is None:
        return url.strip()
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower().rstrip(".")
    try:
        port = parts.port
    except ValueError:
        port = None
    if port and not (
        (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    ):
        netloc = f"{host}:{port}"
    else:
        netloc = host
    path = parts.path.rstrip("/")
    return urlunsplit((scheme, netloc, path, parts.query, ""))


def is_cloudflare_challenge(response) -> bool:
    status = getattr(response, "status_code", None)
    if status not in (403, 503):
        return False
    headers = getattr(response, "headers", None) or {}
    if str(headers.get("cf-mitigated", "")).lower() == "challenge":
        return True
    body = (getattr(response, "text", "") or "").lower()
    markers = (
        "just a moment",
        "cf-challenge",
        "challenge-platform",
        "attention required",
        "checking your browser",
    )
    return any(marker in body for marker in markers)
