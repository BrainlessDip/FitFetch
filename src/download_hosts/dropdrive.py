"""DropDrive resolver, including download verification proof of work."""

from __future__ import annotations

import hashlib
import re
from urllib.parse import urljoin, urlsplit

from ..constants import (
    DROPDRIVE_BASE_URL,
    DROPDRIVE_CHALLENGE_URL,
    DROPDRIVE_REFERER,
    DROPDRIVE_VERIFY_URL,
)
from ..logger import logger
from .base import DownloadHost, HostResult, host_matches, is_cloudflare_challenge

_HOSTS = {"dropdrive.rip", "www.dropdrive.rip"}
_PATH_RE = re.compile(r"^/[df]/([A-Za-z0-9_-]+)/?$")

_BASE_HEADERS = {
    "Referer": DROPDRIVE_REFERER,
    "Origin": "https://dropdrive.rip",
    "Accept": "application/json",
}


def extract_dropdrive_code(url: str) -> str | None:
    if not host_matches(url, _HOSTS):
        return None
    try:
        path = urlsplit(url.strip()).path
    except ValueError:
        return None
    match = _PATH_RE.match(path)
    return match.group(1) if match else None


def _json_object(response) -> dict | None:
    try:
        data = response.json()
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _resolve_download_url(value) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value:
        return None
    resolved = urljoin(f"{DROPDRIVE_BASE_URL}/", value)
    try:
        parts = urlsplit(resolved)
    except ValueError:
        return None
    if parts.scheme in ("http", "https") and parts.netloc:
        return resolved
    return None


def _detail(data: dict | None) -> str:
    if not data:
        return ""
    return str(
        data.get("error") or data.get("message") or data.get("code") or ""
    ).strip()


def _cf_failure() -> HostResult:
    return HostResult.failure(
        "dropdrive_cloudflare",
        "Cloudflare challenge blocked DropDrive; browser verification is not supported for this host",
    )


def _pow_satisfies(digest: bytes, difficulty: int) -> bool:
    full_bytes, extra_bits = divmod(difficulty, 8)
    if any(digest[:full_bytes]):
        return False
    if extra_bits and digest[full_bytes] >> (8 - extra_bits):
        return False
    return True


def solve_pow(seed: str, count: int, difficulty: int) -> list[int]:
    """Solve DropDrive's PoW using all ``difficulty`` leading zero bits."""
    nonces: list[int] = []
    for index in range(count):
        nonce = 0
        while True:
            digest = hashlib.sha256(f"{seed}:{index}:{nonce}".encode()).digest()
            if _pow_satisfies(digest, difficulty):
                nonces.append(nonce)
                break
            nonce += 1
    return nonces


def _verification_required(response, data: dict | None) -> bool:
    if response.status_code in (401, 403):
        return True
    if not data:
        return False
    code = str(data.get("code") or "").upper()
    error = str(data.get("error") or data.get("message") or "").lower()
    return code == "DOWNLOAD_VERIFICATION_REQUIRED" or "verification" in error


def _cookie_pairs_from_response(response) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(name, value) -> None:
        if not isinstance(name, str) or not isinstance(value, str):
            return
        pair = (name.strip(), value.strip())
        if pair[0] and pair[1] and pair not in seen:
            seen.add(pair)
            pairs.append(pair)

    cookies = getattr(response, "cookies", None)
    if cookies is not None:
        try:
            items = list(cookies.items())
        except Exception:
            items = []
        for name, value in items:
            add(name, value)

    headers = getattr(response, "headers", None) or {}
    values: list[str] = []
    if hasattr(headers, "get_list"):
        try:
            values = list(headers.get_list("set-cookie"))
        except Exception:
            values = []
    else:
        raw = headers.get("set-cookie") or headers.get("Set-Cookie")
        if isinstance(raw, str):
            values = [raw]
        elif raw:
            values = list(raw)
    for raw in values:
        if not isinstance(raw, str):
            continue
        first = raw.split(";", 1)[0].strip()
        if "=" not in first:
            continue
        name, value = first.split("=", 1)
        add(name, value)
    return pairs


def _cookie_from_response(response) -> str | None:
    pairs = _cookie_pairs_from_response(response)
    for name, value in pairs:
        if name == "download_verification":
            return value
    return pairs[0][1] if pairs else None


def _post_json(session, url: str, payload: dict, headers: dict[str, str]):
    return session.request(
        url,
        method="POST",
        headers=headers,
        json=payload,
        follow_redirects=False,
    )


def _obtain_verification_cookies(
    session,
) -> tuple[list[tuple[str, str]] | None, HostResult | None]:
    headers = {**_BASE_HEADERS, "Content-Type": "application/json"}
    session.notify("Requesting DropDrive verification challenge...")
    response = _post_json(
        session, DROPDRIVE_CHALLENGE_URL, {"scope": "download"}, headers
    )
    if response is None:
        return None, HostResult.failure(
            "dropdrive_network",
            "Could not connect to DropDrive while requesting a verification challenge",
        )
    if is_cloudflare_challenge(response):
        return None, _cf_failure()
    if not 200 <= response.status_code < 300:
        return None, HostResult.failure(
            "dropdrive_challenge_status",
            f"DropDrive returned HTTP {response.status_code} for the verification challenge",
        )
    data = _json_object(response)
    if data is None:
        return None, HostResult.failure(
            "dropdrive_challenge_invalid_json",
            "DropDrive returned invalid JSON for the verification challenge",
        )
    challenge = data.get("challenge")
    if not isinstance(challenge, dict):
        return None, HostResult.failure(
            "dropdrive_challenge_missing",
            "DropDrive verification challenge is missing",
        )
    token = challenge.get("token")
    seed = challenge.get("seed")
    count = challenge.get("count")
    difficulty = challenge.get("difficulty")
    valid = (
        isinstance(token, str)
        and bool(token)
        and isinstance(seed, str)
        and bool(seed)
        and isinstance(count, int)
        and not isinstance(count, bool)
        and 0 < count <= 10000
        and isinstance(difficulty, int)
        and not isinstance(difficulty, bool)
        and 0 <= difficulty <= 256
    )
    if not valid:
        return None, HostResult.failure(
            "dropdrive_challenge_invalid",
            "DropDrive returned an invalid verification challenge",
        )

    session.notify(
        f"Solving DropDrive PoW ({count} challenges, difficulty {difficulty})..."
    )
    nonces = solve_pow(seed, count, difficulty)
    session.notify("DropDrive PoW solved; submitting verification...")
    verify_payload = {"pow_solution": {"token": token, "nonces": nonces}}
    response = _post_json(session, DROPDRIVE_VERIFY_URL, verify_payload, headers)
    if response is None:
        return None, HostResult.failure(
            "dropdrive_network",
            "Could not connect to DropDrive while submitting verification",
        )
    if is_cloudflare_challenge(response):
        return None, _cf_failure()
    if not 200 <= response.status_code < 300:
        return None, HostResult.failure(
            "dropdrive_verification_rejected",
            f"DropDrive rejected the verification solution (HTTP {response.status_code})",
        )
    cookies = _cookie_pairs_from_response(response)
    if not cookies:
        return None, HostResult.failure(
            "dropdrive_verification_cookie_missing",
            "DropDrive did not issue a download verification cookie",
        )
    return cookies, None


class _StatusSession:
    """Routes status notifications for one DropDrive part to ``on_status``."""

    def __init__(self, session, link: str, on_status) -> None:
        self._session = session
        self._link = link
        self._on_status = on_status

    def request(self, url: str, **kwargs):
        return self._session.request(url, **kwargs)

    def notify(self, message: str) -> None:
        if self._on_status is not None:
            self._on_status(self._link, message)
        else:
            self._session.notify(message)


def resolve_dropdrive_links(
    links: list[str],
    session,
    *,
    on_status=None,
    workers: int = 1,
) -> dict[str, HostResult]:
    """Resolve DropDrive parts independently, up to ``workers`` at a time.

    Each part runs the complete metadata -> PoW -> verification cookie ->
    token flow on its own and uses only its own fresh cookies for the token
    request, so parts can safely overlap. Results are returned in the original
    link order; a failed part never stops or corrupts the other parts.
    """
    targets: list[str] = []
    seen: set[str] = set()
    for link in links:
        if link in seen or extract_dropdrive_code(link) is None:
            continue
        seen.add(link)
        targets.append(link)
    results: dict[str, HostResult] = {}
    if not targets:
        return results

    def notify(link: str, message: str) -> None:
        if on_status is not None:
            on_status(link, message)
        else:
            session.notify(message)

    def resolve_one(link: str) -> HostResult:
        code = extract_dropdrive_code(link)
        try:
            target, error = _resolve_part_metadata(
                session, code, lambda message, current=link: notify(current, message)
            )
            if error is None:
                status_session = _StatusSession(session, link, on_status)
                cookies, error = _obtain_verification_cookies(status_session)
            if error is not None or target is None or not cookies:
                return error or HostResult.failure(
                    "dropdrive_verification_cookie_missing",
                    "DropDrive did not issue a download verification cookie",
                )
            session.add_dropdrive_cookies(cookies)
            notify(link, "DropDrive verification complete; cookie saved")
            notify(link, "Requesting DropDrive download token...")
            result = _request_token(session, target[0], target[1], cookies)
            if (
                result.error is not None
                and result.error.code == "dropdrive_verification_required"
            ):
                result = _retry_after_verification(
                    session,
                    link,
                    code,
                    on_status,
                    notify,
                    replace_cookies=cookies,
                )
            return result
        except Exception as exc:
            logger.exception("DropDrive part resolution failed for %s", link)
            return HostResult.failure(
                "dropdrive_error", f"DropDrive resolution failed: {exc}"
            )

    limit = max(1, int(workers))
    if limit == 1 or len(targets) == 1:
        for link in targets:
            results[link] = resolve_one(link)
        return results

    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(
        max_workers=min(limit, len(targets)),
        thread_name_prefix="dropdrive-part",
    ) as executor:
        resolved = list(executor.map(resolve_one, targets))
    for link, result in zip(targets, resolved):
        results[link] = result
    return results


def _request_token(
    session, file_id: str, storage_server_id, cookies=None
) -> HostResult:
    headers = {**_BASE_HEADERS, "Content-Type": "application/json"}
    pairs = session.dropdrive_cookies if cookies is None else cookies
    if pairs:
        headers["Cookie"] = "; ".join(f"{name}={value}" for name, value in pairs)
    url = f"{DROPDRIVE_BASE_URL}/api/files/{file_id}/token"
    payload = {
        "pwd": "",
        "storageServerId": storage_server_id,
        "purpose": "download",
    }
    response = _post_json(session, url, payload, headers)
    if response is None:
        return HostResult.failure(
            "dropdrive_network",
            "Could not connect to DropDrive while requesting a download token",
        )
    if is_cloudflare_challenge(response):
        return _cf_failure()
    data = _json_object(response)
    if _verification_required(response, data):
        return HostResult.failure(
            "dropdrive_verification_required",
            "DropDrive requires download verification",
        )
    if not 200 <= response.status_code < 300:
        detail = _detail(data)
        suffix = f": {detail}" if detail else ""
        return HostResult.failure(
            "dropdrive_token_status",
            f"DropDrive returned HTTP {response.status_code} for the download token{suffix}",
        )
    if data is None:
        return HostResult.failure(
            "dropdrive_token_invalid_json",
            "DropDrive returned invalid JSON for the download token",
        )
    direct_url = _resolve_download_url(data.get("downloadUrl"))
    if data.get("success") and direct_url:
        return HostResult.success(direct_url)
    detail = _detail(data) or "no download URL returned"
    return HostResult.failure(
        "dropdrive_token_rejected",
        f"DropDrive rejected the download token request: {detail}",
    )


def _resolve_part_metadata(
    session, code: str, notify
) -> tuple[tuple[str, object] | None, HostResult | None]:
    """Fetch file metadata and resolve its storage server."""
    notify("Fetching DropDrive file metadata...")
    response = session.request(
        f"{DROPDRIVE_BASE_URL}/api/files/{code}",
        method="GET",
        headers={"Referer": DROPDRIVE_REFERER, "Accept": "application/json"},
    )
    if response is None:
        return None, HostResult.failure(
            "dropdrive_network",
            "Could not connect to DropDrive while reading file metadata",
        )
    if is_cloudflare_challenge(response):
        return None, _cf_failure()
    if not 200 <= response.status_code < 300:
        return None, HostResult.failure(
            "dropdrive_metadata_status",
            f"DropDrive returned HTTP {response.status_code} for the file metadata",
        )
    meta = _json_object(response)
    if meta is None:
        return None, HostResult.failure(
            "dropdrive_metadata_invalid_json",
            "DropDrive returned invalid JSON for the file metadata",
        )
    file_id = meta.get("id")
    server_name = meta.get("serverName")
    if not file_id or not isinstance(server_name, str) or not server_name:
        return None, HostResult.failure(
            "dropdrive_metadata_incomplete",
            "DropDrive file metadata is missing the file ID or server name",
        )
    file_id = str(file_id)

    storage_server_id = meta.get("storageServerId")
    if storage_server_id in (None, ""):
        notify(f"Resolving DropDrive storage server '{server_name}'...")
        servers_url = f"{DROPDRIVE_BASE_URL}/api/files/{file_id}/download-servers"
        response = session.request(
            servers_url,
            method="GET",
            headers={"Referer": DROPDRIVE_REFERER, "Accept": "application/json"},
        )
        if response is None:
            return None, HostResult.failure(
                "dropdrive_network",
                "Could not connect to DropDrive while reading download servers",
            )
        if is_cloudflare_challenge(response):
            return None, _cf_failure()
        if not 200 <= response.status_code < 300:
            return None, HostResult.failure(
                "dropdrive_servers_status",
                f"DropDrive returned HTTP {response.status_code} for the download servers",
            )
        servers_data = _json_object(response)
        if servers_data is None or not isinstance(servers_data.get("servers"), list):
            return None, HostResult.failure(
                "dropdrive_servers_invalid",
                "DropDrive returned invalid download server metadata",
            )
        for server in servers_data["servers"]:
            if isinstance(server, dict) and server.get("name") == server_name:
                storage_server_id = server.get("id")
                break
        if storage_server_id in (None, ""):
            return None, HostResult.failure(
                "dropdrive_server_not_found",
                f"DropDrive has no matching storage server for {server_name}",
            )
    return (file_id, storage_server_id), None


def _retry_after_verification(
    session,
    link: str,
    code: str,
    on_status,
    notify,
    *,
    replace_cookies=(),
) -> HostResult:
    """Solve a fresh challenge and repeat the full flow after token rejection."""
    notify(link, "DropDrive verification rejected; solving a new PoW challenge...")
    status_session = _StatusSession(session, link, on_status)
    cookies, error = _obtain_verification_cookies(status_session)
    if error is not None:
        return error
    session.replace_dropdrive_cookies(replace_cookies, cookies)
    notify(link, "Restarting DropDrive flow with the new verification cookie...")
    target, error = _resolve_part_metadata(
        session, code, lambda message, current=link: notify(current, message)
    )
    if error is not None or target is None:
        return error or HostResult.failure(
            "dropdrive_metadata_incomplete",
            "DropDrive file metadata is missing the file ID or server name",
        )
    notify(link, "Requesting DropDrive download token...")
    result = _request_token(session, target[0], target[1], cookies)
    if (
        result.error is not None
        and result.error.code == "dropdrive_verification_required"
    ):
        return HostResult.failure(
            "dropdrive_verification_rejected",
            "DropDrive still requires verification after solving the challenge",
        )
    return result


class DropDriveHost(DownloadHost):
    host_id = "dropdrive"
    name = "DropDrive"
    link_providers = ("DropDrive",)

    def matches(self, url: str) -> bool:
        return extract_dropdrive_code(url) is not None

    def resolve(self, url: str, session) -> HostResult:
        code = extract_dropdrive_code(url)
        if not code:
            return HostResult.failure(
                "dropdrive_invalid_url",
                f"Not a supported DropDrive link: {url}",
            )
        results = resolve_dropdrive_links([url], session)
        return results.get(url) or HostResult.failure(
            "dropdrive_invalid_url",
            f"Not a supported DropDrive link: {url}",
        )
