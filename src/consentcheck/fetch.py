"""Polite fetching: robots.txt, at most one request per second per host, a generic user agent.

Bot protection is never worked around. A site that refuses us is reported as blocked."""

from __future__ import annotations

import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from consentcheck import USER_AGENT

MAX_BYTES = 5_000_000
MAX_REDIRECTS = 5
CHALLENGE_MARKERS = (
    "just a moment", "attention required", "access denied", "captcha", "are you a robot",
    "unusual traffic", "verify you are human", "request unsuccessful", "pardon our interruption",
)
CHALLENGE_HEADERS = ("cf-mitigated", "x-sucuri-id", "x-datadome", "x-px-")


@dataclass(slots=True)
class FetchResult:
    url: str
    final_url: str
    outcome: str  # ok | blocked | robots_disallowed | error
    status_code: int | None = None
    html: str = ""
    reason: str = ""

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
        )
        self._last: dict[str, float] = {}
        self._robots: dict[str, RobotFileParser | str] = {}  # parser, or "blocked" / "error"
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

    def _robots_for(self, url: str) -> RobotFileParser | str:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc.lower()}"
        if origin in self._robots:
            return self._robots[origin]
        parser = RobotFileParser()
        verdict: RobotFileParser | str
        try:
            resp = self._get(origin + "/robots.txt")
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
        except httpx.HTTPError:
            verdict = "error"
        self._robots[origin] = verdict
        return verdict

    def allowed(self, url: str) -> tuple[bool, str]:
        robots = self._robots_for(url)
        if robots == "blocked":
            return False, "robots.txt is not available to us (401 or 403)"
        if robots == "error":
            return False, "robots.txt could not be read"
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
                outcome = "robots_disallowed" if why.startswith("disallowed") else "blocked"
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
            body = resp.text[:MAX_BYTES]
            if looks_like_bot_wall(resp.status_code, resp.headers, body):
                self.blocked.append(current)
                return FetchResult(url, current, "blocked", resp.status_code, reason="bot protection or access refused")
            if resp.status_code >= 400:
                return FetchResult(url, current, "error", resp.status_code, reason=f"HTTP {resp.status_code}")
            ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
            if ctype and ctype not in ("text/html", "application/xhtml+xml", "text/plain"):
                return FetchResult(url, current, "error", resp.status_code, reason=f"unsupported content type {ctype}")
            return FetchResult(url, current, "ok", resp.status_code, html=body)
        return FetchResult(url, current, "error", reason="too many redirects")
