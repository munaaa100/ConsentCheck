"""Crawl a list of sites politely: find the policy, notice and grievance pages, store the text, write a manifest.

One Fetcher per site keeps every host to one request per second, whatever the number of workers. Sites that refuse
us are logged as blocked and left alone."""

from __future__ import annotations

import csv
import gzip
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from consentcheck.discover import common_policy_urls, discover, is_policy_text, looks_like_js_shell
from consentcheck.extract import Extracted, extract_html, extract_pdf, sha256_text
from consentcheck.fetch import FetchResult, Fetcher, Renderer

DEFAULT_KINDS = ("policy", "notice", "contact")
MAX_PROBES = 6

# status values in the manifest
OK, BLOCKED, ROBOTS, UNREACHABLE = "ok", "blocked", "robots_disallowed", "unreachable"
HTTP_ERROR, NO_POLICY, NOT_A_POLICY, NEEDS_JS = "http_error", "no_policy_found", "not_a_policy", "needs_js"
UNSUPPORTED = "unsupported_type"


@dataclass(slots=True)
class ManifestRow:
    domain: str
    url: str
    kind: str  # policy | notice | contact | home
    fetched_at: str
    status: str
    sha256: str = ""
    language: str = ""
    final_url: str = ""
    found_by: str = ""  # link | same-site link | other-site link | common path | none
    method: str = ""  # static | rendered | pdf
    chars: int = 0
    reason: str = ""
    discovered_url: str = ""  # the first candidate the discovery step chose, kept even when its page failed


MANIFEST_FIELDS = [f.name for f in fields(ManifestRow)]


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalise_domain(raw: str) -> str:
    raw = raw.strip().lower()
    host = urlsplit(raw if "://" in raw else "//" + raw).netloc or raw
    return host.split("@")[-1].split(":")[0].removeprefix("www.").strip("/")


def status_of(res: FetchResult) -> str:
    if res.outcome == "ok":
        return OK
    if res.outcome == "blocked":
        return BLOCKED
    if res.outcome == "robots_disallowed":
        return ROBOTS
    if res.reason.startswith("unsupported content type"):
        return UNSUPPORTED
    return HTTP_ERROR if res.reason.startswith("HTTP") else UNREACHABLE


class Store:
    """Texts and raw HTML under data/ (kept out of git); the manifest points at them by sha256."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def save(self, domain: str, kind: str, extracted: Extracted, res: FetchResult, digest: str) -> None:
        folder = self.root / domain
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{kind}-{digest[:10]}.txt").write_text(extracted.text, encoding="utf-8")
        if res.pdf:
            (folder / f"{kind}-{digest[:10]}.pdf").write_bytes(res.pdf)
        else:
            with gzip.open(folder / f"{kind}-{digest[:10]}.html.gz", "wt", encoding="utf-8") as fh:
                fh.write(res.html)


class ManifestWriter:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists() or self.path.stat().st_size == 0:
            with self.path.open("w", newline="", encoding="utf-8") as fh:
                csv.DictWriter(fh, fieldnames=MANIFEST_FIELDS).writeheader()

    def done_domains(self) -> set[str]:
        with self.path.open(newline="", encoding="utf-8") as fh:
            return {row["domain"] for row in csv.DictReader(fh)}

    def write(self, rows: list[ManifestRow]) -> None:
        with self._lock, self.path.open("a", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=MANIFEST_FIELDS)
            for row in rows:
                w.writerow(asdict(row))


def read_manifest(path: Path) -> list[dict]:
    with Path(path).open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


class SiteCrawl:
    def __init__(self, domain: str, fetcher: Fetcher, store: Store | None, renderer: Renderer | None,
                 kinds: tuple[str, ...], clock=now_utc) -> None:
        self.domain = domain
        self.fetcher = fetcher
        self.store = store
        self.renderer = renderer
        self.kinds = kinds
        self.clock = clock
        self.rows: list[ManifestRow] = []

    def row(self, url: str, kind: str, status: str, **kw) -> ManifestRow:
        r = ManifestRow(self.domain, url, kind, self.clock(), status, **kw)
        self.rows.append(r)
        return r

    def home(self, start_urls: list[str]) -> FetchResult | None:
        """Apex first, then www: some sites answer on one name only (a certificate for www alone, for example)."""
        last: FetchResult | None = None
        for url in start_urls:
            res = self.fetcher.fetch(url)
            if res.ok:
                return res
            last = res
            if res.outcome in ("blocked", "robots_disallowed"):
                break  # a refusal on one name is a refusal; do not try another name
        assert last is not None
        self.row(last.url, "home", status_of(last), final_url=last.final_url, reason=last.reason)
        return None

    def read(self, url: str, kind: str) -> tuple[str, FetchResult, Extracted, str] | tuple[str, FetchResult, None, str]:
        """Fetch one page and extract it. Returns (status, result, extracted or None, method)."""
        res = self.fetcher.fetch(url)
        if not res.ok:
            return status_of(res), res, None, "static"
        if res.pdf:
            ext = extract_pdf(res.pdf)
            return (OK if is_policy_text(ext.text, kind, ext.language) else NOT_A_POLICY), res, ext, "pdf"
        ext = extract_html(res.html)
        method = "static"
        if len(ext.text) < 400 and looks_like_js_shell(res.html, len(ext.text)) and self.renderer:
            drawn = self.renderer.fetch(res.final_url, self.fetcher)
            if drawn.ok:
                again = extract_html(drawn.html)
                if len(again.text) > len(ext.text):
                    res, ext, method = drawn, again, "rendered"
        if not is_policy_text(ext.text, kind, ext.language):
            shell = looks_like_js_shell(res.html, len(ext.text)) and method == "static"
            return (NEEDS_JS if shell else NOT_A_POLICY), res, ext, method
        return OK, res, ext, method

    def keep(self, url: str, kind: str, found_by: str, discovered: str = "") -> str:
        status, res, ext, method = self.read(url, kind)
        if status != OK or ext is None:
            self.row(url, kind, status, final_url=res.final_url, found_by=found_by, method=method,
                     chars=len(ext.text) if ext else 0, reason=res.reason, discovered_url=discovered)
            return status
        digest = sha256_text(ext.text)
        if self.store:
            self.store.save(self.domain, kind, ext, res, digest)
        self.row(url, kind, OK, sha256=digest, language=ext.language, final_url=res.final_url, found_by=found_by,
                 method=method, chars=len(ext.text), discovered_url=discovered)
        return OK

    def run(self, start_urls: list[str] | None = None) -> list[ManifestRow]:
        start_urls = start_urls or [f"https://{self.domain}/", f"https://www.{self.domain}/"]
        home = self.home(start_urls)
        if home is None:
            return self.rows
        found = discover(home.html, home.final_url)
        link = found.best_own("policy")
        if link is None and self.renderer:
            drawn = self.renderer.fetch(home.final_url, self.fetcher)
            if drawn.ok:
                found = discover(drawn.html, drawn.final_url)
                link = found.best_own("policy")
        self.policy(home, found, link)
        if "notice" in self.kinds:
            n = found.best_own("notice")
            if n:
                self.keep(n.url, "notice", _how(n))
        if "contact" in self.kinds:
            c = next((l for l in found.links["contact"] if "grievance" in (l.text + l.url).lower() and "same site" in l.reasons), None)
            if c:
                self.keep(c.url, "contact", _how(c))
        return self.rows

    def policy(self, home: FetchResult, found, link) -> None:
        tried = ""
        if link is not None:
            tried = link.url
            status = self.keep(link.url, "policy", _how(link), discovered=link.url)
            if status == OK or status in (BLOCKED, ROBOTS):
                return  # a refusal ends the attempt; no other paths are tried
        probes = [u for u in common_policy_urls(home.final_url)[:MAX_PROBES] if u != tried]
        for probe in probes:
            if self._probe(probe, tried):
                return
        if link is None:
            self.row("", "policy", NO_POLICY, final_url=home.final_url, found_by="none", reason="no link on the home page and no common path worked")

    def _probe(self, url: str, discovered: str) -> bool:
        status, res, ext, method = self.read(url, "policy")
        if status != OK or ext is None:
            return False
        digest = sha256_text(ext.text)
        if self.store:
            self.store.save(self.domain, "policy", ext, res, digest)
        self.row(url, "policy", OK, sha256=digest, language=ext.language, final_url=res.final_url, found_by="common path",
                 method=method, chars=len(ext.text), discovered_url=discovered)
        return True


def _how(link) -> str:
    return "same-site link" if "same site" in link.reasons else "other-site link"


def crawl_sites(domains: list[str], manifest: Path, store_dir: Path | None, workers: int = 6,
                kinds: tuple[str, ...] = DEFAULT_KINDS, render: bool = False, resume: bool = True,
                min_interval: float = 1.0, progress=None) -> dict[str, int]:
    """Crawl `domains`; append rows to `manifest`. Returns a count per status of the policy-or-home rows."""
    writer = ManifestWriter(manifest)
    skip = writer.done_domains() if resume else set()
    todo = [d for d in dict.fromkeys(normalise_domain(d) for d in domains) if d and d not in skip]
    store = Store(store_dir) if store_dir else None
    counts: dict[str, int] = {}
    count_lock = threading.Lock()

    def one(domain: str) -> None:
        with Fetcher(min_interval=min_interval) as fetcher:
            try:
                rows = SiteCrawl(domain, fetcher, store, renderer, kinds).run()
            except Exception as err:  # one bad site must not stop the run
                rows = [ManifestRow(domain, "", "home", now_utc(), UNREACHABLE, reason=f"crawler error: {type(err).__name__}: {err}"[:200])]
        writer.write(rows)
        main = [r for r in rows if r.kind in ("policy", "home")][-1]
        with count_lock:
            counts[main.status] = counts.get(main.status, 0) + 1
        if progress:
            progress(domain, main.status)

    renderer = None
    try:
        if render:
            renderer = Renderer()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(one, todo))
    finally:
        if renderer:
            renderer.close()
    return counts
