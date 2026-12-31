"""GameBounty source provider."""

from __future__ import annotations

import base64
import binascii
import json
from urllib.parse import quote_plus, unquote, urljoin, urlsplit

from bs4 import BeautifulSoup

from ..constants import (
    GAMEBOUNTY_BASE_URL,
    GAMEBOUNTY_REFERER,
    GAMEBOUNTY_SEARCH_URL,
    RE_GAMEBOUNTY_URL,
)
from ..download_hosts import canonical_url, host_for_url, with_label_fragment
from ..extraction.cloudflare import CloudflareBypass
from ..models.data_models import SourcePagination, SourceResult
from .base import SourceError, SourceProvider

_SEARCH_PAGE_SIZE = 100


def decode_download_url(href: str | None) -> str | None:
    """Decode the base64 target from a GameBounty ``/api/dl/`` href."""
    if not href or "/api/dl/" not in href:
        return None
    try:
        path = urlsplit(href.strip()).path
    except ValueError:
        return None
    segments = [segment for segment in path.split("/") if segment]
    if not segments:
        return None
    encoded = unquote(segments[-1])
    padded = encoded + "=" * (-len(encoded) % 4)
    for decoder in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            decoded = decoder(padded).decode("utf-8").strip()
            parts = urlsplit(decoded)
            if parts.scheme.lower() in ("http", "https") and parts.hostname:
                return decoded
        except ValueError, UnicodeDecodeError, binascii.Error:
            continue
    return None


def parse_search_payload(
    payload, *, page: int = 1, base_url: str = GAMEBOUNTY_BASE_URL
) -> tuple[list[SourceResult], SourcePagination]:
    """Normalize a GameBounty search API JSON payload."""
    if isinstance(payload, list):
        raw_items = payload
    elif isinstance(payload, dict):
        inner = payload.get("data", payload)
        if isinstance(inner, list):
            raw_items = inner
        elif isinstance(inner, dict):
            if "results" in inner:
                raw_items = inner["results"]
            elif "items" in inner:
                raw_items = inner["items"]
            else:
                raise SourceError("Unexpected GameBounty search response format")
        else:
            raise SourceError("Unexpected GameBounty search response format")
    else:
        raise SourceError("Unexpected GameBounty search response format")
    if not isinstance(raw_items, list):
        raise SourceError("Unexpected GameBounty search results format")

    results: list[SourceResult] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("name") or "").strip()
        slug = str(item.get("slug") or "").strip()
        page_url = ""
        if slug:
            page_url = urljoin(base_url, slug)
        elif isinstance(item.get("url"), str) and item["url"].startswith(
            ("http://", "https://")
        ):
            page_url = item["url"]
        if not page_url:
            continue
        if not title:
            title = slug or "Untitled"
        version = str(item.get("version") or "").strip()
        size = str(item.get("size_human") or item.get("file_size") or "").strip()
        developer = str(item.get("developer") or "").strip()
        mirror_count = item.get("mirror_count")
        if mirror_count is None:
            mirror_count = item.get("mirrors_count")
        metadata: dict = {"slug": slug}
        if developer:
            metadata["developer"] = developer
        if mirror_count is not None:
            metadata["mirror_count"] = mirror_count
        results.append(
            SourceResult(
                source_id="gamebounty",
                source_name="GameBounty",
                title=title,
                page_url=page_url,
                file_size=size,
                version=version,
                additional_metadata=metadata,
            )
        )

    total_pages = page + 1 if len(raw_items) >= _SEARCH_PAGE_SIZE else page
    return results, SourcePagination(current_page=page, total_pages=max(1, total_pages))


def parse_game_page(html: str, *, page_url: str) -> tuple[str, list[dict], list[str]]:
    """Parse a GameBounty game page into title, mirrors, and supported links."""
    soup = BeautifulSoup(html or "", "html.parser")
    title_el = soup.find("h1") or soup.find("title")
    title = title_el.get_text(strip=True) if title_el else ""

    mirrors: list[dict] = []
    groups: dict[tuple[str | None, str | None], dict] = {}
    for anchor in soup.select("a[href*='/api/dl/']"):
        href = (anchor.get("href") or "").strip()
        if not href:
            continue
        container = anchor.find_parent(
            "div", class_=lambda classes: classes and "px-4" in classes
        )
        paragraphs = container.select("p") if container else []
        provider = paragraphs[0].get_text(strip=True) if len(paragraphs) > 0 else None
        description = (
            paragraphs[1].get_text(strip=True) if len(paragraphs) > 1 else None
        )
        provider = provider or None
        description = description or None
        label = (anchor.get_text(" ", strip=True) or "").strip()
        key = (provider, description)
        mirror = groups.get(key)
        if mirror is None:
            mirror = {
                "provider": provider,
                "description": description,
                "parts": [],
            }
            groups[key] = mirror
            mirrors.append(mirror)
        if any(part["dl_path"] == href for part in mirror["parts"]):
            continue
        decoded = decode_download_url(href)
        host = host_for_url(decoded) if decoded else None
        mirror["parts"].append(
            {
                "label": label or None,
                "dl_path": href,
                "url": decoded,
                "host": host.name if host else None,
            }
        )
        if host is not None:
            mirror["supported"] = True
            mirror.setdefault("hosts", [])
            if host.name not in mirror["hosts"]:
                mirror["hosts"].append(host.name)

    links: list[str] = []
    seen: set[str] = set()
    for mirror in mirrors:
        mirror.setdefault("supported", False)
        mirror.setdefault("hosts", [])
        for part in mirror["parts"]:
            decoded = part["url"]
            host = host_for_url(decoded) if decoded else None
            if host is None:
                continue
            candidate = decoded
            if not urlsplit(candidate).fragment and part["label"]:
                candidate = with_label_fragment(candidate, part["label"])
            canonical = canonical_url(decoded)
            if canonical in seen:
                continue
            seen.add(canonical)
            links.append(candidate)
    return title, mirrors, links


class GameBountyProvider(SourceProvider):
    source_id = "gamebounty"
    name = "GameBounty"
    base_url = GAMEBOUNTY_BASE_URL
    link_providers = ("DropDrive", "FilesYard", "Pixeldrain")

    def matches_url(self, url: str) -> bool:
        return bool(RE_GAMEBOUNTY_URL.match((url or "").strip()))

    def search(
        self, query: str, page: int = 1
    ) -> tuple[list[SourceResult], SourcePagination]:
        page = max(1, int(page))
        url = GAMEBOUNTY_SEARCH_URL.format(query=quote_plus(query), page=page)
        _, body, status, _ = CloudflareBypass().fetch(
            url, headers={"Referer": GAMEBOUNTY_REFERER}
        )
        if body is None or status != 200:
            raise SourceError(f"GameBounty search failed for {url} (status {status})")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            raise SourceError(
                f"GameBounty search returned invalid JSON: {exc}"
            ) from exc
        return parse_search_payload(payload, page=page, base_url=self.base_url)

    def fetch(self, url: str) -> SourceResult:
        url = (url or "").strip()
        _, html, status, _ = CloudflareBypass().fetch(
            url, headers={"Referer": GAMEBOUNTY_REFERER}
        )
        if html is None or status != 200:
            raise SourceError(f"GameBounty fetch failed for {url} (status {status})")
        title, mirrors, links = parse_game_page(html, page_url=url)
        if not mirrors:
            raise SourceError("GameBounty page has no download mirrors")
        if not links:
            raise SourceError(
                "GameBounty page has no supported download links "
                f"({len(mirrors)} mirror group(s) found, none from supported hosts)"
            )
        providers: list[str] = []
        for mirror in mirrors:
            for name in mirror.get("hosts", []):
                if name not in providers:
                    providers.append(name)
        return SourceResult(
            source_id=self.source_id,
            source_name=self.name,
            title=title or "Untitled",
            page_url=url,
            download_links=links,
            additional_metadata={
                "mirrors": mirrors,
                "providers": providers,
                "mirror_count": len(mirrors),
            },
        )
