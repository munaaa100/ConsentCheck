from conftest import read

from consentcheck.discover import common_policy_urls, discover


def test_finds_policy_in_footer_and_prefers_it_over_cookies():
    d = discover(read("home.html"), "https://acme.example/")
    assert d.best("policy").url == "https://acme.example/legal/privacy-policy"
    assert "anchor text" in d.best("policy").reasons and "footer" in d.best("policy").reasons
    assert all("cookies" not in l.url for l in d.links["policy"])


def test_finds_grievance_contact_and_terms():
    d = discover(read("home.html"), "https://acme.example/")
    assert d.best("contact").url.endswith("/grievance")
    assert d.best("terms").url.endswith("/terms-of-use")


def test_site_signals():
    sig = discover(read("home.html"), "https://acme.example/").site_signals
    assert sig["policy_link"].endswith("/legal/privacy-policy")
    assert sig["grievance_link"].endswith("/grievance")
    assert sig["indian_language_hreflang"] == ["hi"]
    assert "हिन्दी" in sig["indian_language_switchers"]
    assert sig["do_not_sell_link"].endswith("/optout")


def test_hindi_anchor_text():
    html = '<footer><a href="/p1">गोपनीयता नीति</a><a href="/s1">शिकायत</a></footer>'
    d = discover(html, "https://example.in/")
    assert d.best("policy").url == "https://example.in/p1"
    assert d.best("contact").url == "https://example.in/s1"


def test_url_pattern_alone_is_enough():
    d = discover('<a href="/privacy">Our approach</a>', "https://example.in/")
    assert d.best("policy").reasons[0] == "URL pattern"


def test_ignores_mailto_and_fragments_and_empty_page():
    d = discover('<a href="mailto:privacy@x.in">Privacy Policy</a><a href="#privacy">Privacy Policy</a>', "https://x.in/")
    assert d.best("policy") is None
    assert discover("<html></html>", "https://x.in/").site_signals["policy_link"] is None


def test_common_paths():
    assert common_policy_urls("https://x.in/a/b")[0] == "https://x.in/privacy-policy"
