"""Mocha share links (api.mocha.my).

Flow: validate the share via the public API, exchange a browser-minted
Turnstile token at ``/api/turnstile/verify`` for a single-use download
ticket, then fetch ``/download?ticket=…`` for the direct URL redirect
(``probe=1`` only validates the ticket and returns no URL).
Workers mint tokens in the browser and hand them over via
``session.turnstile_tokens``; without one, resolution fails cleanly.
"""

from __future__ import annotations

import re

from ..constants import MOCHA_API_BASE_URL
from .base import DownloadHost, HostResult, _split, host_matches

_HOSTS = {"mocha.my", "www.mocha.my"}
_PATH_RE = re.compile(r"^/share/([A-Za-z0-9_-]+)/?$")


def parse_mocha_token(url: str) -> str | None:
    parts = _split(url)
    if parts is None or not host_matches(url, _HOSTS):
        return None
    match = _PATH_RE.match(parts.path)
    return match.group(1) if match else None


class MochaHost(DownloadHost):
    host_id = "mocha"
    name = "Mocha"
    link_providers = ("Mocha",)

    def matches(self, url: str) -> bool:
        return parse_mocha_token(url) is not None

    def resolve(self, url: str, session) -> HostResult:
        token = parse_mocha_token(url)
        if not token:
            return HostResult.failure(
                "mocha_invalid_url", f"Not a supported Mocha link: {url}"
            )
        api_url = f"{MOCHA_API_BASE_URL}/api/shares/{token}"
        session.notify("Fetching Mocha share info...")
        response = session.request(
            api_url, method="GET", headers={"Accept": "application/json"}
        )
        if response is None:
            return HostResult.failure(
                "mocha_network", "Could not connect to Mocha; the request timed out"
            )
        if response.status_code == 404:
            return HostResult.failure("mocha_not_found", "Mocha share not found")
        if not 200 <= response.status_code < 300:
            return HostResult.failure(
                "mocha_share_status",
                f"Mocha share lookup returned HTTP {response.status_code}",
            )
        try:
            share = (response.json() or {}).get("share") or {}
        except ValueError:
            return HostResult.failure(
                "mocha_invalid_response", "Mocha share lookup returned invalid JSON"
            )
        if share.get("passwordProtected"):
            return HostResult.failure(
                "mocha_password", "Mocha share is password-protected"
            )
        if share.get("dmcaLocked"):
            return HostResult.failure("mocha_dmca", "Mocha share is DMCA-locked")
        if share.get("status") != "ready":
            return HostResult.failure(
                "mocha_not_ready",
                f"Mocha share is not ready (status: {share.get('status') or 'unknown'})",
            )

        # The share page auto-verifies on solve, consuming the token; workers
        # capture the resulting ticket in-page. Fall back to exchanging a
        # minted token ourselves when no ticket was captured.
        ticket = (getattr(session, "mocha_tickets", None) or {}).get(token)
        if not ticket:
            turnstile_token = (getattr(session, "turnstile_tokens", None) or {}).get(
                token
            )
            if not turnstile_token:
                return HostResult.failure(
                    "mocha_verification_required",
                    "Mocha requires browser verification (Turnstile) to download",
                )
            session.notify("Verifying Mocha download...")
            response = session.request(
                f"{MOCHA_API_BASE_URL}/api/turnstile/verify",
                method="POST",
                headers={"Accept": "application/json"},
                json={
                    "token": turnstile_token,
                    "shareToken": token,
                    "pageReferrer": None,
                },
            )
            if response is None:
                return HostResult.failure(
                    "mocha_network",
                    "Could not connect to Mocha; the request timed out",
                )
            try:
                verify_payload = response.json() or {}
            except ValueError:
                verify_payload = {}
            ticket = (
                verify_payload.get("ticket") if verify_payload.get("success") else None
            )
            if not ticket:
                return HostResult.failure(
                    "mocha_verification_failed",
                    "Mocha Turnstile verification was rejected",
                )

        session.notify("Requesting Mocha download link...")
        download_url = f"{api_url}/download?ticket={ticket}"
        response = session.request(
            download_url,
            method="GET",
            headers={"Accept": "application/json"},
            follow_redirects=False,
        )
        if response is None:
            return HostResult.failure(
                "mocha_network", "Could not connect to Mocha; the request timed out"
            )
        location = response.headers.get("location") if response.headers else None
        if response.status_code in (301, 302, 303, 307, 308) and location:
            from urllib.parse import urljoin

            return HostResult.success(urljoin(download_url, location))
        if response.status_code == 403:
            return HostResult.failure(
                "mocha_ticket_rejected",
                "Mocha download ticket was rejected (expired or already used)",
            )
        if 200 <= response.status_code < 300:
            try:
                payload = response.json() or {}
            except ValueError:
                payload = {}
            direct = (
                payload.get("downloadUrl")
                or payload.get("directUrl")
                or payload.get("url")
            )
            if isinstance(direct, str) and direct.startswith(("http://", "https://")):
                return HostResult.success(direct)
            final_url = str(getattr(response, "url", "") or "")
            if final_url and final_url != download_url:
                return HostResult.success(final_url)
        return HostResult.failure(
            "mocha_download_failed",
            f"Mocha download request returned HTTP {response.status_code}",
        )
