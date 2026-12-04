import pytest
from conftest import read

from consentcheck import USER_AGENT
from consentcheck.fetch import Fetcher, looks_like_bot_wall


def test_fetch_ok_uses_generic_user_agent(site):
    site.add("/robots.txt", "User-agent: *\nDisallow: /private\n", ctype="text/plain")
    site.add("/p", read("policy.html"))
    with Fetcher(min_interval=0) as f:
        res = f.fetch(site.base + "/p")
    assert res.ok and "Privacy Policy" in res.html
    assert {ua for _, ua in site.hits} == {USER_AGENT}
    assert USER_AGENT == "consentcheck-research/0.1"


def test_robots_disallow_is_respected_and_page_never_requested(site):
    site.add("/robots.txt", "User-agent: *\nDisallow: /private\n", ctype="text/plain")
    site.add("/private/policy", read("policy.html"))
    with Fetcher(min_interval=0) as f:
        res = f.fetch(site.base + "/private/policy")
    assert res.outcome == "robots_disallowed"
    assert "/private/policy" not in [p for p, _ in site.hits]


def test_robots_specific_to_our_agent(site):
    site.add("/robots.txt", "User-agent: consentcheck-research\nDisallow: /\n", ctype="text/plain")
    site.add("/p", read("policy.html"))
    with Fetcher(min_interval=0) as f:
        assert f.fetch(site.base + "/p").outcome == "robots_disallowed"


def test_missing_robots_means_allowed(site):
    site.add("/p", read("policy.html"))
    with Fetcher(min_interval=0) as f:
        assert f.fetch(site.base + "/p").ok


def test_robots_403_or_500_is_not_treated_as_permission(site):
    site.add("/robots.txt", "no", status=403, ctype="text/plain")
    site.add("/p", read("policy.html"))
    with Fetcher(min_interval=0) as f:
        res = f.fetch(site.base + "/p")
    assert res.outcome == "blocked" and "/p" not in [p for p, _ in site.hits]
    site.add("/robots.txt", "no", status=503, ctype="text/plain")
    with Fetcher(min_interval=0) as f:
        assert f.fetch(site.base + "/p").outcome == "blocked"


def test_robots_fetched_once_per_origin(site):
    site.add("/p", "<html><body>x</body></html>")
    site.add("/q", "<html><body>y</body></html>")
    with Fetcher(min_interval=0) as f:
        f.fetch(site.base + "/p")
        f.fetch(site.base + "/q")
    assert [p for p, _ in site.hits].count("/robots.txt") == 1


def test_challenge_page_is_reported_blocked_not_retried(site):
    site.add("/p", read("challenge.html"), status=403)
    with Fetcher(min_interval=0) as f:
        res = f.fetch(site.base + "/p")
        assert res.outcome == "blocked" and f.blocked == [site.base + "/p"]
    assert [p for p, _ in site.hits].count("/p") == 1


def test_challenge_header_on_503_is_blocked(site):
    site.add("/p", "wait", status=503, headers={"cf-mitigated": "challenge"})
    with Fetcher(min_interval=0) as f:
        assert f.fetch(site.base + "/p").outcome == "blocked"


def test_normal_404_is_an_error_not_blocked(site):
    with Fetcher(min_interval=0) as f:
        res = f.fetch(site.base + "/missing")
    assert res.outcome == "error" and res.status_code == 404


def test_bot_wall_heuristic():
    import httpx

    assert looks_like_bot_wall(200, httpx.Headers(), read("challenge.html"))
    assert not looks_like_bot_wall(200, httpx.Headers(), read("policy.html"))


def test_redirects_are_followed_and_checked(site):
    site.add("/old", "", status=301, headers={"Location": "/new"})
    site.add("/new", read("policy.html"))
    with Fetcher(min_interval=0) as f:
        res = f.fetch(site.base + "/old")
    assert res.ok and res.final_url.endswith("/new")


def test_redirect_loop_gives_up(site):
    site.add("/a", "", status=302, headers={"Location": "/b"})
    site.add("/b", "", status=302, headers={"Location": "/a"})
    with Fetcher(min_interval=0) as f:
        assert f.fetch(site.base + "/a").reason == "too many redirects"


def test_pdf_is_returned_as_bytes_and_other_types_are_unsupported(site):
    site.add("/doc", "%PDF-1.4", ctype="application/pdf")
    site.add("/img", "x", ctype="image/png")
    with Fetcher(min_interval=0) as f:
        res = f.fetch(site.base + "/doc")
        assert res.ok and res.pdf.startswith(b"%PDF") and res.html == ""
        assert "unsupported content type" in f.fetch(site.base + "/img").reason


def test_connection_error_is_reported():
    with Fetcher(min_interval=0, timeout=1) as f:
        res = f.fetch("http://127.0.0.1:9/x")
    assert res.outcome in ("error", "blocked")


def test_rate_limit_waits_at_least_one_second_per_host(site):
    site.add("/p", "<html><body>x</body></html>")
    now = [0.0]
    slept = []

    def sleep(s):
        slept.append(s)
        now[0] += s

    with Fetcher(min_interval=1.0, clock=lambda: now[0], sleep=sleep) as f:
        f.fetch(site.base + "/p")  # robots.txt then /p
        f.fetch(site.base + "/p")
    requests = len(site.hits)
    assert requests == 3
    assert len(slept) == requests - 1
    assert all(abs(s - 1.0) < 1e-9 for s in slept)


def test_default_interval_is_one_second():
    with Fetcher() as f:
        assert f.min_interval == 1.0


def test_unsupported_scheme():
    with Fetcher(min_interval=0) as f:
        assert f.fetch("ftp://example.in/x").outcome == "error"


def test_robots_redirect_is_followed(site):
    site.add("/robots.txt", "", status=301, headers={"Location": "/r2.txt"})
    site.add("/r2.txt", "User-agent: *\nDisallow: /p\n", ctype="text/plain")
    site.add("/p", read("policy.html"))
    with Fetcher(min_interval=0) as f:
        assert f.fetch(site.base + "/p").outcome == "robots_disallowed"


def test_unreachable_host_is_an_error_not_a_block():
    with Fetcher(min_interval=0, timeout=3) as f:
        res = f.fetch("http://127.0.0.1:9/")
    assert res.outcome == "error" and "unreachable" in res.reason and f.blocked == []


def test_tls_verification_stays_on():
    import ssl

    from consentcheck.fetch import _tls_context

    ctx = _tls_context()
    assert ctx is True or ctx.verify_mode == ssl.CERT_REQUIRED
