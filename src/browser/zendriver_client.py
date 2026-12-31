"""Zendriver wrapper — isolates all zendriver-specific code."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable

from ..constants import (
    BZZHR_REFERER,
    RE_BZZHR_URL,
    RE_FILE_ID,
    STEAMRIP_REFERER,
    ZENDRIVER_BROWSER_ARGS,
    ZENDRIVER_CF_VERIFY_CLICK_DELAY,
    ZENDRIVER_CF_VERIFY_TIMEOUT,
    ZENDRIVER_TURNSTILE_TOKEN_POLL_MS,
    ZENDRIVER_TURNSTILE_TOKEN_TIMEOUT_MS,
    ZENDRIVER_TURNSTILE_WINDOW_HEIGHT,
)
from ..logger import logger
from ..utils import (
    extract_bzzhr_download_link,
    get_worker_profile_dir,
    remove_worker_profile_dir,
)


class ZendriverClient:
    """High-level wrapper around the *zendriver* library."""

    def __init__(
        self,
        window_position: tuple[int, int] | None = None,
        user_data_dir: str | None = None,
    ) -> None:
        self._browser = None
        self._window_position = window_position
        self._user_data_dir = user_data_dir

    # -- lifecycle -----------------------------------------------------------

    async def start(self, browser_executable_path: str | None = None) -> None:
        """Launch a new browser instance."""
        import zendriver as zd

        kwargs: dict = {
            # V2 always runs a visible browser, for every source.
            "headless": False,
            "browser_args": list(ZENDRIVER_BROWSER_ARGS),
        }
        if self._user_data_dir:
            kwargs["browser_args"].append(f"--user-data-dir={self._user_data_dir}")
        if self._window_position is not None:
            kwargs["browser_args"].append(
                f"--window-position="
                f"{self._window_position[0]},{self._window_position[1]}"
            )
        if browser_executable_path:
            kwargs["browser_executable_path"] = browser_executable_path
        self._browser = await zd.start(**kwargs)

    async def stop(self) -> None:
        """Stop the browser, ignoring errors."""
        if self._browser is None:
            return
        try:
            await self._browser.stop()
        except Exception:
            logger.debug("Error stopping browser", exc_info=True)
            try:
                await self._browser.stop()
            except Exception:
                pass

    # -- navigation ----------------------------------------------------------

    async def navigate(
        self, url: str, referrer: str | None = None, wait_until: str = "complete"
    ):
        """Navigate to *url* and return the tab object."""
        if referrer is None:
            tab = await self._browser.get(url)
        else:
            from zendriver.cdp import page as cdp_page

            tab = await self._browser.get("about:blank")
            await tab.send(cdp_page.navigate(url=url, referrer=referrer))
        try:
            await tab.wait_for_ready_state(wait_until)
        except Exception:
            if wait_until == "complete":
                raise
            # Partial waits (e.g. "interactive" on ad-heavy pages) may time
            # out; callers proceed and retry interactions in their loops.
            logger.debug("navigate wait_until=%s timed out; continuing", wait_until)
        return tab

    # -- Cloudflare ----------------------------------------------------------

    async def handle_cloudflare(self, tab) -> bool:
        """Detect and solve a Cloudflare interactive challenge.

        Returns ``True`` if the challenge was absent or solved successfully.
        """
        return await _solve_cloudflare(tab)


async def _solve_cloudflare(tab, present_timeout: int | None = None) -> bool:
    """Wait for and solve a Cloudflare/Turnstile challenge, if present.

    *present_timeout* overrides how long to wait for challenge elements to
    appear (the Mocha mint flow passes 2s — embedded Turnstile widgets are
    handled separately, so the default 10s wait just burns time there).
    """
    from zendriver.core.cloudflare import (
        cf_is_interactive_challenge_present,
        verify_cf,
    )

    tab_url = getattr(tab, "url", "") or ""
    timeout = present_timeout or (
        2 if tab_url == "https://fuckingfast.co/" or "bzzhr.to" in tab_url else 10
    )
    try:
        is_present = await cf_is_interactive_challenge_present(tab, timeout=timeout)
        if not is_present:
            return True
        await verify_cf(
            tab,
            click_delay=ZENDRIVER_CF_VERIFY_CLICK_DELAY,
            timeout=ZENDRIVER_CF_VERIFY_TIMEOUT,
        )
        return True
    except TimeoutError:
        return False
    except Exception as exc:
        logger.debug("Cloudflare handling error: %s", exc)
        return False


async def get_cf_clearance(tab, retries: int = 10, delay: float = 0.5) -> str | None:
    """Read the ``cf_clearance`` cookie via CDP.

    The cookie is HttpOnly, so it is not exposed through
    ``document.cookie``; it must be read from the browser directly.

    Polls for a short while because the cookie is set by Cloudflare
    right as the challenge is solved, so it may not exist instantly.
    """
    from zendriver.cdp import network as cdp_network

    import asyncio

    for attempt in range(retries):
        try:
            cookies = await tab.send(cdp_network.get_all_cookies())
        except Exception as exc:
            logger.debug("Failed to read cf_clearance cookie: %s", exc)
            return None
        for cookie in cookies:
            if cookie.name == "cf_clearance":
                return cookie.value
        if attempt < retries - 1:
            await asyncio.sleep(delay)
    return None


async def clear_host_data(tab, url: str) -> None:
    """Clear cookies and storage for *url*'s host via CDP.

    Ensures each request starts with a fresh cookie jar so a new
    ``cf_clearance`` is issued by Cloudflare on the next solve.
    """
    from urllib.parse import urlsplit

    from zendriver.cdp import network as cdp_network
    from zendriver.cdp import storage as cdp_storage

    origin = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
    try:
        await tab.send(cdp_network.clear_browser_cookies())
    except Exception as exc:
        logger.debug("Failed to clear browser cookies: %s", exc)
    try:
        await tab.send(cdp_network.clear_browser_cache())
    except Exception as exc:
        logger.debug("Failed to clear browser cache: %s", exc)
    try:
        storage_types = ",".join(
            [
                "cookies",
                "local_storage",
                "session_storage",
                "indexeddb",
                "cache_storage",
            ]
        )
        await tab.send(cdp_storage.clear_data_for_origin(origin, storage_types))
    except Exception as exc:
        logger.debug("Failed to clear host data for %s: %s", origin, exc)
    logger.info("[CLEAR] host data cleared for %s", origin)


async def resolve_bzzhr_url(
    tab, link: str
) -> tuple[str | None, str | None]:
    """Resolve a BZZHR landing page to its direct download URL."""
    page_url = link.split("#")[0]
    current_url = str(getattr(tab, "url", "") or "").split("#")[0]
    navigated = current_url.rstrip("/") != page_url.rstrip("/")
    if navigated:
        try:
            from zendriver.cdp import page as cdp_page

            await tab.send(
                cdp_page.navigate(url=page_url, referrer=STEAMRIP_REFERER)
            )
            await tab.wait_for_ready_state("complete")
        except Exception as exc:
            logger.debug("Navigation failed for %s: %s", page_url, exc)
            return None, f"Navigation failed: {exc}"

        if not await _solve_cloudflare(tab):
            return None, "Turnstile/Cloudflare verification failed"

    try:
        html = await tab.evaluate(
            "document.documentElement ? document.documentElement.outerHTML : ''"
        )
    except Exception as exc:
        logger.debug("HTML read failed for %s: %s", page_url, exc)
        return None, f"Failed to read page HTML: {exc}"

    download_url = extract_bzzhr_download_link(html if isinstance(html, str) else "")
    if not download_url:
        return None, "copyDownloadLink not found"

    logger.info("[BZZHR] %s", download_url)
    script = (
        "(async()=>{"
        "try{"
        f"const r=await fetch({json.dumps(download_url)},{{"
        f"headers:{{'HX-Request':'true','Referer':{json.dumps(BZZHR_REFERER)}}}"
        "});"
        "return {status:r.status,hxRedirect:r.headers.get('HX-Redirect')||r.headers.get('hx-redirect')||null};"
        "}catch(e){"
        "return {error:String(e&&e.message||e)};"
        "}"
        "})()"
    )

    try:
        result = await tab.evaluate(script, await_promise=True)
    except Exception as exc:
        logger.debug("BZZHR fetch failed for %s: %s", download_url, exc)
        return None, f"BZZHR request failed: {exc}"

    if not isinstance(result, dict):
        logger.debug("Unexpected BZZHR response: %r", result)
        return None, f"Unexpected response body ({type(result).__name__})"
    if "error" in result:
        return None, f"BZZHR request failed: {result['error']}"

    status = result.get("status")
    if status is not None:
        try:
            status = int(status)
        except TypeError, ValueError:
            status = None
    logger.info("[STATUS] %s", status)
    if status is None or not (200 <= status < 300):
        return None, f"BZZHR request failed with non-2xx status {status}"

    direct_url = result.get("hxRedirect") or ""
    if not direct_url:
        return None, "HX-Redirect header missing from response"

    logger.info("[HX-REDIRECT] %s", direct_url)
    return direct_url, None


async def resolve_direct_url(tab, link: str) -> tuple[str | None, str | None]:
    """Resolve the direct download URL for a FuckingFast or BZZHR link.

    Opens *link* in the given *tab*, waits for Cloudflare/Turnstile to be
    ready, grabs the Turnstile token, POSTs to ``/f/{file_id}/go`` exactly like
    the site's download button, and reads the ``HX-Redirect`` response header.

    Returns ``(direct_url, None)`` on success or
    ``(None, error)`` on failure.
    """
    if RE_BZZHR_URL.search(link):
        return await resolve_bzzhr_url(tab, link)

    file_id_m = RE_FILE_ID.search(link)
    if not file_id_m:
        return None, f"No file ID found in {link}"
    file_id = file_id_m.group(1)

    page_url = link.split("#")[0]
    # await clear_host_data(tab, page_url)
    # try:
    #     await tab.get(page_url)
    # except Exception as exc:
    #     logger.debug("Navigation failed for %s: %s", page_url, exc)
    #     return None, f"Navigation failed: {exc}"

    # if not await _solve_cloudflare(tab):
    #     return None, "Turnstile/Cloudflare verification failed"

    post_path = f"/f/{file_id}/go"
    logger.info("[POST] %s", post_path)
    script = (
        "(async()=>{"
        "try{"
        f"const r=await fetch({post_path!r},{{"
        "method:'POST',"
        "headers:{'Accept':'*/*'}"
        "});"
        "return {status:r.status,hxRedirect:r.headers.get('HX-Redirect')||r.headers.get('hx-redirect')||null};"
        "}catch(e){"
        "return {error:String(e&&e.message||e)};"
        "}"
        "})()"
    )

    try:
        result = await tab.evaluate(script, await_promise=True)
    except Exception as exc:
        logger.debug("POST fetch failed for %s: %s", post_path, exc)
        return None, f"POST request failed: {exc}"

    if not isinstance(result, dict):
        logger.debug("Unexpected POST response: %r", result)
        return None, f"Unexpected response body ({type(result).__name__})"
    if "error" in result:
        error = str(result["error"])
        if error == "no_turnstile_token":
            logger.debug("Turnstile token unavailable on %s", page_url)
            return None, (
                "Turnstile token unavailable "
                f"(waited {ZENDRIVER_TURNSTILE_TOKEN_TIMEOUT_MS // 1000}s)"
            )
        return None, f"POST request failed: {error}"

    status = result.get("status")
    if status is not None:
        try:
            status = int(status)
        except TypeError, ValueError:
            status = None
    logger.info("[STATUS] %s", status)
    if status is None or not (200 <= status < 300):
        return None, f"POST failed with non-2xx status {status}"

    direct_url = result.get("hxRedirect") or ""
    if not direct_url:
        return None, "HX-Redirect header missing from response"

    logger.info("[HX-REDIRECT] %s", direct_url)
    return direct_url, None


_CLICK_DOWNLOAD_JS = """
(() => {
  const els = [...document.querySelectorAll('button, a')];
  const el = els.find(e => (e.textContent || '').trim().toLowerCase().includes('download file'))
    || els.find(e => (e.textContent || '').trim().toLowerCase() === 'download');
  if (!el) return false;
  el.scrollIntoView({block: 'center'});
  el.click();
  return true;
})()
"""

_TURNSTILE_TOKEN_JS = """
(() => {
  const el = document.querySelector('input[name="cf-turnstile-response"]');
  if (el && el.value) return el.value;
  try { return (window.turnstile && window.turnstile.getResponse()) || ''; }
  catch (e) { return ''; }
})()
"""


async def _ensure_tall_window(tab) -> None:
    """Grow the browser window (keeping its position) for Turnstile flows."""
    set_size = getattr(tab, "set_window_size", None)
    if set_size is None:
        return
    left, top, width = 0, 0, 500
    try:
        bounds = await tab.get_window()
        if isinstance(bounds, (tuple, list)) and len(bounds) >= 3:
            left, top = int(bounds[0] or 0), int(bounds[1] or 0)
            width = max(int(bounds[2] or 0), width)
        else:
            left = int(getattr(bounds, "left", 0) or 0)
            top = int(getattr(bounds, "top", 0) or 0)
            width = max(int(getattr(bounds, "width", 0) or 0), width)
    except Exception:
        pass
    try:
        await set_size(
            left=left,
            top=top,
            width=width,
            height=ZENDRIVER_TURNSTILE_WINDOW_HEIGHT,
        )
    except Exception as exc:
        logger.debug("Failed to resize window for Turnstile: %s", exc)


async def _close_ad_tabs(tab) -> None:
    """Close popup/ad tabs opened by Download clicks, keeping *tab*."""
    browser = getattr(tab, "browser", None)
    if browser is None:
        return
    try:
        tabs = browser.tabs
    except Exception:
        return
    for other in list(tabs or []):
        try:
            if other is tab:
                continue
            if getattr(other, "target_id", None) == getattr(tab, "target_id", None):
                continue
            if getattr(other, "type_", "page") != "page":
                continue
            await other.close()
            logger.debug("[mocha] closed ad tab %s", getattr(other, "url", ""))
        except Exception:
            logger.debug("Failed to close ad tab", exc_info=True)


async def mint_turnstile_token(tab, page_url: str) -> str | None:
    """Open *page_url*, trigger its Turnstile widget, return the token.

    Clicks the page's download button (which reveals the widget), solves the
    interactive challenge, then polls the standard token field.
    """
    page_url = page_url.split("#", 1)[0]
    current_url = str(getattr(tab, "url", "") or "").split("#", 1)[0]
    if current_url.rstrip("/") != page_url.rstrip("/"):
        try:
            from zendriver.cdp import page as cdp_page

            await tab.send(cdp_page.navigate(url=page_url))
        except Exception as exc:
            logger.debug("Mocha navigation failed for %s: %s", page_url, exc)
            return None
        try:
            await tab.wait_for_ready_state("interactive")
        except Exception:
            pass

    await _ensure_tall_window(tab)
    # Click Download as soon as the page is interactive (ads open/close
    # first), then check for an interstitial challenge once.
    try:
        await tab.evaluate(_CLICK_DOWNLOAD_JS)
    except Exception:
        pass
    await _close_ad_tabs(tab)
    await _solve_cloudflare(tab, present_timeout=2)
    first_click_at = asyncio.get_running_loop().time()

    timeout_s = ZENDRIVER_TURNSTILE_TOKEN_TIMEOUT_MS / 1000
    poll_s = ZENDRIVER_TURNSTILE_TOKEN_POLL_MS / 1000
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    last_click = first_click_at
    executed = False
    scrolled = False
    while loop.time() < deadline:
        try:
            token = await tab.evaluate(_TURNSTILE_TOKEN_JS)
        except Exception:
            token = None
        if isinstance(token, str) and token:
            await _close_ad_tabs(tab)
            return token

        now = loop.time()
        try:
            widget_present = bool(
                await tab.evaluate(
                    "!!document.querySelector('input[name=\"cf-turnstile-response\"]')"
                )
            )
        except Exception:
            widget_present = False

        if not widget_present:
            # The first clicks open ads; keep clicking Download until the
            # Turnstile widget actually appears on this tab, closing the
            # ad popup tabs each click opens.
            if now - last_click >= 1.0:
                try:
                    await tab.evaluate(_CLICK_DOWNLOAD_JS)
                except Exception as exc:
                    logger.debug("Mocha download click failed on %s: %s", page_url, exc)
                await _close_ad_tabs(tab)
                last_click = now
        elif not scrolled:
            # Bring the widget into view so the user can see/solve it.
            try:
                await tab.evaluate(_WIDGET_RECT_JS)
            except Exception:
                pass
            scrolled = True
        elif not executed:
            try:
                await tab.evaluate(
                    "(()=>{ try { window.turnstile.execute(); return true; }"
                    " catch(e) { return false; } })()"
                )
            except Exception:
                pass
            executed = True
            last_click = now
        elif now - last_click >= 1.5:
            await _click_turnstile_widget(tab)
            last_click = now
        await asyncio.sleep(poll_s)
    logger.debug("Turnstile token timed out on %s", page_url)
    return None


_WIDGET_RECT_JS = """
(() => {
  const find = (root) => {
    const el = root.querySelector('[data-sitekey], .cf-turnstile, iframe[src*="challenges.cloudflare.com"]');
    if (el) return el;
    for (const n of root.querySelectorAll('*')) {
      if (n.shadowRoot) { const f = find(n.shadowRoot); if (f) return f; }
    }
    return null;
  };
  const el = find(document);
  if (!el) return null;
  el.scrollIntoView({block: 'center'});
  const r = el.getBoundingClientRect();
  if (!r.width || !r.height) return null;
  return {x: r.left + (r.width > 100 ? 28 : r.width / 2), y: r.top + r.height / 2};
})()
"""


async def _click_turnstile_widget(tab) -> bool:
    """Click the embedded Turnstile widget checkbox via CDP mouse events."""
    try:
        rect = await tab.evaluate(_WIDGET_RECT_JS)
    except Exception:
        return False
    if not isinstance(rect, dict) or "x" not in rect or "y" not in rect:
        return False
    try:
        from zendriver.cdp import input as cdp_input

        for event_type in ("mousePressed", "mouseReleased"):
            await tab.send(
                cdp_input.dispatch_mouse_event(
                    type=event_type,
                    x=float(rect["x"]),
                    y=float(rect["y"]),
                    button="left",
                    click_count=1,
                )
            )
        return True
    except Exception as exc:
        logger.debug("Turnstile widget click failed: %s", exc)
        return False


_FETCH_HOOK_JS = """
(() => {
  if (window.__capInstalled) return true;
  window.__capInstalled = true;
  window.__capTicket = null;
  const origFetch = window.fetch.bind(window);
  window.fetch = async (...args) => {
    const res = await origFetch(...args);
    try {
      const url = String((args[0] && args[0].url) || args[0] || '');
      if (url.includes('/turnstile/verify')) {
        res.clone().json()
          .then(j => { if (j && j.ticket) window.__capTicket = j.ticket; })
          .catch(() => {});
      }
    } catch (e) {}
    return res;
  };
  return true;
})()
"""

_CAPTURE_JS = """
(() => {
  const el = document.querySelector('input[name="cf-turnstile-response"]');
  return {
    hasInput: !!el,
    token: el ? (el.value || '') : '',
    ticket: window.__capTicket || null,
  };
})()
"""


async def mint_mocha_ticket(
    tab, page_url: str
) -> tuple[str | None, str | None]:
    """Solve Mocha's Turnstile on *page_url*; return ``(ticket, token)``.

    The page auto-verifies on solve (consuming the token), so a fetch hook
    captures the resulting ticket. If the page does not auto-verify, the
    raw token is returned for the caller to exchange instead.
    """
    page_url = page_url.split("#", 1)[0]
    current_url = str(getattr(tab, "url", "") or "").split("#", 1)[0]
    if current_url.rstrip("/") != page_url.rstrip("/"):
        try:
            from zendriver.cdp import page as cdp_page

            await tab.send(cdp_page.navigate(url=page_url))
        except Exception as exc:
            logger.debug("Mocha navigation failed for %s: %s", page_url, exc)
            return None, None
        try:
            await tab.wait_for_ready_state("interactive")
        except Exception:
            pass

    await _ensure_tall_window(tab)
    try:
        await tab.evaluate(_FETCH_HOOK_JS)
    except Exception as exc:
        logger.debug("Mocha fetch hook failed on %s: %s", page_url, exc)
    # Click Download as soon as the page is interactive (ads open/close
    # first), then check for an interstitial challenge once.
    try:
        await tab.evaluate(_CLICK_DOWNLOAD_JS)
    except Exception:
        pass
    await _close_ad_tabs(tab)
    await _solve_cloudflare(tab, present_timeout=2)
    first_click_at = asyncio.get_running_loop().time()

    timeout_s = ZENDRIVER_TURNSTILE_TOKEN_TIMEOUT_MS / 1000
    poll_s = ZENDRIVER_TURNSTILE_TOKEN_POLL_MS / 1000
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    last_click = first_click_at
    executed = False
    scrolled = False
    token_seen_at: float | None = None
    last_token: str | None = None
    while loop.time() < deadline:
        try:
            cap = await tab.evaluate(_CAPTURE_JS)
        except Exception:
            cap = None
        if not isinstance(cap, dict):
            cap = {}
        ticket = cap.get("ticket")
        token = cap.get("token") or ""
        if ticket:
            await _close_ad_tabs(tab)
            return ticket, token or None
        if token:
            last_token = token
            now = loop.time()
            if token_seen_at is None:
                token_seen_at = now
            elif now - token_seen_at > 4:
                await _close_ad_tabs(tab)
                return None, token

        now = loop.time()
        if not cap.get("hasInput"):
            # First Download clicks open ads; keep clicking until the
            # Turnstile widget appears on this tab, closing ad tabs.
            if now - last_click >= 1.0:
                try:
                    await tab.evaluate(_CLICK_DOWNLOAD_JS)
                except Exception:
                    pass
                await _close_ad_tabs(tab)
                last_click = now
        elif not scrolled:
            # Bring the widget into view so the user can see/solve it.
            try:
                await tab.evaluate(_WIDGET_RECT_JS)
            except Exception:
                pass
            scrolled = True
        elif not executed:
            try:
                await tab.evaluate(
                    "(()=>{ try { window.turnstile.execute(); return true; }"
                    " catch(e) { return false; } })()"
                )
            except Exception:
                pass
            executed = True
            last_click = now
        elif now - last_click >= 1.5:
            await _click_turnstile_widget(tab)
            last_click = now
        await asyncio.sleep(poll_s)
    logger.debug("Mocha ticket/token timed out on %s", page_url)
    return None, last_token


async def mint_mocha_tickets(
    links: list[str],
    *,
    browser_executable_path: str | None = None,
    user_data_dir: str | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> tuple[dict[str, str], dict[str, str]]:
    """Mint Mocha tickets/tokens for share links in a single browser run.

    Returns ``(tickets, tokens)`` keyed by share token.
    """
    from ..download_hosts.mocha import parse_mocha_token

    tickets: dict[str, str] = {}
    tokens: dict[str, str] = {}
    client = ZendriverClient(user_data_dir=user_data_dir)
    tab = None
    try:
        await client.start(browser_executable_path=browser_executable_path)
        for link in links:
            if should_stop is not None and should_stop():
                break
            share = parse_mocha_token(link)
            if not share:
                continue
            if tab is None:
                tab = await client.navigate(
                    link.split("#", 1)[0], wait_until="interactive"
                )
            ticket, token = await mint_mocha_ticket(tab, link)
            if ticket:
                tickets[share] = ticket
                logger.info("[mocha] ticket captured for share %s", share)
            elif token:
                tokens[share] = token
                logger.info("[mocha] turnstile token minted for share %s", share)
            else:
                logger.warning("[mocha] verification failed for share %s", share)
    finally:
        await client.stop()
    return tickets, tokens


def mint_mocha_tickets_sync(
    links: list[str], should_stop: Callable[[], bool] | None = None
) -> tuple[dict[str, str], dict[str, str]]:
    """Synchronous wrapper for worker threads; owns a throwaway profile."""
    profile_index = 1
    user_data_dir = str(get_worker_profile_dir(profile_index))
    try:
        return asyncio.run(
            mint_mocha_tickets(
                links, user_data_dir=user_data_dir, should_stop=should_stop
            )
        )
    finally:
        remove_worker_profile_dir(profile_index)
