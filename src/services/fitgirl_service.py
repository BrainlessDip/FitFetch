"""FitGirl repack page fetching service."""

from __future__ import annotations

import re as _re

from ..extraction.cloudflare import CloudflareBypass


class FitGirlService(CloudflareBypass):
    """Fetches a FitGirl repack page and extracts download links."""

    @classmethod
    def fetch_links(cls, url: str) -> tuple[list[str], str]:
        """Fetch *url* and return ``(links, size_info)``.

        Raises:
            Exception: On network or parsing errors.
        """
        from bs4 import BeautifulSoup

        _, html, status, _ = cls().fetch(url)
        if not html:
            raise RuntimeError(f"Fetch failed for {url} (status {status})")

        soup = BeautifulSoup(html, "html.parser")

        links = list(
            {
                a["href"]
                for a in soup.find_all("a", href=True)
                if "fuckingfast.co" in a["href"]
            }
        )

        size_pattern = _re.compile(
            r"(Original Size|Repack Size)\s*:\s*(from\s+)?([\d.]+(?:\s*/\s*[\d.]+)?\s*\w+)",
            _re.IGNORECASE,
        )
        sizes: list[str] = []
        for label, prefix, value in size_pattern.findall(html):
            sizes.append(f"{label}: {prefix or ''}{value}")
        size_info = " | ".join(sizes) if sizes else ""

        return links, size_info
