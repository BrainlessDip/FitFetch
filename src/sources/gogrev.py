"""gog-rev.com source provider.

Game pages carry encrypted download payloads in a runtime-named attribute
(e.g. ``data-xbrblzstng``). The page's inline script injects the runtime
slot, payload attribute name, and a 32-byte ``linkKey``; each payload is
``base64url([version=1][salt_len][salt][ciphertext])`` and decrypts to the
real download URL (see :func:`decrypt_gogrev_token`).
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

from bs4 import BeautifulSoup

from ..constants import (
    GOGREV_BASE_URL,
    GOGREV_REFERER,
    GOGREV_SEARCH_URL,
    RE_GOGREV_URL,
)
from ..download_hosts import (
    canonical_url,
    host_for_url,
    is_magnet_link,
    with_label_fragment,
)
from ..extraction.cloudflare import CloudflareBypass
from ..logger import logger
from ..models.data_models import SourcePagination, SourceResult
from .base import SourceError, SourceProvider

# --------------------------------------------------------------------------- #
# Token cipher
# --------------------------------------------------------------------------- #


def b64url_to_bytes(token: str) -> bytes:
    s = token.replace("-", "+").replace("_", "/")
    pad = "=" * ((4 - len(s) % 4) % 4)
    return base64.b64decode(s + pad, validate=False)


def _rotl(g: int, y: int) -> int:
    return ((g << y) | (g >> (8 - y))) & 0xFF


def _rotr(g: int, y: int) -> int:
    return ((g >> y) | (g << (8 - y))) & 0xFF


def _bitrev(v: int) -> int:
    b = 0
    for i in range(8):
        b = (b << 1) | ((v >> i) & 1)
    return b


L_VARIANTS: dict[str, Callable[[int, int], int]] = {
    "rotl": _rotl,
    "rotr": _rotr,
    "rotl_bitrev": lambda g, y: _bitrev(_rotl(g, y)),
    "rotr_bitrev": lambda g, y: _bitrev(_rotr(g, y)),
    "identity": lambda g, y: g,
}


def decrypt_gogrev_token(
    token: str, key: list[int], l_fn: Callable[[int, int], int]
) -> str:
    if not token or not key:
        return ""
    try:
        raw = b64url_to_bytes(token)
    except (binascii.Error, ValueError):
        return ""

    if len(raw) < 4 or raw[0] != 1:
        return ""
    salt_len = raw[1]
    cipher_start = 2 + salt_len
    if salt_len < 8 or cipher_start >= len(raw):
        return ""

    salt = raw[2:cipher_start]
    cipher = raw[cipher_start:]
    plain = bytearray(len(cipher))

    for i, cbyte in enumerate(cipher):
        k1 = key[(i + salt[i % salt_len]) % len(key)]
        k2 = salt[(i * 5 + 3) % salt_len]
        mask = (k1 + k2 + ((i * 31 + 17) & 0xFF)) & 0xFF
        mixed = cbyte ^ mask
        plain[i] = l_fn(mixed, (i % 5) + 1)

    return plain.decode("utf-8", errors="replace")


def _is_valid_decoded_url(text: str) -> bool:
    if not text or any(ch.isspace() or ord(ch) < 0x20 for ch in text):
        return False
    if text.lower().startswith("magnet:?"):
        return True
    try:
        parts = urlsplit(text)
    except ValueError:
        return False
    return parts.scheme.lower() in ("http", "https") and bool(parts.hostname)


def decrypt_gogrev_to_url(token: str, key: list[int]) -> tuple[str, str | None]:
    """Try every L variant; return ``(url, winning_variant)`` or ``("", None)``."""
    for name, fn in L_VARIANTS.items():
        out = decrypt_gogrev_token(token, key, fn)
        if _is_valid_decoded_url(out):
            return out, name
    return "", None


# --------------------------------------------------------------------------- #
# Runtime extraction / page parsing
# --------------------------------------------------------------------------- #


@dataclass
class GogRevRuntime:
    slot: str
    payload_attribute: str
    key: list[int]


_KEY_ARRAY_RE = re.compile(r"const\s+linkKey\s*=\s*\[([^\]]+)\]")
_PAYLOAD_ATTR_RE = re.compile(r'const\s+linkPayloadAttribute\s*=\s*["\']([^"\']+)["\']')
_RUNTIME_SLOT_RE = re.compile(r'const\s+linkRuntimeSlot\s*=\s*["\']([^"\']+)["\']')
_DOM_RUNTIME_RE = re.compile(r'data-link-runtime\s*=\s*["\']([^"\']+)["\']')


def extract_gogrev_runtime(html: str) -> GogRevRuntime:
    key_match = _KEY_ARRAY_RE.search(html)
    payload_match = _PAYLOAD_ATTR_RE.search(html)
    slot_match = _RUNTIME_SLOT_RE.search(html)
    dom_slot_match = _DOM_RUNTIME_RE.search(html)

    slot = slot_match or dom_slot_match
    slot_value = slot.group(1) if slot else ""

    if not key_match:
        raise RuntimeError("could not find `const linkKey = [...]` in page HTML")

    key = [int(x.strip()) & 0xFF for x in key_match.group(1).split(",") if x.strip()]
    if not key:
        raise RuntimeError("linkKey array parsed empty")

    payload_attr = payload_match.group(1) if payload_match else "data-xbrblzstng"

    return GogRevRuntime(slot=slot_value, payload_attribute=payload_attr, key=key)


def _slug_and_url(slug_or_url: str) -> tuple[str, str]:
    """Normalize a bare slug, ``games/<slug>``, or full URL to ``(slug, canonical_url)``."""
    text = (slug_or_url or "").strip()
    slug = ""
    if text.lower().startswith(("http://", "https://")):
        segments = [s for s in urlsplit(text).path.split("/") if s]
        if len(segments) >= 2 and segments[0] == "games":
            slug = segments[1]
        elif segments:
            slug = segments[-1]
    else:
        slug = text.strip("/")
        if slug.startswith("games/"):
            slug = slug[len("games/"):]
        slug = slug.split("/")[0]
    url = f"{GOGREV_BASE_URL}games/{slug}" if slug else text
    return slug, url


_SIZE_RE = re.compile(r"([\d.]+)\s*(B|KB|MB|GB|TB)\b", re.IGNORECASE)
_SIZE_MULTIPLIERS = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3, "TB": 1024**4}


def parse_size_bytes(label: str | None) -> int | None:
    """Parse a size badge like ``5.75 GB`` into bytes (``None`` if unknown)."""
    if not label:
        return None
    match = _SIZE_RE.search(label)
    if not match:
        return None
    return int(round(float(match.group(1)) * _SIZE_MULTIPLIERS[match.group(2).upper()]))


def _row_metadata(row) -> dict:
    """Extract filename/size/section/platform from a download-button-row."""
    meta: dict = {
        "filename": None,
        "size_label": None,
        "size_bytes": None,
        "section": None,
        "platform": None,
    }
    if row is None:
        return meta
    label_el = row.select_one(".download-mirror-label span") or row.select_one(
        ".download-mirror-label"
    )
    if label_el is not None:
        meta["filename"] = label_el.get_text(" ", strip=True) or None
    badge = row.select_one(".download-size-badge")
    if badge is not None:
        meta["size_label"] = badge.get_text(" ", strip=True) or None
    meta["size_bytes"] = parse_size_bytes(meta["size_label"])
    group = row.find_parent(class_="download-group")
    if group is not None:
        divider = group.select_one(".section-divider-text")
        if divider is not None:
            meta["section"] = divider.get_text(" ", strip=True) or None
    build = row.find_parent(class_="archive-build")
    if build is not None:
        name_el = build.select_one(".archive-build__name")
        if name_el is not None:
            meta["platform"] = name_el.get_text(" ", strip=True) or None
    return meta


def parse_gogrev_page(html: str, page_url: str = "") -> dict:
    """Parse a gog-rev game page into title/slug/runtime/payloads (decrypted)."""
    slug, url = _slug_and_url(page_url) if page_url else ("", "")
    soup = BeautifulSoup(html or "", "html.parser")
    title_el = soup.find("h1") or soup.find("title")
    title = title_el.get_text(strip=True) if title_el else ""

    runtime = extract_gogrev_runtime(html or "")

    payloads: list[dict] = []
    for el in soup.select(f"[{runtime.payload_attribute}]"):
        token = el.get(runtime.payload_attribute)
        if token is None:
            continue
        payloads.append(
            {
                "host": el.get("data-host"),
                "label": el.get_text(strip=True) or None,
                "token": token,
                "sealed_link": el.get("data-sealed-link"),
                "decoded_url": None,
                "l_variant": None,
                "error": None,
                **_row_metadata(el.find_parent(class_="download-button-row")),
            }
        )

    for payload in payloads:
        decoded, variant = decrypt_gogrev_to_url(payload["token"], runtime.key)
        if decoded:
            payload["decoded_url"] = decoded
            payload["l_variant"] = variant
            logger.debug(
                "[gog-rev] Decrypted %s link successfully", payload["host"] or "unknown"
            )
        else:
            payload["error"] = "decryption failed: no L variant produced a valid URL"
            logger.warning("[gog-rev] Failed to decrypt payload (host=%s)", payload["host"])

    logger.info("[gog-rev] Found %d download payloads", len(payloads))
    return {
        "url": url,
        "slug": slug,
        "title": title,
        "runtime": {
            "slot": runtime.slot,
            "payload_attribute": runtime.payload_attribute,
            "key": list(runtime.key),
        },
        "payloads": payloads,
    }


# --------------------------------------------------------------------------- #
# Extraction cache (memory-only)
# --------------------------------------------------------------------------- #

# ponytail: lock guards dict access only; concurrent same-URL fetches may both
# fetch and last-write-wins (still correct). Hold the lock across the fetch
# if duplicate requests ever matter.
_GOGREV_EXTRACTED: dict[str, dict] = {}
_CACHE_LOCK = threading.Lock()


def get_extracted_gogrev(slug_or_url: str) -> dict | None:
    _, url = _slug_and_url(slug_or_url)
    with _CACHE_LOCK:
        return _GOGREV_EXTRACTED.get(url)


def extract_gogrev_links(slug_or_url: str, refresh: bool = False) -> dict:
    """Fetch (or return cached) decrypted download payloads for a gog-rev game."""
    slug, url = _slug_and_url(slug_or_url)
    if not refresh:
        cached = get_extracted_gogrev(url)
        if cached is not None:
            logger.debug("[gog-rev] cache hit for %s", url)
            return cached

    logger.info("[gog-rev] Fetching game page...")
    _, html, status, _ = CloudflareBypass().fetch(
        url, headers={"Referer": GOGREV_REFERER}
    )
    if not html or status != 200:
        raise SourceError(f"gog-rev fetch failed for {url} (status {status})")

    try:
        data = parse_gogrev_page(html, page_url=url)
    except RuntimeError as exc:
        raise SourceError(f"gog-rev page has no runtime configuration: {exc}") from exc

    with _CACHE_LOCK:
        _GOGREV_EXTRACTED[url] = data

    available = sum(1 for p in data["payloads"] if p["decoded_url"])
    logger.info(
        "[gog-rev] Extraction completed: %d/%d links available",
        available,
        len(data["payloads"]),
    )
    return data


# --------------------------------------------------------------------------- #
# Search (cached initialGames catalog)
# --------------------------------------------------------------------------- #

_GOGREV_CACHE: dict = {"games": [], "query": None}
_INITIAL_GAMES_RE = re.compile(r"const\s+initialGames\s*=\s*(\[.*?\]);", re.S)


def parse_initial_games(html: str) -> list[dict]:
    match = _INITIAL_GAMES_RE.search(html or "")
    if not match:
        raise SourceError("gog-rev search page has no initialGames array")
    try:
        games = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise SourceError(f"gog-rev search returned invalid JSON: {exc}") from exc
    if not isinstance(games, list):
        raise SourceError("gog-rev search returned unexpected initialGames format")
    return [g for g in games if isinstance(g, dict)]


def fetch_gogrev_games(query: str = "a") -> list[dict]:
    url = GOGREV_SEARCH_URL.format(query=quote(query))
    _, html, status, _ = CloudflareBypass().fetch(
        url, headers={"Referer": GOGREV_REFERER}
    )
    if not html or status != 200:
        raise SourceError(f"gog-rev search failed for {url} (status {status})")
    return parse_initial_games(html)


def get_gogrev_games(refresh: bool = False, query: str = "a") -> list[dict]:
    """Return the in-memory cached gog-rev catalog, fetching it once if empty."""
    with _CACHE_LOCK:
        if refresh or not _GOGREV_CACHE["games"]:
            games = fetch_gogrev_games(query=query)
            _GOGREV_CACHE["games"] = games
            _GOGREV_CACHE["query"] = query
            logger.info("[gog-rev] search catalog cached: %d games", len(games))
        return _GOGREV_CACHE["games"]


def _gogrev_matches(game: dict, term: str) -> bool:
    haystack_parts = [
        str(game.get("title") or ""),
        str(game.get("slug") or ""),
        str(game.get("developer") or ""),
        str(game.get("publisher") or ""),
        " ".join(game.get("genres") or []),
        " ".join(game.get("tags") or []),
    ]
    return term.lower() in " ".join(haystack_parts).lower()


def search_gogrev_cached(games: list[dict], query: str) -> list[dict]:
    """Filter cached games by a case-insensitive substring across key fields."""
    terms = [t for t in query.lower().split() if t]
    if not terms:
        return games
    return [g for g in games if all(_gogrev_matches(g, t) for t in terms)]


def _group_mirrors(payloads: list[dict]) -> list[dict]:
    """Group payloads into mirrors of the same archive (section + filename)."""
    mirrors: list[dict] = []
    groups: dict[tuple, dict] = {}
    for index, payload in enumerate(payloads):
        key = (
            payload.get("section"),
            payload.get("platform"),
            payload.get("filename") or f"payload-{index}",
        )
        mirror = groups.get(key)
        if mirror is None:
            mirror = {
                "section": payload.get("section"),
                "filename": payload.get("filename"),
                "size_label": payload.get("size_label"),
                "size_bytes": payload.get("size_bytes"),
                "platform": payload.get("platform"),
                "hosts": [],
                "parts": [],
            }
            groups[key] = mirror
            mirrors.append(mirror)
        mirror["parts"].append(
            {
                field: payload.get(field)
                for field in (
                    "host",
                    "label",
                    "filename",
                    "decoded_url",
                    "l_variant",
                    "error",
                    "sealed_link",
                )
            }
        )
    return mirrors


# --------------------------------------------------------------------------- #
# Provider
# --------------------------------------------------------------------------- #


class GogRevProvider(SourceProvider):
    source_id = "gogrev"
    name = "GogRev"
    base_url = GOGREV_BASE_URL
    # fetch() accepts any registered download host generically; these are the
    # resolvable hosts seen on gog-rev pages (Gofile/1Fichier/VikingFile are
    # decrypted and kept in metadata only).
    link_providers = ("Pixeldrain", "DropDrive", "Mocha", "FileKeeper")

    def matches_url(self, url: str) -> bool:
        return bool(RE_GOGREV_URL.match((url or "").strip()))

    def search(
        self, query: str, page: int = 1
    ) -> tuple[list[SourceResult], SourcePagination]:
        matches = search_gogrev_cached(get_gogrev_games(), query)
        results: list[SourceResult] = []
        for game in matches:
            slug = str(game.get("slug") or "").strip()
            if not slug:
                continue
            metadata: dict = {"slug": slug}
            for field in ("developer", "publisher"):
                if game.get(field):
                    metadata[field] = str(game[field])
            if game.get("genres"):
                metadata["genres"] = list(game["genres"])
            results.append(
                SourceResult(
                    source_id=self.source_id,
                    source_name=self.name,
                    title=str(game.get("title") or slug or "Untitled"),
                    page_url=f"{GOGREV_BASE_URL}games/{slug}",
                    file_size=str(game.get("downloadSizeBadge") or ""),
                    version=str(game.get("currentVersion") or ""),
                    additional_metadata=metadata,
                )
            )
        return results, SourcePagination(current_page=1, total_pages=1)

    def fetch(self, url: str) -> SourceResult:
        data = extract_gogrev_links(url)
        payloads: list[dict] = data["payloads"]
        if not payloads:
            raise SourceError("gog-rev page has no download payloads")

        links: list[str] = []
        seen: set[str] = set()
        providers: list[str] = []
        for payload in payloads:
            decoded = payload["decoded_url"]
            if not decoded:
                continue
            frag_label = payload["filename"] or payload["label"]
            if is_magnet_link(decoded):
                key = decoded.split("#", 1)[0]
                if key in seen:
                    continue
                seen.add(key)
                candidate = decoded
                if frag_label:
                    candidate = with_label_fragment(candidate, frag_label)
                links.append(candidate)
                if "Magnet" not in providers:
                    providers.append("Magnet")
                continue
            host = host_for_url(decoded)
            if host is None:
                continue
            candidate = decoded
            if not urlsplit(candidate).fragment and frag_label:
                candidate = with_label_fragment(candidate, frag_label)
            canonical = canonical_url(decoded)
            if canonical in seen:
                continue
            seen.add(canonical)
            links.append(candidate)
            if host.name not in providers:
                providers.append(host.name)

        if not links:
            raise SourceError(
                "gog-rev page has no supported download links "
                f"({len(payloads)} payload(s) found, none from supported hosts)"
            )

        mirrors = _group_mirrors(payloads)
        for mirror in mirrors:
            for part in mirror["parts"]:
                part_host = host_for_url(part["decoded_url"]) if part["decoded_url"] else None
                if part_host is not None and part_host.name not in mirror["hosts"]:
                    mirror["hosts"].append(part_host.name)

        runtime = data["runtime"]
        return SourceResult(
            source_id=self.source_id,
            source_name=self.name,
            title=data["title"] or "Untitled",
            page_url=data["url"],
            download_links=links,
            additional_metadata={
                "slug": data["slug"],
                "payloads": payloads,
                "mirrors": mirrors,
                "providers": providers,
                "payload_count": len(payloads),
                "runtime": {
                    "slot": runtime["slot"],
                    "payload_attribute": runtime["payload_attribute"],
                },
            },
        )
