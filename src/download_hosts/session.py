"""Per-extraction HTTP and host-state session."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

CookiePair = tuple[str, str]


class DownloadSession:
    """Shares an HTTP requester and host cookies across worker threads."""

    def __init__(
        self,
        http,
        *,
        sleep: Callable[[float], None] | None = None,
        stop_event: threading.Event | None = None,
    ) -> None:
        self.http = http
        # Browser-minted Turnstile tokens / Mocha tickets keyed by share
        # token; populated by workers before HTTP resolution, never persisted.
        self.turnstile_tokens: dict[str, str] = {}
        self.mocha_tickets: dict[str, str] = {}
        self._sleep = sleep
        self._stop_event = stop_event
        self._lock = threading.Lock()
        self._dropdrive_lock = threading.Lock()
        self._dropdrive_cookies: list[CookiePair] = []
        self._status_local = threading.local()

    def request(self, url: str, **kwargs):
        return self.http.request(url, **kwargs)

    def resolve(self, url: str, *, on_status: Callable[[str], None] | None = None):
        """Resolve ``url`` with its registered host, or return an error result."""
        from .base import HostResult
        from .registry import host_for_url

        host = host_for_url(url)
        if host is None:
            return HostResult.failure(
                "unsupported_host", f"Unsupported download host: {url}"
            )
        previous = getattr(self._status_local, "callback", None)
        self._status_local.callback = on_status
        try:
            return host.resolve(url, self)
        finally:
            self._status_local.callback = previous

    def resolve_dropdrive(
        self,
        links: list[str],
        *,
        on_status: Callable[[str, str], None] | None = None,
        workers: int = 1,
    ):
        """Resolve independent DropDrive parts up to ``workers`` at a time."""
        from .dropdrive import resolve_dropdrive_links

        return resolve_dropdrive_links(
            links, self, on_status=on_status, workers=workers
        )

    def resolve_many(
        self,
        links: list[str],
        *,
        on_status: Callable[[str, str], None] | None = None,
        workers: int = 1,
    ) -> dict:
        """Resolve native-host links concurrently, keeping input order."""
        targets: list[str] = []
        seen: set[str] = set()
        for link in links:
            if link not in seen:
                seen.add(link)
                targets.append(link)
        if not targets:
            return {}

        def resolve_one(link: str):
            from .base import HostResult

            callback = None if on_status is None else lambda msg: on_status(link, msg)
            try:
                return self.resolve(link, on_status=callback)
            except Exception as exc:
                return HostResult.failure("host_error", str(exc))

        limit = max(1, int(workers))
        if limit == 1 or len(targets) == 1:
            return {link: resolve_one(link) for link in targets}

        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(
            max_workers=min(limit, len(targets)),
            thread_name_prefix="native-link",
        ) as executor:
            resolved = list(executor.map(resolve_one, targets))
        return dict(zip(targets, resolved))

    def notify(self, message: str) -> None:
        """Report progress for the link being resolved on this thread."""
        callback = getattr(self._status_local, "callback", None)
        if callback is not None:
            callback(message)

    def wait(self, seconds: float, *, status: str | None = None) -> bool:
        """Wait, returning False when interrupted by the stop event."""
        if status:
            self.notify(status)
        if self._sleep is not None:
            self._sleep(seconds)
            return True
        if self._stop_event is not None:
            return not self._stop_event.wait(seconds)
        time.sleep(seconds)
        return True

    @property
    def dropdrive_lock(self) -> threading.Lock:
        """Serializes DropDrive verification cookie acquisition."""
        return self._dropdrive_lock

    @property
    def dropdrive_cookies(self) -> list[CookiePair]:
        with self._lock:
            return list(self._dropdrive_cookies)

    @dropdrive_cookies.setter
    def dropdrive_cookies(self, value: list[CookiePair] | None) -> None:
        pairs: list[CookiePair] = []
        seen: set[CookiePair] = set()
        for name, cookie_value in value or ():
            pair = (str(name).strip(), str(cookie_value).strip())
            if pair[0] and pair[1] and pair not in seen:
                seen.add(pair)
                pairs.append(pair)
        with self._lock:
            self._dropdrive_cookies = pairs

    def add_dropdrive_cookies(self, value) -> None:
        """Append new cookie pairs without overwriting existing ones."""
        with self._lock:
            for name, cookie_value in value or ():
                pair = (str(name).strip(), str(cookie_value).strip())
                if pair[0] and pair[1] and pair not in self._dropdrive_cookies:
                    self._dropdrive_cookies.append(pair)

    def replace_dropdrive_cookies(self, old, new) -> None:
        """Replace one part's stale cookie pairs without touching other parts."""
        stale = {
            (str(name).strip(), str(value).strip()) for name, value in old or ()
        }
        with self._lock:
            self._dropdrive_cookies = [
                pair for pair in self._dropdrive_cookies if pair not in stale
            ]
            for name, cookie_value in new or ():
                pair = (str(name).strip(), str(cookie_value).strip())
                if pair[0] and pair[1] and pair not in self._dropdrive_cookies:
                    self._dropdrive_cookies.append(pair)

    @property
    def dropdrive_cookie(self) -> str | None:
        cookies = self.dropdrive_cookies
        for name, value in reversed(cookies):
            if name == "download_verification":
                return value
        return cookies[-1][1] if cookies else None

    @dropdrive_cookie.setter
    def dropdrive_cookie(self, value: str | None) -> None:
        self.dropdrive_cookies = (
            [] if value is None else [("download_verification", str(value))]
        )
