"""Polite fetching: robots.txt, at most one request per second per host, a generic user agent.

Bot protection is never worked around. A site that refuses us is reported as blocked."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from consentcheck import USER_AGENT

MAX_BYTES = 5_000_000
MAX_PDF_BYTES = 15_000_000
MAX_REDIRECTS = 5
CHALLENGE_MARKERS = (
    "just a moment", "attention required", "access denied", "captcha", "are you a robot",
    "unusual traffic", "verify you are human", "request unsuccessful", "pardon our interruption",
)
CHALLENGE_HEADERS = ("cf-mitigated", "x-sucuri-id", "x-datadome", "x-px-")


def _tls_context():
    """The operating system's trust store, which completes certificate chains the way a browser does.
    Python's bundled list cannot, and many Indian sites serve their certificate without the intermediate.
    Verification is never switched off: an expired or untrusted certificate stays an error."""
    try:
        import ssl

        import truststore

        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except ImportError:
        return True


@dataclass(slots=True)
class FetchResult:
    url: str
    final_url: str
    outcome: str  # ok | blocked | robots_disallowed | error
    status_code: int | None = None
    html: str = ""
    reason: str = ""
    pdf: bytes = b""

    @property
    def ok(self) -> bool:
        return self.outcome == "ok"


def looks_like_bot_wall(status: int, headers: httpx.Headers, body: str) -> bool:
    if any(k.lower().startswith(CHALLENGE_HEADERS) for k in headers):
        return status in (403, 429, 503)
    if status in (401, 403, 429):
        return True
    if status == 503 or (status == 200 and len(body) < 20_000):
        low = body[:20_000].lower()
        return any(m in low for m in CHALLENGE_MARKERS) and (status == 503 or "<form" in low or "captcha" in low)
    return False


class Fetcher:
    def __init__(
        self,
        min_interval: float = 1.0,
        timeout: float = 30.0,
        user_agent: str = USER_AGENT,
        clock=time.monotonic,
        sleep=time.sleep,
        client: httpx.Client | None = None,
    ) -> None:
        self.min_interval = min_interval
        self.clock = clock
        self.sleep = sleep
        self.user_agent = user_agent
        self.client = client or httpx.Client(
            headers={"User-Agent": user_agent, "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5"},
            timeout=timeout,
            follow_redirects=False,
            verify=_tls_context(),
        )
        self._last: dict[str, float] = {}
        self._robots: dict[str, RobotFileParser | str] = {}  # parser, or "blocked" / "error"
        self._unreachable: dict[str, str] = {}
        self.blocked: list[str] = []

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> "Fetcher":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _wait(self, host: str) -> None:
        last = self._last.get(host)
        if last is not None:
            gap = self.min_interval - (self.clock() - last)
            if gap > 0:
                self.sleep(gap)
        self._last[host] = self.clock()

    def _get(self, url: str) -> httpx.Response:
        self._wait(urlsplit(url).netloc.lower())
        return self.client.get(url)

    def _get_following(self, url: str) -> httpx.Response:
        """GET that follows redirects by hand so every hop keeps to the per-host delay."""
        resp = self._get(url)
        for _ in range(MAX_REDIRECTS):
            if resp.status_code not in (301, 302, 303, 307, 308) or not resp.headers.get("location"):
                break
            url = urljoin(url, resp.headers["location"])
            resp = self._get(url)
        return resp

    def _robots_for(self, url: str) -> RobotFileParser | str:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc.lower()}"
        if origin in self._robots:
            return self._robots[origin]
        parser = RobotFileParser()
        verdict: RobotFileParser | str
        try:
            resp = self._get_following(origin + "/robots.txt")
            if resp.status_code in (401, 403):
                verdict = "blocked"
            elif resp.status_code >= 500:
                verdict = "error"
            elif resp.status_code >= 400:
                parser.parse([])  # no robots.txt: everything allowed
                verdict = parser
            else:
                parser.parse(resp.text.splitlines())
                verdict = parser
        except httpx.HTTPError as err:
            verdict = "unreachable"
            self._unreachable[origin] = f"{type(err).__name__}: {err}"
        self._robots[origin] = verdict
        return verdict

    def allowed(self, url: str) -> tuple[bool, str]:
        robots = self._robots_for(url)
        if robots == "blocked":
            return False, "robots.txt is not available to us (401 or 403)"
        if robots == "unreachable":
            parts = urlsplit(url)
            return False, "unreachable: " + self._unreachable.get(f"{parts.scheme}://{parts.netloc.lower()}", "")
        if robots == "error":
            return False, "robots.txt could not be read (server error)"
        assert isinstance(robots, RobotFileParser)
        if not robots.can_fetch(self.user_agent, url):
            return False, "disallowed by robots.txt"
        return True, ""

    def fetch(self, url: str) -> FetchResult:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            if urlsplit(current).scheme not in ("http", "https"):
                return FetchResult(url, current, "error", reason="unsupported URL scheme")
            ok, why = self.allowed(current)
            if not ok:
                outcome = "robots_disallowed" if why.startswith("disallowed") else "error" if why.startswith("unreachable") else "blocked"
                if outcome == "blocked":
                    self.blocked.append(current)
                return FetchResult(url, current, outcome, reason=why)
            try:
                resp = self._get(current)
            except httpx.HTTPError as err:
                return FetchResult(url, current, "error", reason=f"{type(err).__name__}: {err}")
            if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                current = urljoin(current, resp.headers["location"])
                continue
            ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
            if resp.status_code < 400 and (ctype == "application/pdf" or (not ctype and resp.content[:5] == b"%PDF-")):
                if len(resp.content) > MAX_PDF_BYTES:
                    return FetchResult(url, current, "error", resp.status_code, reason="PDF too large")
                return FetchResult(url, current, "ok", resp.status_code, pdf=resp.content)
            body = resp.text[:MAX_BYTES]
            if looks_like_bot_wall(resp.status_code, resp.headers, body):
                self.blocked.append(current)
                return FetchResult(url, current, "blocked", resp.status_code, reason="bot protection or access refused")
            if resp.status_code >= 400:
                return FetchResult(url, current, "error", resp.status_code, reason=f"HTTP {resp.status_code}")
            if ctype and ctype not in ("text/html", "application/xhtml+xml", "text/plain"):
                return FetchResult(url, current, "error", resp.status_code, reason=f"unsupported content type {ctype}")
            return FetchResult(url, current, "ok", resp.status_code, html=body)
        return FetchResult(url, current, "error", reason="too many redirects")


class Renderer:
    """Optional: draws a page in headless Chrome for sites whose text is built by JavaScript.

    Used only after the plain fetch was allowed by robots.txt and returned a script-only page. It reads the page
    as an ordinary browser would; it does not hide what we are and it does not try to pass bot checks.
    The browser lives on one worker thread, because Playwright's sync API is tied to the thread that started it."""

    def __init__(self, user_agent: str = USER_AGENT, timeout: float = 30.0) -> None:
        self.user_agent = user_agent
        self.timeout = timeout
        self._pool = ThreadPoolExecutor(max_workers=1)
        self._pw = None
        self._browser = None
        self._context = None

    def _start(self) -> None:
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        try:
            self._browser = self._pw.chromium.launch(channel="chrome", headless=True)
        except Exception:
            self._browser = self._pw.chromium.launch(headless=True)
        self._context = self._browser.new_context(user_agent=self.user_agent)

    def _stop(self) -> None:
        for part in (self._context, self._browser):
            try:
                if part:
                    part.close()
            except Exception:
                pass
        if self._pw:
            self._pw.stop()
        self._pw = self._browser = self._context = None

    def close(self) -> None:
        self._pool.submit(self._stop).result()
        self._pool.shutdown()

    def __enter__(self) -> "Renderer":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _draw(self, url: str) -> tuple[str, str]:
        if self._context is None:
            self._start()
        page = self._context.new_page()
        try:
            try:
                page.goto(url, wait_until="networkidle", timeout=self.timeout * 1000)
            except Exception:
                pass  # keep whatever has been drawn so far
            return page.content(), page.url
        finally:
            page.close()

    def fetch(self, url: str, fetcher: Fetcher) -> FetchResult:
        """Draw `url`, using the site's own Fetcher for its robots.txt rule and its one-request-per-second delay."""
        ok, why = fetcher.allowed(url)
        if not ok:
            kind = "robots_disallowed" if why.startswith("disallowed") else "error" if why.startswith("unreachable") else "blocked"
            return FetchResult(url, url, kind, reason=why)
        fetcher._wait(urlsplit(url).netloc.lower())
        try:
            html, final = self._pool.submit(self._draw, url).result()
        except Exception as err:
            return FetchResult(url, url, "error", reason=f"render failed: {type(err).__name__}")
        if looks_like_bot_wall(200, httpx.Headers(), html):
            fetcher.blocked.append(url)
            return FetchResult(url, final, "blocked", 200, reason="bot protection page after rendering")
        return FetchResult(url, final, "ok", 200, html=html[:MAX_BYTES])
