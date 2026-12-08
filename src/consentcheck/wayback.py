"""Find a site's privacy policy as the Wayback Machine archived it near a target date.

For each site and snapshot the steps are:
1. look up the policy URL known from the live crawl, take the capture nearest the target date within the window;
2. if there is none, read the archived home page of that date, find the policy link in it, and look that URL up;
3. as a last resort, look up a few common policy paths.

Every request to archive.org goes through one limiter (at most one request a second, whatever happens), retries
back off, and the user agent is the generic project one. Texts are saved under a data folder kept out of git;
the manifest carries the archive timestamp, the archive URL and the text hash."""

from __future__ import annotations

import csv
import time
from dataclasses import asdict, dataclass, fields
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx

from consentcheck import USER_AGENT
from consentcheck.crawl import normalise_domain, read_manifest
from consentcheck.discover import discover, is_policy_text
from consentcheck.extract import extract_html, extract_pdf, sha256_text
from consentcheck.fetch import _tls_context

CDX = "https://web.archive.org/cdx/search/cdx"
RAW = "https://web.archive.org/web/{ts}id_/{url}"


def _text(resp: httpx.Response, limit: int = 5_000_000) -> str:
    """Response text with lone surrogates (possible under charsets such as UTF-7) replaced, so the parser accepts it."""
    return resp.text[:limit].encode("utf-8", "replace").decode("utf-8")
WINDOW_DAYS = 60
MAX_TEXT_TRIES = 3
COMMON = ("/privacy-policy", "/privacy", "/privacy-policy/")

OK, NO_CAPTURE, NOT_A_POLICY, ERROR = "ok", "no_capture", "not_a_policy", "archive_error"


@dataclass(slots=True)
class WaybackRow:
    domain: str
    snapshot: str  # S0a | S0b
    target_date: str
    status: str
    policy_url: str = ""
    archive_timestamp: str = ""
    archive_url: str = ""
    days_from_target: str = ""
    url_source: str = ""  # live url | archived home | common path
    sha256: str = ""
    chars: int = 0
    language: str = ""
    method: str = ""  # html | pdf
    reason: str = ""


FIELDS = [f.name for f in fields(WaybackRow)]


class ArchiveError(Exception):
    pass


class Archive:
    """The only door to archive.org: one request a second, retries with backoff, a generic user agent."""

    def __init__(self, min_interval: float = 1.0, retries: int = 4, backoff: float = 5.0, timeout: float = 60.0,
                 client: httpx.Client | None = None, clock=time.monotonic, sleep=time.sleep) -> None:
        self.min_interval = min_interval
        self.retries = retries
        self.backoff = backoff
        self.clock = clock
        self.sleep = sleep
        self.client = client or httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=timeout,
                                             follow_redirects=True, verify=_tls_context())
        self._last: float | None = None
        self.requests = 0

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> "Archive":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _pace(self) -> None:
        if self._last is not None:
            gap = self.min_interval - (self.clock() - self._last)
            if gap > 0:
                self.sleep(gap)
        self._last = self.clock()

    def get(self, url: str, params: dict | None = None) -> httpx.Response:
        """GET with backoff on 429, 5xx and network errors. A 404 or other 4xx is returned as it is."""
        wait = self.backoff
        last = ""
        for attempt in range(self.retries + 1):
            self._pace()
            self.requests += 1
            try:
                resp = self.client.get(url, params=params)
            except httpx.HTTPError as err:
                last = f"{type(err).__name__}"
            else:
                if resp.status_code != 429 and resp.status_code < 500:
                    return resp
                last = f"HTTP {resp.status_code}"
                retry_after = resp.headers.get("retry-after", "")
                if retry_after.isdigit():
                    wait = max(wait, min(float(retry_after), 300.0))
            if attempt < self.retries:
                self.sleep(wait)
                wait = min(wait * 2, 120.0)
        raise ArchiveError(last)

    def closest(self, url: str, target: date, window: int = WINDOW_DAYS, limit: int = 5) -> list[tuple[str, str, str]]:
        """Captures of `url` with status 200 within the window, nearest the target first: (timestamp, original, mimetype)."""
        params = {
            "url": url, "output": "json", "fl": "timestamp,original,mimetype", "filter": "statuscode:200",
            "from": (target - timedelta(days=window)).strftime("%Y%m%d"),
            "to": (target + timedelta(days=window)).strftime("%Y%m%d"),
            "sort": "closest", "closest": target.strftime("%Y%m%d"), "limit": str(limit),
        }
        resp = self.get(CDX, params)
        if resp.status_code != 200:
            raise ArchiveError(f"CDX HTTP {resp.status_code}")
        text = resp.text.strip()
        if not text:
            return []
        rows = resp.json()
        return [tuple(r) for r in rows[1:]] if rows and rows[0][0] == "timestamp" else [tuple(r) for r in rows]

    def raw(self, timestamp: str, url: str) -> httpx.Response:
        return self.get(RAW.format(ts=timestamp, url=url))


def parse_ts(ts: str) -> datetime:
    return datetime.strptime(ts[:14].ljust(14, "0"), "%Y%m%d%H%M%S")


def days_between(ts: str, target: date) -> int:
    return (parse_ts(ts).date() - target).days


def url_variants(url: str) -> list[str]:
    """The URL as given, then with the trailing slash flipped; the archive index matches exact paths."""
    parts = urlsplit(url)
    out = [url]
    if parts.path not in ("", "/"):
        out.append(url.rstrip("/") if url.endswith("/") else url + "/")
    return out


class SiteHistory:
    def __init__(self, archive: Archive, store_root: Path | None) -> None:
        self.archive = archive
        self.store_root = Path(store_root) if store_root else None

    def _lookup(self, urls: list[str], target: date) -> tuple[str, str, str] | None:
        """First capture found across the given URLs (each tried in turn), nearest the target."""
        for url in urls:
            for variant in url_variants(url):
                found = self.archive.closest(variant, target)
                if found:
                    ts, original, mime = found[0]
                    return ts, original, mime
        return None

    def _read(self, ts: str, url: str, mime: str):
        """Fetch one capture and return (extracted, method) or (None, reason)."""
        resp = self.archive.raw(ts, url)
        if resp.status_code != 200:
            return None, f"archive HTTP {resp.status_code}"
        if "pdf" in mime.lower() or resp.content[:5] == b"%PDF-":
            return extract_pdf(resp.content), "pdf"
        return extract_html(_text(resp)), "html"

    def _try_policy(self, row: WaybackRow, cap: tuple[str, str, str], target: date, source: str) -> bool:
        ts, original, mime = cap
        ext, method = self._read(ts, original, mime)
        row.policy_url, row.archive_timestamp, row.url_source = original, ts, source
        row.archive_url = RAW.format(ts=ts, url=original)
        row.days_from_target = str(days_between(ts, target))
        if ext is None:
            row.status, row.reason = ERROR, method
            return False
        row.chars, row.language, row.method = len(ext.text), ext.language, method
        if not is_policy_text(ext.text, "policy", ext.language):
            row.status, row.reason = NOT_A_POLICY, "capture does not read like a privacy policy"
            return False
        row.status, row.sha256, row.reason = OK, sha256_text(ext.text), ""
        if self.store_root:
            folder = self.store_root / row.snapshot / row.domain
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"policy-{ts}-{row.sha256[:10]}.txt").write_text(ext.text, encoding="utf-8")
        return True

    def snapshot(self, domain: str, label: str, target: date, known_urls: list[str]) -> WaybackRow:
        row = WaybackRow(domain, label, target.isoformat(), NO_CAPTURE, reason="no capture within the window")
        tried: set[str] = set()

        def attempt(urls: list[str], source: str) -> bool:
            for url in urls:
                for variant in url_variants(url):
                    if variant in tried:
                        continue
                    tried.add(variant)
                    for cap in self.archive.closest(variant, target)[:MAX_TEXT_TRIES]:
                        if self._try_policy(row, cap, target, source):
                            return True
            return False

        try:
            if known_urls and attempt(known_urls, "live url"):
                return row
            if attempt(self._policy_from_archived_home(domain, target), "archived home"):
                return row
            attempt([f"{domain}{p}" for p in COMMON], "common path")
        except ArchiveError as err:
            if row.status != OK:
                row.status, row.reason = ERROR, f"archive.org: {err}"
        except Exception as err:  # one odd capture must not stop a run of thousands; --retry-errors tries again
            if row.status != OK:
                row.status, row.reason = ERROR, f"{type(err).__name__}: {err}"[:200]
        return row

    def _policy_from_archived_home(self, domain: str, target: date) -> list[str]:
        for host in (domain, f"www.{domain}"):
            for variant in (host, host + "/"):
                found = self.archive.closest(variant, target, limit=3)
                if not found:
                    continue
                ts, original, _ = found[0]
                resp = self.archive.raw(ts, original)
                if resp.status_code != 200:
                    continue
                try:
                    link = discover(_text(resp), original).best_own("policy")
                except ValueError:  # malformed links in old markup, e.g. "http://[home]/"
                    return []
                return [self._unwrap(link.url)] if link else []
        return []

    @staticmethod
    def _unwrap(url: str) -> str:
        """Archived pages sometimes link through the archive's own prefix; keep the original address."""
        marker = "web.archive.org/web/"
        if marker in url:
            tail = url.split(marker, 1)[1]
            return tail.split("/", 1)[1] if "/" in tail else url
        return url


class WaybackManifest:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists() or self.path.stat().st_size == 0:
            with self.path.open("w", newline="", encoding="utf-8") as fh:
                csv.DictWriter(fh, fieldnames=FIELDS).writeheader()

    def drop_errors(self) -> int:
        """Remove rows that failed because archive.org did not answer, so a rerun looks them up again."""
        with self.path.open(newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        keep = [r for r in rows if r["status"] != ERROR]
        with self.path.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=FIELDS)
            w.writeheader()
            w.writerows(keep)
        return len(rows) - len(keep)

    def done(self) -> set[tuple[str, str]]:
        with self.path.open(newline="", encoding="utf-8") as fh:
            return {(r["domain"], r["snapshot"]) for r in csv.DictReader(fh)}

    def write(self, row: WaybackRow) -> None:
        with self.path.open("a", newline="", encoding="utf-8") as fh:
            csv.DictWriter(fh, fieldnames=FIELDS).writerow(asdict(row))


def known_policy_urls(live_manifest: Path | None, hints: dict[str, str]) -> dict[str, list[str]]:
    """Policy URLs per domain from the live crawl manifest (final URL first), then any listing hint.
    A bare home page is not a policy URL, so rows that failed with only the home address give nothing."""
    out: dict[str, list[str]] = {}
    if live_manifest:
        for r in read_manifest(live_manifest):
            if r["kind"] != "policy":
                continue
            for key in ("final_url", "url", "discovered_url"):
                u = r.get(key, "")
                if u.startswith("http") and urlsplit(u).path.strip("/") and u not in out.setdefault(r["domain"], []):
                    out[r["domain"]].append(u)
    for domain, hint in hints.items():
        if hint.startswith("http") and hint not in out.setdefault(domain, []):
            out[domain].append(hint)
    return out


def run(domains: list[str], targets: dict[str, date], manifest: Path, data: Path | None, live_manifest: Path | None,
        hints: dict[str, str] | None = None, archive: Archive | None = None, progress=None,
        retry_errors: bool = False, min_interval: float = 1.0) -> dict[str, dict[str, int]]:
    out = WaybackManifest(manifest)
    if retry_errors:
        out.drop_errors()
    known = known_policy_urls(live_manifest, hints or {})
    done = out.done()
    counts: dict[str, dict[str, int]] = {label: {} for label in targets}
    own = archive is None
    archive = archive or Archive(min_interval=min_interval)
    try:
        history = SiteHistory(archive, data)
        for domain in domains:
            for label, target in targets.items():
                if (domain, label) in done:
                    continue
                row = history.snapshot(normalise_domain(domain), label, target, known.get(domain, []))
                out.write(row)
                counts[label][row.status] = counts[label].get(row.status, 0) + 1
                if progress:
                    progress(domain, label, row.status)
    finally:
        if own:
            archive.close()
    return counts


def coverage(manifest: Path, frame: dict[str, tuple[str, str]]) -> str:
    """Markdown tables of sites with an archived policy per snapshot, by stratum and by sector.
    `frame` maps a domain to (stratum, sector)."""
    rows = read_manifest(manifest)
    labels = sorted({r["snapshot"] for r in rows})
    by_site: dict[str, dict[str, str]] = {}
    for r in rows:
        by_site.setdefault(r["domain"], {})[r["snapshot"]] = r["status"]
    sites = sorted(by_site)

    def table(title: str, keyfn) -> list[str]:
        groups: dict[str, list[str]] = {}
        for d in sites:
            groups.setdefault(keyfn(d), []).append(d)
        head = ["| " + title + " | Sites | " + " | ".join(f"{l} policy" for l in labels) + " | both |", "|---|---|" + "---|" * (len(labels) + 1)]
        body = []
        for key in sorted(groups):
            ds = groups[key]
            cells = [sum(by_site[d].get(l) == OK for d in ds) for l in labels]
            both = sum(all(by_site[d].get(l) == OK for l in labels) for d in ds)
            body.append(f"| {key} | {len(ds)} | " + " | ".join(f"{c} ({100 * c / len(ds):.0f}%)" for c in cells) + f" | {both} ({100 * both / len(ds):.0f}%) |")
        n = len(sites)
        total = [sum(by_site[d].get(l) == OK for d in sites) for l in labels]
        both = sum(all(by_site[d].get(l) == OK for l in labels) for d in sites)
        body.append(f"| **All** | **{n}** | " + " | ".join(f"**{t} ({100 * t / n:.0f}%)**" for t in total) + f" | **{both} ({100 * both / n:.0f}%)** |")
        return head + body + [""]

    lines = table("Stratum", lambda d: frame.get(d, ("unknown", ""))[0])
    lines += table("Sector", lambda d: frame.get(d, ("", "unknown"))[1])
    for label in labels:
        counts: dict[str, int] = {}
        for d in sites:
            s = by_site[d].get(label, "missing")
            counts[s] = counts.get(s, 0) + 1
        lines.append(f"{label} outcomes: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1])))
    return "\n".join(lines)
