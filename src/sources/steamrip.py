"""SteamRip source provider."""

from __future__ import annotations

import re
from urllib.parse import quote_plus, urljoin

from ..constants import (
    RE_STEAMRIP_URL,
    STEAMRIP_BASE_URL,
    STEAMRIP_REFERER,
)
from ..extraction.cloudflare import CloudflareBypass
from ..models.data_models import SourcePagination, SourceResult
from .base import SourceError, SourceProvider


def _parse_list_block(block) -> dict:
    data: dict = {}
    if not block:
        return data
    for li in block.select("li"):
        strong = li.find("strong")
        if strong:
            key = strong.get_text(strip=True).rstrip(":").strip()
            strong.extract()
            value = li.get_text(strip=True)
        else:
            text = li.get_text(strip=True)
            if ":" in text:
                key, value = text.split(":", 1)
                key, value = key.strip(), value.strip()
            else:
                key, value = text, None
        if key:
            data[key] = value
    return data


def _value_for(data: dict, *names: str) -> str:
    wanted = {name.lower() for name in names}
    for key, value in data.items():
        if key.strip().lower() in wanted and value:
            return str(value)
    return ""


class SteamRipProvider(SourceProvider):
    source_id = "steamrip"
    name = "SteamRip"
    base_url = STEAMRIP_BASE_URL
    link_providers = ("BZZHR",)

    def matches_url(self, url: str) -> bool:
        return bool(RE_STEAMRIP_URL.match(url or ""))

    def search(
        self, query: str, page: int = 1
    ) -> tuple[list[SourceResult], SourcePagination]:
        from bs4 import BeautifulSoup

        base = (
            f"{STEAMRIP_BASE_URL}page/{page}/" if page > 1 else STEAMRIP_BASE_URL
        )
        url = f"{base}?s={quote_plus(query)}"
        _, html, status, _ = CloudflareBypass().fetch(
            url, headers={"Referer": STEAMRIP_REFERER}
        )
        if not html or status != 200:
            raise SourceError(f"Search failed for {url} (status {status})")

        soup = BeautifulSoup(html, "html.parser")
        grid = soup.find("div", id="masonry-grid")
        if not grid:
            return [], SourcePagination(current_page=page, total_pages=1)

        bricks = grid.select("div.masonry-brick")
        if not bricks:
            bricks = grid.select("div.container-wrapper.post-element")

        results: list[SourceResult] = []
        for brick in bricks:
            classes = brick.get("class", [])
            if "grid-sizer" in classes or "gutter-sizer" in classes:
                continue

            link = brick.select_one("a.all-over-thumb-link")
            href = link.get("href") if link else None
            if not href:
                continue
            url_abs = urljoin(STEAMRIP_BASE_URL, href)

            sr_el = brick.select_one(
                "a.all-over-thumb-link span.screen-reader-text"
            )
            screen_reader_title = (
                sr_el.get_text(strip=True) if sr_el else None
            )

            tag_el = brick.select_one("span.tagmetafield")
            tag = tag_el.get_text(strip=True) if tag_el else None

            post_title_el = brick.select_one("h2.the-post-title")
            meta = None
            title = None
            if post_title_el:
                meta_el = post_title_el.select_one("span.game-meta-line")
                if meta_el:
                    meta = meta_el.get_text(strip=True)
                    meta_el.extract()
                title = post_title_el.get_text(strip=True)

            if not title:
                thumb_title_el = brick.select_one("h2.thumb-title a")
                if thumb_title_el:
                    title = thumb_title_el.get_text(strip=True)

            slide = brick.select_one("div.slide")
            thumbnail = slide.get("data-back") if slide else None
            thumbnail_webp = slide.get("data-back-webp") if slide else None

            results.append(
                SourceResult(
                    source_id=self.source_id,
                    source_name=self.name,
                    title=title or screen_reader_title or "Untitled",
                    page_url=url_abs,
                    date=meta or "",
                    category=tag or "",
                    tags=[tag] if tag else [],
                    additional_metadata={
                        "meta": meta,
                        "screen_reader_title": screen_reader_title,
                        "thumbnail": thumbnail,
                        "thumbnail_webp": thumbnail_webp,
                    },
                )
            )

        total_pages = page
        for page_link in soup.select(
            "a.page-numbers, a.nextpostslink, a.prev.page-numbers"
        ):
            text = page_link.get_text(strip=True)
            page_href = page_link.get("href", "")
            match = re.search(r"/page/(\d+)/", page_href)
            if match:
                total_pages = max(total_pages, int(match.group(1)))
            elif text.isdigit():
                total_pages = max(total_pages, int(text))

        return results, SourcePagination(
            current_page=page, total_pages=max(1, total_pages)
        )

    def fetch(self, url: str) -> SourceResult:
        from bs4 import BeautifulSoup

        _, html, status, _ = CloudflareBypass().fetch(
            url, headers={"Referer": STEAMRIP_REFERER}
        )
        if not html or status != 200:
            raise SourceError(f"Fetch failed for {url} (status {status})")

        soup = BeautifulSoup(html, "html.parser")
        content = soup.select_one("div.entry-content.entry.clearfix")
        if not content:
            raise SourceError("SteamRip page content not found")

        links: list[str] = []

        def add_link(href: str) -> None:
            absolute = urljoin(STEAMRIP_BASE_URL, href.strip())
            if absolute.startswith(("http://", "https://")) and absolute not in links:
                links.append(absolute)

        for p in content.select("p"):
            strong = p.find("strong")
            if strong and "BZZHR" in strong.get_text(strip=True):
                a = p.find("a", href=True)
                if a:
                    add_link(a["href"])

        for a in content.find_all("a", href=True):
            if "bzzhr.to" in a["href"]:
                add_link(a["href"])

        system_reqs: dict = {}
        for h4 in content.select("h4"):
            if "SYSTEM REQUIREMENTS" in h4.get_text(strip=True).upper():
                checklist = h4.find_next_sibling("div", class_="checklist")
                if checklist:
                    system_reqs = _parse_list_block(checklist)
                break

        game_info: dict = {}
        for h4 in content.select("h4"):
            if "GAME INFO" in h4.get_text(strip=True).upper():
                plus = h4.find_next_sibling("div", class_="plus")
                if plus:
                    game_info = _parse_list_block(plus)
                break

        h2 = content.find("h2")
        title = h2.get_text(strip=True) if h2 else ""

        return SourceResult(
            source_id=self.source_id,
            source_name=self.name,
            title=title,
            page_url=url,
            download_links=links,
            file_size=_value_for(game_info, "file size", "size", "filesize"),
            version=_value_for(game_info, "version"),
            release_date=_value_for(game_info, "release date", "released"),
            system_requirements=system_reqs,
            additional_metadata=game_info,
        )
