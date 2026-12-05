import csv
import gzip
import hashlib
from pathlib import Path

from annotate_support import PAGE, POLICY_ID, build_text, env  # noqa: F401
from consentcheck.annotate.library import DocLibrary
from consentcheck.extract import extract_html
from consentcheck.segment import segment

HTML = """<html><body><main><h1>Privacy Policy</h1><h2>What we collect</h2>
<p>We collect your name and email address. We use them to send order updates.</p>
<h2>Your rights</h2><p>You can ask us to correct or delete your data. Write to grievance@acme.example to do so.</p>
</main></body></html>"""


def crawl_layout(root: Path, html: str, text_override: str | None = None):
    extracted = extract_html(html)
    text = text_override if text_override is not None else extracted.text
    digest = hashlib.sha256(extracted.text.encode("utf-8")).hexdigest()
    folder = root / "data" / "acme.example"
    folder.mkdir(parents=True)
    (folder / f"policy-{digest[:10]}.txt").write_text(text, encoding="utf-8")
    with gzip.open(folder / f"policy-{digest[:10]}.html.gz", "wt", encoding="utf-8") as fh:
        fh.write(html)
    manifest = root / "manifest.csv"
    with manifest.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["domain", "url", "kind", "fetched_at", "status", "sha256", "language", "final_url"])
        w.writerow(["acme.example", "https://acme.example/privacy", "policy", "2026-12-04T13:00:00Z", "ok", digest, "en", "https://www.acme.example/privacy"])
        w.writerow(["acme.example", "https://acme.example/", "home", "2026-12-04T13:00:00Z", "ok", "", "en", ""])
        w.writerow(["other.example", "", "policy", "2026-12-04T13:00:00Z", "blocked", "", "", ""])
    return manifest, root / "data", extracted, digest


def test_pilot_layout_segments_like_the_segmenter(env):
    loaded = env.library.load(POLICY_ID)
    text, headings = build_text(PAGE)
    assert loaded.text == text and loaded.headings_known
    assert [(s.start, s.end) for s in loaded.segments] == [(s.start, s.end) for s in segment("x", text, [tuple(h) for h in headings])]
    assert env.library.domains() == ["acme.example"]


def test_crawl_layout_uses_the_stored_page_for_headings(tmp_path):
    manifest, data, extracted, digest = crawl_layout(tmp_path, HTML)
    lib = DocLibrary.open(manifest, data)
    assert [d.doc_id for d in lib.list()] == [f"acme.example-policy-{digest[:10]}"]
    loaded = lib.load(lib.list()[0].doc_id)
    assert loaded.headings_known and loaded.meta.url == "https://www.acme.example/privacy"
    assert [(s.start, s.end) for s in loaded.segments] == [(s.start, s.end) for s in segment("x", extracted.text, extracted.headings)]
    assert loaded.segments[0].heading_path == ["Privacy Policy", "What we collect"]


def test_headings_are_marked_as_guessed_when_the_page_no_longer_matches(tmp_path):
    manifest, data, extracted, digest = crawl_layout(tmp_path, HTML, text_override="Some other text.\nIt has two lines.")
    lib = DocLibrary.open(manifest, data)
    assert lib.load(lib.list()[0].doc_id).headings_known is False


def test_rows_without_text_are_left_out(env, tmp_path):
    manifest, data, *_ = crawl_layout(tmp_path / "x", HTML)
    for p in (data / "acme.example").glob("*.txt"):
        p.unlink()
    assert DocLibrary.open(manifest, data).list() == []
