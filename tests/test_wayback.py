import json
from datetime import date

import httpx

from consentcheck import wayback
from consentcheck.wayback import Archive, SiteHistory, coverage, days_between, url_variants

POLICY = ("<html><body><h1>Privacy Policy</h1>" + "<p>We collect personal data such as your name and email. "
          "Your privacy matters to us.</p>" * 30 + "</body></html>")
HOME = '<html><body><a href="/legal/privacy-notice">Privacy Policy</a></body></html>'
TARGET = date(2023, 7, 15)


def make_archive(handler, **kw):
    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    return Archive(client=client, sleep=lambda s: None, **kw)


def cdx_reply(rows):
    return httpx.Response(200, text=json.dumps([["timestamp", "original", "mimetype"], *rows]) if rows else "")


def test_policy_found_by_known_url(tmp_path):
    def handler(req):
        if "cdx" in req.url.path:
            return cdx_reply([["20230701120000", "https://a.in/privacy", "text/html"]]) if "a.in/privacy" in req.url.params["url"] else cdx_reply([])
        return httpx.Response(200, text=POLICY)

    row = SiteHistory(make_archive(handler), tmp_path).snapshot("a.in", "S0a", TARGET, ["https://a.in/privacy"])
    assert row.status == "ok" and row.url_source == "live url" and row.days_from_target == "-14"
    assert len(row.sha256) == 64
    assert list((tmp_path / "S0a" / "a.in").glob("policy-20230701120000-*.txt"))


def test_policy_url_found_from_archived_home():
    def handler(req):
        if "cdx" in req.url.path:
            u = req.url.params["url"]
            if u in ("a.in", "a.in/"):
                return cdx_reply([["20230710000000", "http://a.in/", "text/html"]])
            if "legal/privacy-notice" in u:
                return cdx_reply([["20230712000000", "http://a.in/legal/privacy-notice", "text/html"]])
            return cdx_reply([])
        return httpx.Response(200, text=HOME if req.url.path.endswith("a.in/") else POLICY)

    row = SiteHistory(make_archive(handler), None).snapshot("a.in", "S0a", TARGET, ["https://a.in/old-policy"])
    assert row.status == "ok" and row.url_source == "archived home"
    assert row.policy_url == "http://a.in/legal/privacy-notice"


def test_no_capture_and_not_a_policy():
    row = SiteHistory(make_archive(lambda r: cdx_reply([])), None).snapshot("a.in", "S0a", TARGET, [])
    assert row.status == "no_capture"

    def handler(req):
        if "cdx" in req.url.path:
            return cdx_reply([["20230701000000", "https://a.in/privacy", "text/html"]])
        return httpx.Response(200, text="<html><body>Page not found</body></html>")

    row = SiteHistory(make_archive(handler), None).snapshot("a.in", "S0a", TARGET, ["https://a.in/privacy"])
    assert row.status == "not_a_policy"


def test_retries_back_off_then_succeed():
    calls, naps = [], []

    def handler(req):
        calls.append(1)
        return httpx.Response(429 if len(calls) < 3 else 200, text="ok")

    arch = Archive(client=httpx.Client(transport=httpx.MockTransport(handler)), sleep=naps.append, backoff=5)
    assert arch.get("https://web.archive.org/x").status_code == 200
    assert [n for n in naps if n >= 5] == [5, 10]


def test_requests_paced_at_one_per_second():
    now = [0.0]
    naps = []

    def sleep(s):
        naps.append(s)
        now[0] += s

    arch = Archive(client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))), clock=lambda: now[0], sleep=sleep)
    for _ in range(3):
        arch.get("https://web.archive.org/x")
    assert naps == [1.0, 1.0]


def test_helpers():
    assert days_between("20230801000000", TARGET) == 17
    assert url_variants("https://a.in/p/") == ["https://a.in/p/", "https://a.in/p"]
    assert url_variants("https://a.in/") == ["https://a.in/"]


def test_coverage_table(tmp_path):
    m = wayback.WaybackManifest(tmp_path / "m.csv")
    for d, a, b in [("a.in", "ok", "ok"), ("b.in", "ok", "no_capture")]:
        m.write(wayback.WaybackRow(d, "S0a", "2023-07-15", a))
        m.write(wayback.WaybackRow(d, "S0b", "2025-10-15", b))
    text = coverage(tmp_path / "m.csv", {"a.in": ("government", "Government"), "b.in": ("nifty500", "Financial services")})
    assert "| **All** | **2** | **2 (100%)** | **1 (50%)** | **1 (50%)** |" in text


def test_retry_errors_drops_only_failed_rows(tmp_path):
    m = wayback.WaybackManifest(tmp_path / "m.csv")
    m.write(wayback.WaybackRow("a.in", "S0a", "2023-07-15", "archive_error"))
    m.write(wayback.WaybackRow("b.in", "S0a", "2023-07-15", "no_capture"))
    assert m.drop_errors() == 1
    assert m.done() == {("b.in", "S0a")}


def test_lone_surrogate_in_archived_home_does_not_crash():
    def handler(req):
        if "cdx" in req.url.path:
            u = req.url.params["url"]
            if u in ("a.in", "a.in/"):
                return cdx_reply([["20230710000000", "http://a.in/", "text/html"]])
            return cdx_reply([])
        return httpx.Response(200, content=b"<html><body>+2Fw- hello</body></html>",
                              headers={"content-type": "text/html; charset=utf-7"})

    row = SiteHistory(make_archive(handler), None).snapshot("a.in", "S0a", TARGET, [])
    assert row.status == "no_capture"


def test_malformed_link_in_archived_home_falls_through():
    def handler(req):
        if "cdx" in req.url.path:
            u = req.url.params["url"]
            if u in ("a.in", "a.in/"):
                return cdx_reply([["20230710000000", "http://a.in/", "text/html"]])
            return cdx_reply([])
        return httpx.Response(200, text='<html><body><a href="http://[home]/privacy">Privacy Policy</a></body></html>')

    row = SiteHistory(make_archive(handler), None).snapshot("a.in", "S0a", TARGET, [])
    assert row.status == "no_capture"
