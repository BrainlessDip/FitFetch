"""Application-wide constants for FitFetch.

Every magic number, URL, regex pattern, timeout, and string literal
lives here.  Other modules should import from this file rather than
hard-coding values.
"""

from __future__ import annotations

import re

# ---------------------------------------------------------------------------
# Identity
# ---------------------------------------------------------------------------
VERSION = "1.4.6"
APP_NAME = "FitFetch"
OWNER = "BrainlessDip"

# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
REQUEST_TIMEOUT = 10
CF_TIMEOUT = 30
MAX_CF_THREADS = 10
NETWORK_TIMEOUT = 8

# ---------------------------------------------------------------------------
# Timing
# ---------------------------------------------------------------------------
STARTUP_UPDATE_DELAY_MS = 1500
CLOSE_WAIT_MS = 3000
# Grace period for joining V1 worker threads on close. An in-flight request is
# bounded by CF_TIMEOUT (30s), but the common case has nothing in flight and
# joins immediately.
CF_SHUTDOWN_WAIT_MS = 10000

# ---------------------------------------------------------------------------
# Pre-compiled regexes
# ---------------------------------------------------------------------------
RE_PART_NUM = re.compile(r"part(\d+)", re.IGNORECASE)
RE_FILE_ID = re.compile(r"fuckingfast\.co/([^#/?]+)")
RE_FITGIRL_URL = re.compile(
    r"^https?://(?:www\.)?fitgirl-repacks\.site/[a-zA-Z0-9\-_]+(?:/[a-zA-Z0-9\-_/]*)?/?$",
    re.IGNORECASE,
)
RE_STEAMRIP_URL = re.compile(
    r"^https?://(?:www\.)?steamrip\.com/[^\s]+$",
    re.IGNORECASE,
)
RE_BZZHR_URL = re.compile(
    r"https?://(?:[a-zA-Z0-9-]+\.)*bzzhr\.to/[^\s\"'<>()\[\]]+",
    re.IGNORECASE,
)
RE_BZZHR_COPY_LINK = re.compile(r"copyDownloadLink\('([^']+)'\)")
RE_EXTRACT_LINK = re.compile(
    r'https?://(?:[a-zA-Z0-9-]+\.)*fuckingfast\.co(?:/[^\s"\'<>]*)?'
)
# Same as RE_EXTRACT_LINK but path is mandatory and the URL may not run past
# Markdown link punctuation. Used when scanning pasted text: excluding ( ) [ ]
# keeps ``[label](url)`` and ``[url](url)`` (a URL used as its own display
# text) from being glued into one oversized match.
RE_FF_URL = re.compile(
    r"https?://(?:[a-zA-Z0-9-]+\.)*fuckingfast\.co/[^\s\"'<>()\[\]]+"
)
# Any http(s) token, used only to count how many pasted URLs were ignored.
RE_URL_LOOSE = re.compile(r"https?://[^\s\"'<>]+")
RE_RATE_LIMIT = re.compile(r"part(\d+)", re.IGNORECASE)

# ---------------------------------------------------------------------------
# Navigation
# ---------------------------------------------------------------------------
PAGE_EXTRACTOR = 0
PAGE_EXPLORER = 1
PAGE_SOURCES = 2

# Rows of the Extractor page's input stack; the Custom tab reuses that whole
# page and only swaps this row.
INPUT_URL = 0
INPUT_CUSTOM = 1

# ---------------------------------------------------------------------------
# Custom (pasted-link) tab
# ---------------------------------------------------------------------------
UNKNOWN_FILENAME = "Unknown file"
CUSTOM_INPUT_PLACEHOLDER = (
    "Paste FuckingFast, BZZHR, DropDrive, FilesYard, or Pixeldrain links here — "
    "one per line, or a whole list copied from anywhere.\n\nMarkdown links, "
    "plain URLs, and several links per line are all fine:\n"
    "- [https://fuckingfast.co/abc123#Game.part1.rar]"
    "(https://fuckingfast.co/abc123#Game.part1.rar)\n"
    "https://fuckingfast.co/def456#Game.part2.rar\n"
    "https://bzzhr.to/kgze9ln1colu\n"
    "https://dropdrive.rip/d/abc123#Game.part3.rar\n"
    "https://filesyard.com/f/abc123\n"
    "https://pixeldrain.com/u/abc123"
)

# ---------------------------------------------------------------------------
# Browser detection paths
# ---------------------------------------------------------------------------
BROWSER_PATHS: dict[str, list[str]] = {
    "Chrome": [
        r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
        r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
        r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    ],
    "Edge": [
        r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
        r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
        r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe",
        "/usr/bin/microsoft-edge",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    ],
    "Brave": [
        r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
        r"%ProgramFiles(x86)%\BraveSoftware\Brave-Browser\Application\brave.exe",
        r"%LocalAppData%\BraveSoftware\Brave-Browser\Application\brave.exe",
        "/usr/bin/brave-browser",
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    ],
    "Chromium": [
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ],
}

# ---------------------------------------------------------------------------
# Zendriver / browser automation
# ---------------------------------------------------------------------------
ZENDRIVER_CF_VERIFY_TIMEOUT = 20
ZENDRIVER_CF_VERIFY_CLICK_DELAY = 1
# Max time (ms) to wait on the page for the Turnstile token to appear, and
# how often (ms) to re-check the token input while waiting.
ZENDRIVER_TURNSTILE_TOKEN_TIMEOUT_MS = 30000
ZENDRIVER_TURNSTILE_TOKEN_POLL_MS = 250
# Window height used while solving a Turnstile widget (Mocha flow only);
# wider/taller than the usual compact extraction strip so the widget and
# the download button are visible without scrolling the page manually.
ZENDRIVER_TURNSTILE_WINDOW_HEIGHT = 720
ZENDRIVER_BROWSER_ARGS = [
    "--window-size=500,175",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    "--disable-sync",
    "--disable-background-networking",
    "--disable-popup-blocking",
]
# Vertical gap (px) between stacked extraction windows; also the fallback
# window size parsed from --window-size when that flag is missing.
ZENDRIVER_WINDOW_GAP = 5
ZENDRIVER_WINDOW_DEFAULT_WIDTH = 500
ZENDRIVER_WINDOW_DEFAULT_HEIGHT = 175

# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------
FITGIRL_SEARCH_URL = "https://fitgirl-repacks.site/"

# ---------------------------------------------------------------------------
# SteamRip / BZZHR
# ---------------------------------------------------------------------------
STEAMRIP_BASE_URL = "https://steamrip.com/"
STEAMRIP_SEARCH_URL = "https://steamrip.com/?s={query}"
STEAMRIP_REFERER = "https://steamrip.com"
BZZHR_BASE_URL = "https://bzzhr.to"
BZZHR_REFERER = "https://bzzhr.to"
BZZHR_MAX_ATTEMPTS = 3
BZZHR_403_RETRY_DELAY = 1.5

# ---------------------------------------------------------------------------
# GameBounty
# ---------------------------------------------------------------------------
GAMEBOUNTY_BASE_URL = "https://gamebounty.st/"
GAMEBOUNTY_REFERER = "https://gamebounty.st/"
GAMEBOUNTY_SEARCH_URL = (
    "https://gamebounty.st/api/v1/search?q={query}&page={page}&size=100&sort=relevance"
)
RE_GAMEBOUNTY_URL = re.compile(
    r"^https?://(?:www\.)?gamebounty\.st/[^\s]+$",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# gog-rev
# ---------------------------------------------------------------------------
GOGREV_BASE_URL = "https://gog-rev.com/"
GOGREV_REFERER = "https://gog-rev.com/"
GOGREV_SEARCH_URL = "https://gog-rev.com/search/?q={query}"
RE_GOGREV_URL = re.compile(
    r"^https?://(?:www\.)?gog-rev\.com/[^\s]+$",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Download hosts
# ---------------------------------------------------------------------------
DROPDRIVE_BASE_URL = "https://dropdrive.rip"
DROPDRIVE_REFERER = "https://dropdrive.rip/"
DROPDRIVE_CHALLENGE_URL = "https://dropdrive.rip/api/captcha/challenge"
DROPDRIVE_VERIFY_URL = "https://dropdrive.rip/api/files/download-verification"
RE_DROPDRIVE_URL = re.compile(
    r"https?://(?:www\.)?dropdrive\.rip/[df]/[A-Za-z0-9_-]+(?:[#?][^\s\"'<>()\[\]]*)?",
    re.IGNORECASE,
)

FILESYARD_BASE_URL = "https://filesyard.com/"
FILESYARD_DOWNLOADING_URL = "https://filesyard.com/downloading"
FILESYARD_REFERER = "https://filesyard.com/"
FILESYARD_WAIT_SECONDS = 6
RE_FILESYARD_URL = re.compile(
    r"https?://(?:www\.)?filesyard\.com/[^\s\"'<>()\[\]]+",
    re.IGNORECASE,
)

PIXELDRAIN_BASE_URL = "https://pixeldrain.com/"
RE_PIXELDRAIN_URL = re.compile(
    r"https?://(?:www\.)?pixeldrain\.com/(?:u|api/file)/[A-Za-z0-9_-]+"
    r"(?:[?#][^\s\"'<>()\[\]]*)?",
    re.IGNORECASE,
)

MOCHA_BASE_URL = "https://mocha.my/"
MOCHA_API_BASE_URL = "https://api.mocha.my"
RE_MOCHA_URL = re.compile(
    r"https?://(?:www\.)?mocha\.my/share/[A-Za-z0-9_-]+"
    r"(?:[?#][^\s\"'<>()\[\]]*)?",
    re.IGNORECASE,
)

FILEKEEPER_BASE_URL = "https://filekeeper.net/"
FILEKEEPER_REFERER = "https://filekeeper.net/"
RE_FILEKEEPER_URL = re.compile(
    r"https?://(?:www\.)?filekeeper\.net/[A-Za-z0-9_-]+"
    r"(?:/[^\s\"'<>()\[\]]*)?",
    re.IGNORECASE,
)
