from conftest import read

from consentcheck.extract import detect_language, extract_html, make_document
from consentcheck.segment import segment, split_sentences


def test_extract_keeps_main_text_and_headings():
    ext = extract_html(read("policy.html"))
    assert "We collect your name" in ext.text
    assert "Home" not in ext.text.split("\n")[0]
    heads = [ext.text[s:e] for s, e, _ in ext.headings]
    assert "Information we collect" in heads and "Grievance Officer" in heads
    assert ext.language == "en"
    assert ext.title.startswith("Privacy Policy")


def test_extract_hindi_language():
    ext = extract_html(read("policy_hi.html"))
    assert ext.language == "hi"
    assert "शिकायत अधिकारी" in ext.text


def test_language_detection_unknown_for_short_or_odd_text():
    assert detect_language("") == "und"
    assert detect_language("12345 67890") == "und"
    assert detect_language("Zxqv wvut") == "und"


def test_document_id_and_hash_are_stable():
    ext = extract_html(read("policy.html"))
    a = make_document("acme.example", "https://acme.example/p", "policy", ext)
    b = make_document("acme.example", "https://acme.example/p", "policy", ext)
    assert a.sha256 == b.sha256 and a.doc_id == b.doc_id
    assert a.doc_id.startswith("acme.example-policy-")


def test_segment_offsets_match_text_exactly():
    for name in ("policy.html", "policy_hi.html", "policy_sparse.html"):
        ext = extract_html(read(name))
        segs = segment("d", ext.text, ext.headings)
        assert segs
        for s in segs:
            assert ext.text[s.start : s.end] == s.text
            assert s.text == s.text.strip()
        assert [s.start for s in segs] == sorted(s.start for s in segs)


def test_segments_carry_heading_path():
    ext = extract_html(read("policy.html"))
    segs = segment("d", ext.text, ext.headings)
    rights = [s for s in segs if "right to access" in s.text.lower()]
    assert rights and rights[0].heading_path == ["Privacy Policy", "Your rights"]
    assert all(s.text not in ("Your rights", "Retention") for s in segs)


def test_abbreviations_do_not_split():
    spans = split_sentences("Acme Pvt. Ltd. is in Delhi, e.g. near the fort. It has an office. Second one!")
    texts = ["Acme Pvt. Ltd. is in Delhi, e.g. near the fort.", "It has an office.", "Second one!"]
    text = "Acme Pvt. Ltd. is in Delhi, e.g. near the fort. It has an office. Second one!"
    assert [text[s:e] for s, e in spans] == texts


def test_hindi_danda_splits():
    text = "यह पहला वाक्य है। यह दूसरा वाक्य है।"
    assert [text[s:e] for s, e in split_sentences(text)] == ["यह पहला वाक्य है।", "यह दूसरा वाक्य है।"]


def test_inferred_headings_when_structure_unknown():
    text = "Your rights\nYou can ask for a copy of your data. You can ask us to correct it."
    segs = segment("d", text)
    assert [s.heading_path for s in segs] == [["Your rights"], ["Your rights"]]
    assert segs[0].text.startswith("You can ask")
