"""Background workers for link extraction."""

from __future__ import annotations

import asyncio
import queue
import threading

from PyQt6.QtCore import QThread, pyqtSignal

from ..constants import (
    RE_BZZHR_URL,
    RE_FILE_ID,
    STEAMRIP_REFERER,
)
from ..download_hosts import (
    DownloadSession,
    HostResult,
    host_for_url,
    is_magnet_link,
    label_fragment,
    magnet_base_link,
    with_label_fragment,
)
from ..browser.zendriver_client import mint_mocha_tickets_sync
from ..download_hosts.mocha import parse_mocha_token
from ..extraction.cloudflare import CloudflareBypass
from ..logger import logger
from ..services.bzzhr_service import resolve_bzzhr_link
from ..utils import (
    extract_filename,
    extract_part_num,
    remove_worker_profile_dir,
)


class CloudflareWorker(QThread):
    """Worker thread for V1 (Cloudflare) extraction.

    Spawns ``workers`` daemon threads that pull ``(index, link)`` tuples from
    one shared queue, so requests overlap instead of running one at a time.
    A single lock guards the completed-counter increment *and* the signal
    emission together; Qt delivers queued signal events FIFO to the receiver,
    so serialising the emit under that lock is what keeps the aggregate
    progress count monotonic across concurrent workers.

    Workers are numbered from 1. ``progress_update`` carries the aggregate
    number of finished links; ``worker_progress`` carries a single worker's
    own count, which has no fixed denominator because work is pulled
    dynamically rather than statically batched.
    """

    status_update = pyqtSignal(str)
    progress_update = pyqtSignal(int)
    worker_progress = pyqtSignal(int, int)
    link_found = pyqtSignal(str, str)
    link_failed = pyqtSignal(str, str)
    error_occurred = pyqtSignal(str)
    extraction_complete = pyqtSignal()

    def __init__(
        self,
        links: list[str],
        workers: int = 1,
        delay: int = 0,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.links = links
        self.total_links = len(links)
        self.workers = max(1, int(workers))
        self.delay = delay
        self.cf_bypass: CloudflareBypass | None = None
        self.download_session: DownloadSession | None = None
        self._shutdown_requested = False
        self._stop_event = threading.Event()
        self._progress_lock = threading.Lock()
        self._completed = 0
        self._worker_counts: dict[int, int] = {}
        self._work_queue: queue.Queue | None = None
        self._dropdrive_info: dict[str, tuple[int, str, str]] = {}
        self._dropdrive_results: dict[str, HostResult] = {}

    def _fmt(
        self, tag: str, filename: str, part_num: str, idx: int, msg: str = ""
    ) -> str:
        base = f"{tag}: {filename}"
        if msg:
            base += f" - {msg}"
        return f"{base} - (Part: {part_num}) - [{idx}/{self.total_links}]"

    def request_shutdown(self) -> None:
        """Ask the workers to stop and wake any that are parked.

        Safe to call from the GUI thread while :meth:`run` executes on the
        QThread: ``queue.Queue.put`` is thread-safe.
        """
        self._shutdown_requested = True
        self._stop_event.set()
        pending = self._work_queue
        if pending is not None:
            for _ in range(self.workers):
                pending.put(None)

    def run(self) -> None:
        try:
            self.status_update.emit("Initializing Cloudflare bypass...")
            self._stop_event.clear()
            self.cf_bypass = CloudflareBypass(threads=self.workers)
            self.download_session = DownloadSession(
                self.cf_bypass, stop_event=self._stop_event
            )
            mocha_links = [
                link
                for link in self.links
                if (host := host_for_url(link)) is not None and host.host_id == "mocha"
            ]
            if mocha_links and not self._shutdown_requested:
                self.status_update.emit("Solving Mocha verification in browser...")
                try:
                    tickets, tokens = mint_mocha_tickets_sync(
                        mocha_links, should_stop=lambda: self._shutdown_requested
                    )
                    self.download_session.mocha_tickets = tickets
                    self.download_session.turnstile_tokens = tokens
                except Exception:
                    logger.exception("Mocha token minting failed")
                    self.download_session.mocha_tickets = {}
                    self.download_session.turnstile_tokens = {}
            self.status_update.emit(
                f"Processing {self.total_links} links "
                f"across {self.workers} parallel worker(s)..."
            )

            dropdrive_info = {}
            for index, link in enumerate(self.links, 1):
                if link in dropdrive_info:
                    continue
                host = host_for_url(link)
                if host is None or host.host_id != "dropdrive":
                    continue
                filename = extract_filename(link)
                dropdrive_info[link] = (index, filename, extract_part_num(filename))
            self._dropdrive_info = dropdrive_info
            self._dropdrive_results = {}

            work: queue.Queue = queue.Queue()
            self._work_queue = work
            for index, link in enumerate(self.links, 1):
                if link in dropdrive_info:
                    if index != dropdrive_info[link][0]:
                        continue
                    work.put((index, link))
                    continue
                work.put((index, link))
            # One exit sentinel per worker, queued behind all real work so
            # every link is consumed before any worker stops.
            for _ in range(self.workers):
                work.put(None)

            self._worker_counts = {i: 0 for i in range(1, self.workers + 1)}
            if dropdrive_info and not self._shutdown_requested:
                self.status_update.emit(
                    f"Resolving {len(dropdrive_info)} DropDrive part(s) "
                    f"with up to {self.workers} worker(s)..."
                )
            threads = [
                threading.Thread(
                    target=self._worker_loop,
                    args=(wid, work),
                    name=f"cf-worker-{wid}",
                    daemon=True,
                )
                for wid in range(1, self.workers + 1)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

            if dropdrive_info and not self._shutdown_requested:
                for index, link in enumerate(self.links, 1):
                    if link not in dropdrive_info:
                        continue
                    filename = extract_filename(link)
                    part_num = extract_part_num(filename)
                    with self._progress_lock:
                        result = self._dropdrive_results.get(link)
                    if result is None:
                        self._fail_link(
                            link,
                            filename,
                            part_num,
                            index,
                            "DropDrive link was not resolved",
                        )
                    elif result.ok and result.direct_url:
                        label = label_fragment(link)
                        direct_url = (
                            with_label_fragment(result.direct_url, label)
                            if label
                            else result.direct_url
                        )
                        self.link_found.emit(link, direct_url)
                        self.status_update.emit(
                            self._fmt("Extracted", filename, part_num, index)
                        )
                    else:
                        message = (
                            result.error.message
                            if result.error
                            else "Unknown host error"
                        )
                        self._fail_link(link, filename, part_num, index, message)
                    self._record_sequential_completion()

            self.status_update.emit("Extraction complete (V1)")
            self.extraction_complete.emit()

        except Exception as exc:
            logger.exception("CloudflareWorker error")
            self.error_occurred.emit(f"Cloudflare error: {exc}")

    def _worker_loop(self, wid: int, work: queue.Queue) -> None:
        """Pull links until the queue drains or shutdown is requested."""
        while not self._shutdown_requested:
            try:
                item = work.get(timeout=0.25)
            except queue.Empty:
                # Timeout lets the loop re-check the shutdown flag rather
                # than blocking forever on an exhausted queue.
                continue
            if item is None:
                break

            index, link = item
            if self.delay:
                self.msleep(self.delay)
            filename, part_num = link, "0"
            is_dropdrive = link in self._dropdrive_info

            try:
                filename = extract_filename(link)
                part_num = extract_part_num(filename)
                if is_dropdrive:
                    self._process_dropdrive_link(link, index, filename, part_num)
                else:
                    self._process_link(link, index, filename, part_num)
            except Exception as exc:
                # One bad link must not abort the run: record it and carry on.
                logger.exception("V1 worker %s failed on %s", wid, filename)
                if is_dropdrive:
                    with self._progress_lock:
                        self._dropdrive_results[link] = HostResult.failure(
                            "dropdrive_error", f"DropDrive resolution failed: {exc}"
                        )
                else:
                    self.link_found.emit(
                        link, self._fmt("FAILED", filename, part_num, index, str(exc))
                    )
                    self.link_failed.emit(link, str(exc))
            finally:
                if not is_dropdrive:
                    self._record_completion(wid)

    def _process_dropdrive_link(
        self, link: str, index: int, filename: str, part_num: str
    ) -> None:
        """Resolve one DropDrive part on this worker thread (full workflow)."""
        result = self.download_session.resolve(
            link,
            on_status=lambda msg: self.status_update.emit(
                self._fmt("Status", filename, part_num, index, msg)
            ),
        )
        with self._progress_lock:
            self._dropdrive_results[link] = result

    def _record_completion(self, wid: int) -> None:
        """Advance the aggregate and per-worker counters under one lock.

        The emit must stay inside the ``with`` block. Qt posts queued signal
        events FIFO to the receiver's queue, so holding the mutex across the
        emit is what guarantees the bar never steps backwards.
        """
        with self._progress_lock:
            self._completed += 1
            self._worker_counts[wid] = self._worker_counts.get(wid, 0) + 1
            self.progress_update.emit(self._completed)
            self.worker_progress.emit(wid, self._worker_counts[wid])

    def _record_sequential_completion(self) -> None:
        """Advance aggregate progress for a sequentially handled DropDrive link."""
        with self._progress_lock:
            self._completed += 1
            self.progress_update.emit(self._completed)

    def _process_link(
        self, link: str, index: int, filename: str, part_num: str
    ) -> None:
        """Classify one link and emit the matching signals.

        *index* is the link's original position in the input list, so log
        lines stay stable no matter which worker handled it. The status
        classification below is unchanged from the former sequential loop.
        """
        if is_magnet_link(link):
            self.link_found.emit(link, magnet_base_link(link))
            self.status_update.emit(self._fmt("Extracted", filename, part_num, index))
            return

        if RE_BZZHR_URL.search(link):
            self._process_bzzhr_link(link, index, filename, part_num)
            return

        host = host_for_url(link)
        if host is not None:
            self._process_host_link(host, link, index, filename, part_num)
            return

        file_id_m = RE_FILE_ID.search(link)
        file_id = file_id_m.group(1) if file_id_m else None

        if not file_id:
            self.link_found.emit(
                link,
                self._fmt("FAILED", filename, part_num, index, "No file ID"),
            )
            self.link_failed.emit(link, "No file ID")
            return

        _, page_source, status_code, headers = self.cf_bypass.fetch(
            f"https://fuckingfast.co/f/{file_id}/go", method="POST"
        )
        self.status_update.emit(
            self._fmt("Processing", filename, part_num, index, f"Status: {status_code}")
        )

        if page_source and status_code == 429:
            retry_after = headers.get("Retry-After") if headers else None
            try:
                retry_seconds = int(retry_after) if retry_after else 60
            except ValueError, TypeError:
                retry_seconds = 60
            self.link_found.emit(
                link,
                f"RATE LIMITED: {filename} - Try again in {retry_seconds} seconds - (Part: {part_num}) - [{index}/{self.total_links}]",
            )
            self.link_failed.emit(
                link, f"Rate limited - retry in {retry_seconds} seconds"
            )
            self.status_update.emit(
                self._fmt("Rate Limited", filename, part_num, index)
            )

        elif page_source and status_code == 403:
            lower_src = page_source.lower()
            if (
                "cf-challenge" in lower_src
                or "cloudflare" in lower_src
                or "just a moment" in lower_src
            ):
                self.link_found.emit(
                    link,
                    self._fmt(
                        "CLOUDFLARE", filename, part_num, index, "Protected, use V2"
                    ),
                )
                self.link_failed.emit(link, "Cloudflare protected - use V2")
                self.status_update.emit(
                    self._fmt("Cloudflare detected", filename, part_num, index)
                )

        elif page_source and status_code == 200:
            extracted_url = headers.get("Hx-Redirect") if headers else None
            if extracted_url:
                self.link_found.emit(link, extracted_url + f"#{filename}")
                self.status_update.emit(
                    self._fmt("Extracted", filename, part_num, index)
                )
            else:
                self.link_found.emit(
                    link,
                    self._fmt(
                        "FAILED", filename, part_num, index, "No direct link found"
                    ),
                )
                self.link_failed.emit(link, "No direct link found")
                self.status_update.emit(self._fmt("Failed", filename, part_num, index))
        else:
            self.link_found.emit(
                link,
                self._fmt("FAILED", filename, part_num, index, f"Status {status_code}"),
            )
            self.link_failed.emit(link, f"Status {status_code}")
            self.status_update.emit(self._fmt("Failed", filename, part_num, index))

    def _fail_link(
        self,
        link: str,
        filename: str,
        part_num: str,
        index: int,
        message: str,
    ) -> None:
        self.link_found.emit(
            link, self._fmt("FAILED", filename, part_num, index, message)
        )
        self.link_failed.emit(link, message)
        self.status_update.emit(self._fmt("Failed", filename, part_num, index))

    def _process_host_link(
        self, host, link: str, index: int, filename: str, part_num: str
    ) -> None:
        """Resolve a DropDrive/FilesYard/Pixeldrain link over HTTP."""
        self.status_update.emit(
            self._fmt("Processing", filename, part_num, index, host.name)
        )
        result = self.download_session.resolve(
            link,
            on_status=lambda msg: self.status_update.emit(
                self._fmt("Status", filename, part_num, index, msg)
            ),
        )
        if result.ok and result.direct_url:
            label = label_fragment(link)
            direct_url = (
                with_label_fragment(result.direct_url, label)
                if label
                else result.direct_url
            )
            self.link_found.emit(link, direct_url)
            self.status_update.emit(self._fmt("Extracted", filename, part_num, index))
            return
        message = result.error.message if result.error else "Unknown host error"
        self._fail_link(link, filename, part_num, index, message)

    def _log_bzzhr(self, link: str, message: str) -> None:
        """Write a BZZHR log line to the Links output and status bar."""
        self.link_found.emit(link, message)
        self.status_update.emit(message)

    def _process_bzzhr_link(
        self, link: str, index: int, filename: str, part_num: str
    ) -> None:
        """Resolve a BZZHR landing page to its direct download link."""

        def on_status(kind: str, status_code: int | None = None) -> None:
            if kind == "fetching":
                self.status_update.emit("[INFO] Fetching BZZHR link...")
            else:
                self.status_update.emit(
                    self._fmt(
                        "Processing",
                        filename,
                        part_num,
                        index,
                        f"Status: {status_code}",
                    )
                )

        result = resolve_bzzhr_link(
            self.cf_bypass,
            link,
            log=lambda message: self._log_bzzhr(link, message),
            on_status=on_status,
        )

        if result.kind == "success" and result.direct_url:
            self.link_found.emit(link, result.direct_url)
            self.status_update.emit(self._fmt("Extracted", filename, part_num, index))
        elif result.kind == "rate_limited":
            retry_seconds = result.retry_after or 60
            self.link_found.emit(
                link,
                f"RATE LIMITED: {filename} - Try again in {retry_seconds} seconds - (Part: {part_num}) - [{index}/{self.total_links}]",
            )
            self.link_failed.emit(
                link, f"Rate limited - retry in {retry_seconds} seconds"
            )
            self.status_update.emit(
                self._fmt("Rate Limited", filename, part_num, index)
            )
        elif result.kind == "cloudflare":
            self.link_found.emit(
                link,
                self._fmt(
                    "CLOUDFLARE", filename, part_num, index, "Protected, use V2"
                ),
            )
            self.link_failed.emit(link, "Cloudflare protected - use V2")
            self.status_update.emit(
                self._fmt("Cloudflare detected", filename, part_num, index)
            )
        else:
            self._fail_link(
                link,
                filename,
                part_num,
                index,
                result.error or f"Status {result.status_code}",
            )


class ZendriverWorker(QThread):
    """Worker thread for V2 (Browser) extraction."""

    status_update = pyqtSignal(str)
    progress_update = pyqtSignal(int)
    link_found = pyqtSignal(str, str)
    link_failed = pyqtSignal(str, str)
    error_occurred = pyqtSignal(str)
    extraction_complete = pyqtSignal()

    def __init__(
        self,
        links: list[str],
        delay: int = 3000,
        browser_executable_path: str | None = None,
        window_position: tuple[int, int] | None = None,
        profile_index: int = 1,
        workers: int = 1,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.links = links
        self.total_links = len(links)
        self.delay = delay
        self.workers = max(1, int(workers))
        self.browser_executable_path = browser_executable_path
        self.window_position = window_position
        self.profile_index = profile_index
        self._profile_dir = None
        self._shutdown_requested = False
        self._client = None

    def run(self) -> None:
        try:
            asyncio.run(self._async_run())
        except Exception as exc:
            if not self._shutdown_requested:
                logger.exception("ZendriverWorker error")
                self.error_occurred.emit(f"Zendriver error: {exc}")

    async def _async_run(self) -> None:
        from ..utils import get_worker_profile_dir

        native_session = DownloadSession(CloudflareBypass(threads=1))
        legacy_links = [
            link
            for link in self.links
            if host_for_url(link) is None and not is_magnet_link(link)
        ]
        client = None
        tab = None

        try:
            from ..browser.zendriver_client import (
                ZendriverClient,
                mint_mocha_ticket,
                resolve_direct_url,
            )

            self._profile_dir = str(get_worker_profile_dir(self.profile_index))
            client = ZendriverClient(
                window_position=self.window_position,
                user_data_dir=self._profile_dir,
            )
            self._client = client

            self.status_update.emit("Initializing browser (V2)...")
            await client.start(browser_executable_path=self.browser_executable_path)

            self.status_update.emit(f"Processing {self.total_links} links...")
            if legacy_links:
                all_bzzhr = all(RE_BZZHR_URL.search(link) for link in legacy_links)
                if all_bzzhr:
                    tab = await client.navigate(
                        legacy_links[0], referrer=STEAMRIP_REFERER
                    )
                else:
                    tab = await client.navigate("https://fuckingfast.co")

                if not await client.handle_cloudflare(tab):
                    if self._shutdown_requested:
                        return
                    self.error_occurred.emit(
                        "Cloudflare verification failed.\n"
                        "Please try again or use a different browser."
                    )
                    return

                self.status_update.emit("Cloudflare cleared. Starting extraction...")

            dropdrive_info = {}
            native_info = {}
            for pos, link in enumerate(self.links, 1):
                if link in dropdrive_info or link in native_info:
                    continue
                host = host_for_url(link)
                if host is None:
                    continue
                name = extract_filename(link)
                entry = (pos, name, extract_part_num(name))
                if host.host_id == "dropdrive":
                    dropdrive_info[link] = entry
                else:
                    native_info[link] = entry
            dropdrive_results = {}
            if dropdrive_info and not self._shutdown_requested:
                self.status_update.emit(
                    f"Resolving {len(dropdrive_info)} DropDrive part(s) "
                    f"with up to {self.workers} worker(s)..."
                )

                def prep_status(link: str, message: str) -> None:
                    pos, name, part = dropdrive_info[link]
                    self.status_update.emit(
                        f"Status: {name} - {message} - (Part: {part}) - [{pos}/{self.total_links}]"
                    )

                dropdrive_results = await asyncio.to_thread(
                    native_session.resolve_dropdrive,
                    list(dropdrive_info),
                    on_status=prep_status,
                    workers=self.workers,
                )
            mocha_links = [
                link
                for link in native_info
                if (host := host_for_url(link)) is not None and host.host_id == "mocha"
            ]
            if mocha_links and tab is None and not self._shutdown_requested:
                tab = await client.navigate(mocha_links[0].split("#", 1)[0])
            if mocha_links and tab is not None and not self._shutdown_requested:
                tickets: dict[str, str] = {}
                tokens: dict[str, str] = {}
                for link in mocha_links:
                    if self._shutdown_requested:
                        break
                    share = parse_mocha_token(link)
                    ticket, token = await mint_mocha_ticket(tab, link)
                    if share and ticket:
                        tickets[share] = ticket
                    elif share and token:
                        tokens[share] = token
                native_session.mocha_tickets = tickets
                native_session.turnstile_tokens = tokens

            native_results = {}
            if native_info and not self._shutdown_requested:
                self.status_update.emit(
                    f"Resolving {len(native_info)} native link(s) "
                    f"with up to {self.workers} worker(s)..."
                )

                def native_status(link: str, message: str) -> None:
                    pos, name, part = native_info[link]
                    self.status_update.emit(
                        f"Status: {name} - {message} - (Part: {part}) - [{pos}/{self.total_links}]"
                    )

                native_results = await asyncio.to_thread(
                    native_session.resolve_many,
                    list(native_info),
                    on_status=native_status,
                    workers=self.workers,
                )

            for i, link in enumerate(self.links, 1):
                if self._shutdown_requested:
                    break

                filename = extract_filename(link)
                part_num = extract_part_num(filename)
                self.status_update.emit(
                    f"[{i}/{self.total_links}] Processing {filename} - (Part: {part_num})"
                )

                try:
                    self.status_update.emit(
                        f"Extracting from {filename}... - (Part: {part_num}) - [{i}/{self.total_links}]"
                    )
                    if link in dropdrive_results:
                        result = dropdrive_results[link]
                        if result.ok and result.direct_url:
                            label = label_fragment(link)
                            result_url = (
                                with_label_fragment(result.direct_url, label)
                                if label
                                else result.direct_url
                            )
                            self.link_found.emit(link, result_url)
                            self.status_update.emit(
                                f"Extracted: {filename} - (Part: {part_num}) - [{i}/{self.total_links}]"
                            )
                        else:
                            error_msg = (
                                result.error.message
                                if result.error
                                else "Unknown host error"
                            )
                            self.link_failed.emit(link, error_msg)
                            self.status_update.emit(
                                f"Failed: {filename} - (Part: {part_num}) - [{i}/{self.total_links}]"
                            )
                    elif link in native_results:
                        result = native_results[link]
                        if not result.ok or not result.direct_url:
                            error_msg = (
                                result.error.message
                                if result.error
                                else "Unknown host error"
                            )
                            self.link_failed.emit(link, error_msg)
                        else:
                            label = label_fragment(link)
                            result_url = (
                                with_label_fragment(result.direct_url, label)
                                if label
                                else result.direct_url
                            )
                            self.link_found.emit(link, result_url)
                            self.status_update.emit(
                                f"Extracted: {filename} - (Part: {part_num}) - [{i}/{self.total_links}]"
                            )
                    elif is_magnet_link(link):
                        self.link_found.emit(link, magnet_base_link(link))
                        self.status_update.emit(
                            f"Extracted: {filename} - (Part: {part_num}) - [{i}/{self.total_links}]"
                        )
                    else:
                        download_url, err = await resolve_direct_url(tab, link)
                        if not download_url:
                            error_msg = err or "No HX-Redirect received"
                            self.link_failed.emit(link, error_msg)
                        else:
                            result_url = (
                                download_url
                                if RE_BZZHR_URL.search(link)
                                else download_url + f"#{filename}"
                            )
                            self.link_found.emit(link, result_url)
                            self.status_update.emit(
                                f"Extracted: {filename} - (Part: {part_num}) - [{i}/{self.total_links}]"
                            )
                except Exception as exc:
                    logger.debug(
                        "Zendriver extraction failed for %s: %s", filename, exc
                    )
                    self.link_failed.emit(link, str(exc))

                self.progress_update.emit(i)

                if (
                    legacy_links
                    and not self._shutdown_requested
                    and i < self.total_links
                ):
                    await asyncio.sleep(self.delay / 1000)

            self.status_update.emit("Extraction complete (V2)")
            self.extraction_complete.emit()

        except Exception as exc:
            if not self._shutdown_requested:
                logger.exception("ZendriverWorker async error")
                self.error_occurred.emit(f"Zendriver error: {exc}")
        finally:
            if client is not None:
                await client.stop()
            if self._profile_dir:
                remove_worker_profile_dir(self.profile_index)
