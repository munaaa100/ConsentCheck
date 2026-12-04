import csv
import gzip

import pytest

from consentcheck.crawl import MANIFEST_FIELDS, ManifestWriter, Store, SiteCrawl, crawl_sites, normalise_domain, read_manifest
from consentcheck.discover import discover, is_policy_text, looks_like_js_shell
from consentcheck.fetch import Fetcher

POLICY = "<html><head><title>Privacy Policy</title></head><body><main><h1>Privacy Policy</h1>" + "".join(
    f"<p>We collect personal data such as your name and phone number for purpose {i}, and we keep it only as long as needed.</p>"
    for i in range(20)
) + "</main></body></html>"


def home(links):
    anchors = "".join(f'<a href="{h}">{t}</a>' for h, t in links)
    return f"<html><body><main><h1>Acme</h1></main><footer>{anchors}</footer></body></html>"


def crawl(site, store_dir=None, kinds=("policy", "notice", "contact"), start=None, renderer=None):
    with Fetcher(min_interval=0) as f:
        return SiteCrawl("acme.test", f, Store(store_dir) if store_dir else None, renderer, kinds).run(start or [site.base + "/"])


def test_policy_found_stored_and_hashed(site, tmp_path):
    site.add("/", home([("/legal/privacy-policy", "Privacy Policy"), ("/grievance", "Grievance Officer")]))
    site.add("/legal/privacy-policy", POLICY)
    site.add("/grievance", "<main><p>" + "Write to our grievance officer at the address below. " * 8 + "</p></main>")
    rows = crawl(site, tmp_path)
    by = {r.kind: r for r in rows}
    assert by["policy"].status == "ok" and by["policy"].found_by == "same-site link" and by["policy"].method == "static"
    assert by["contact"].status == "ok"
    text = (tmp_path / "acme.test" / f"policy-{by['policy'].sha256[:10]}.txt").read_text(encoding="utf-8")
    from consentcheck.extract import sha256_text
    assert sha256_text(text) == by["policy"].sha256 and by["policy"].language == "en"
    with gzip.open(tmp_path / "acme.test" / f"policy-{by['policy'].sha256[:10]}.html.gz", "rt", encoding="utf-8") as fh:
        assert "Privacy Policy" in fh.read()


def test_government_style_website_policies_link(site):
    site.add("/", home([("/simple-page/website-policies", "Website Policies"), ("/simple-page/terms-conditions", "Terms & Conditions")]))
    site.add("/simple-page/website-policies", POLICY)
    assert {r.kind: r.status for r in crawl(site, kinds=("policy",))} == {"policy": "ok"}


def test_robots_disallow_stops_without_probing_other_paths(site):
    site.add("/robots.txt", "User-agent: *\nDisallow: /legal\n", ctype="text/plain")
    site.add("/", home([("/legal/privacy-policy", "Privacy Policy")]))
    site.add("/privacy", POLICY)
    rows = crawl(site)
    assert [(r.kind, r.status) for r in rows] == [("policy", "robots_disallowed")]
    assert "/legal/privacy-policy" not in [p for p, _ in site.hits] and "/privacy" not in [p for p, _ in site.hits]


def test_bot_wall_on_home_is_logged_and_nothing_else_requested(site):
    site.add("/", "<html>Access denied</html>", status=403)
    rows = crawl(site)
    assert [(r.kind, r.status) for r in rows] == [("home", "blocked")]
    assert {p for p, _ in site.hits} <= {"/robots.txt", "/"}


def test_blocked_policy_page_does_not_trigger_probing(site):
    site.add("/", home([("/privacy-policy-x", "Privacy Policy")]))
    site.add("/privacy-policy-x", "denied", status=403)
    site.add("/privacy", POLICY)
    rows = crawl(site, kinds=("policy",))
    assert rows[-1].status == "blocked"
    assert "/privacy" not in [p for p, _ in site.hits]


def test_common_path_used_when_no_link_and_soft_404_rejected(site):
    site.add("/", home([("/about", "About")]))
    site.add("/privacy-policy", "<html><body><main><h1>Search results</h1>" + "<p>Buy products at best price.</p>" * 60 + "</main></body></html>")
    site.add("/privacy", POLICY)
    rows = crawl(site, kinds=("policy",))
    assert rows[-1].status == "ok" and rows[-1].found_by == "common path" and rows[-1].url.endswith("/privacy")


def test_no_policy_anywhere(site):
    site.add("/", home([("/about", "About")]))
    rows = crawl(site, kinds=("policy",))
    assert [(r.kind, r.status) for r in rows] == [("policy", "no_policy_found")]


def test_second_name_tried_when_first_unreachable(site):
    site.add("/", home([("/privacy", "Privacy Policy")]))
    site.add("/privacy", POLICY)
    rows = crawl(site, kinds=("policy",), start=["http://127.0.0.1:9/", site.base + "/"])
    assert rows[-1].status == "ok"


def test_unreachable_and_http_error_statuses(site):
    rows = crawl(site, start=["http://127.0.0.1:9/"])
    assert (rows[0].kind, rows[0].status) == ("home", "unreachable")


def test_javascript_shell_is_flagged(site):
    shell = "<html><body><div id=app></div>" + "<script src=a.js></script>" * 4 + "</body></html>"
    site.add("/", home([("/privacy", "Privacy Policy")]))
    site.add("/privacy", shell)
    rows = crawl(site, kinds=("policy",))
    assert rows[-1].status == "needs_js" and rows[-1].chars < 400


def test_off_site_policy_accepted_only_when_not_third_party():
    own = discover('<footer><a href="https://group.example.org/privacy-policy">Privacy Policy</a></footer>', "https://acme.in/")
    assert own.best_own("policy").url.startswith("https://group.example.org")
    third = discover('<footer><a href="https://www.akamai.com/legal/privacy-statement">Privacy Statement</a></footer>', "https://acme.in/")
    assert third.best("policy") is not None and third.best_own("policy") is None


def test_is_policy_text_and_shell_helpers():
    assert not is_policy_text("Privacy " * 5)
    assert is_policy_text("We collect personal data and respect privacy. " * 40)
    assert not is_policy_text("Best price for everything. " * 100)
    kannada = "ಸಾಮಾನ್ಯ ನಿಯಮಾನುಸಾರ ಸಂದರ್ಶಕರು " * 40
    assert is_policy_text(kannada, "policy", "kn") and not is_policy_text(kannada[:200], "policy", "kn")
    assert is_policy_text("यह वेबसाइट आपसे कोई निजी सूचना नहीं लेती और आपकी व्यक्तिगत जानकारी सुरक्षित रखती है। " * 20, "policy", "hi")
    assert looks_like_js_shell("<script></script>" * 3, 10) and not looks_like_js_shell("<p>x</p>", 10)


def test_manifest_fields_resume_and_normalisation(site, tmp_path):
    assert MANIFEST_FIELDS[:7] == ["domain", "url", "kind", "fetched_at", "status", "sha256", "language"]
    assert normalise_domain("https://www.Example.IN/path?x=1") == "example.in"
    assert normalise_domain("example.in:8080") == "example.in"
    path = tmp_path / "m.csv"
    w = ManifestWriter(path)
    rows = crawl(site, start=["http://127.0.0.1:9/"])
    w.write(rows)
    assert w.done_domains() == {"acme.test"}
    assert read_manifest(path)[0]["status"] == "unreachable"
    with path.open(newline="") as fh:
        assert next(csv.reader(fh)) == MANIFEST_FIELDS


def test_crawl_sites_skips_finished_domains(tmp_path):
    m = tmp_path / "m.csv"
    ManifestWriter(m).write(crawl_stub())
    counts = crawl_sites(["done.test"], m, None, workers=1, resume=True)
    assert counts == {}


def crawl_stub():
    from consentcheck.crawl import ManifestRow
    return [ManifestRow("done.test", "", "home", "2026-12-04T00:00:00Z", "unreachable")]


def test_renderer_reads_script_built_page(site):
    pytest.importorskip("playwright")
    from consentcheck.fetch import Renderer
    body = "".join(f"<p>We collect personal data for purpose {i} and protect your privacy.</p>" for i in range(30))
    site.add("/", home([("/privacy", "Privacy Policy")]))
    site.add("/privacy", "<html><body><div id=app></div><script>document.getElementById('app').innerHTML = %r;</script>"
             "<script>1</script><script>2</script></body></html>" % body)
    with Fetcher(min_interval=0) as f, Renderer() as r:
        try:
            rows = SiteCrawl("acme.test", f, None, r, ("policy",)).run([site.base + "/"])
        except Exception as err:  # no browser on this machine
            pytest.skip(f"no browser: {err}")
    if rows[-1].status == "unreachable":
        pytest.skip("no browser available")
    assert rows[-1].status == "ok" and rows[-1].method == "rendered"


def make_pdf(lines):
    """A one-page PDF with the given lines of text, built by hand so the test needs no PDF library to write it."""
    stream = "BT /F1 10 Tf 12 780 Td 12 TL " + " ".join(f"({l}) Tj T*" for l in lines) + " ET"
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


def test_pdf_policy_is_read_and_stored(site, tmp_path):
    lines = [f"We collect personal data for purpose {i}. Your privacy matters to us and we keep it safe." for i in range(25)]
    site.add("/", home([("/docs/privacy.pdf", "Privacy Policy")]))
    site.add("/docs/privacy.pdf", make_pdf(lines).decode("latin-1"), ctype="application/pdf")
    rows = crawl(site, tmp_path, kinds=("policy",))
    assert rows[-1].status == "ok" and rows[-1].method == "pdf" and rows[-1].language == "en"
    assert (tmp_path / "acme.test" / f"policy-{rows[-1].sha256[:10]}.pdf").exists()
