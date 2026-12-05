from conftest import read

from consentcheck.aggregate import combine, label_document, label_item
from consentcheck.checklist import Item, load_checklist
from consentcheck.extract import extract_html, make_document
from consentcheck.rules import match_group, normalise
from consentcheck.segment import segment
from consentcheck.types import ItemLabel

CL = load_checklist()


def run(name):
    ext = extract_html(read(name))
    doc = make_document("acme.example", "https://acme.example/p", "policy", ext)
    segs = segment(doc.doc_id, doc.text, ext.headings)
    labels = {l.item_id: l for l in label_document(CL, doc, segs)}
    return doc, segs, labels


def test_english_policy_labels():
    _, segs, labels = run("policy.html")
    v = {k: l.value for k, l in labels.items()}
    assert v["D01"] == "present"
    assert v["D02"] == "present"
    assert v["D04"] == "present"
    assert v["D05"] == "present"
    assert v["D07"] == "present"
    assert v["D09"] == "present"
    assert v["D03"] == "present"
    assert v["D11"] == "partial"  # children mentioned, no parental consent
    assert v["D12"] == "present"
    assert v["D06"] == "absent" and v["D13"] == "absent" and v["D08"] == "absent"
    assert v["D10"] == "absent"  # no language choice offered
    assert v["F1"] == v["F2"] == "unknown"  # beyond M0


def test_evidence_points_at_matching_sentences():
    _, segs, labels = run("policy.html")
    by_id = {s.seg_id: s for s in segs}
    texts = [by_id[i].text for i in labels["D07"].evidence]
    assert any("Grievance Officer" in t for t in texts)
    assert any("within 30 days" in t for t in texts)
    assert labels["D06"].evidence == []
    assert all(l.source == "M0" for l in labels.values())


def test_partial_when_second_group_missing():
    ext = extract_html(read("policy.html"))
    text = "You have the right to access your data. We hope you enjoy the shop and come back soon."
    doc = make_document("a.example", "u", "policy", ext)
    doc.text = text
    segs = segment(doc.doc_id, text, [])
    item = next(i for i in CL.items if i.id == "D05")
    assert label_item(item, doc, segs).value == "partial"


def test_window_limits_how_far_the_second_group_may_be():
    item = next(i for i in CL.items if i.id == "D04")
    filler = " ".join(f"Sentence number {n} is only filler text here." for n in range(10))
    text = "You may withdraw your consent whenever you like. " + filler + " Email us at help@a.example."
    doc = make_document("a.example", "u", "policy", extract_html(read("policy.html")))
    doc.text = text
    segs = segment(doc.doc_id, text, [])
    assert label_item(item, doc, segs).value == "partial"
    near = "You may withdraw your consent whenever you like. Email us at help@a.example."
    segs2 = segment(doc.doc_id, near, [])
    assert label_item(item, doc, segs2).value == "present"


def test_sparse_policy_has_only_a_weak_contact_hint():
    _, _, labels = run("policy_sparse.html")
    # "Questions about this page" is a contact anchor with no address, so partial
    assert {k: l.value for k, l in labels.items() if l.value != "absent"} == {"D09": "partial", "F1": "unknown", "F2": "unknown"}


def test_hindi_phrases():
    doc, _, labels = run("policy_hi.html")
    assert doc.language == "hi"
    assert labels["D07"].value == "present"
    assert labels["D05"].value == "present"


def test_language_rule_looks_at_the_document_language():
    doc = make_document("a.example", "u", "policy", extract_html(read("policy_sparse.html")))
    item = Item("D10", "DPDP", "x", "disclosure", "", None, [], ["notice"], {"gdpr": [], "ccpa": []}, "language", languages=["en", "hi"])
    doc.language = "und"
    assert label_item(item, doc, []).value == "absent"
    doc.language = "hi"
    assert label_item(item, doc, []).value == "present"


def test_new_items_have_their_own_phrases():
    doc = make_document("a.example", "u", "policy", extract_html(read("policy.html")))
    cases = {
        "D14": "Existing users will receive a notice about the consent they gave earlier, with a link to withdraw it.",
        "D15": "We do not show targeted advertising to children under 18.",
        "D16": "Tell us your registered email address so that we can verify your identity.",
        "X1": "This policy follows the Digital Personal Data Protection Act, 2023.",
        "X3": "Last updated: 2 June 2027",
    }
    for iid, text in cases.items():
        item = next(i for i in CL.items if i.id == iid)
        assert label_item(item, doc, segment(doc.doc_id, text, [])).value == "present", iid


def test_manual_items_are_unknown_and_never_beat_a_real_label():
    doc, segs, labels = run("policy.html")
    assert labels["F1"].value == "unknown" and labels["F1"].evidence == []
    best = combine({"a": [labels["F1"]], "b": [ItemLabel(doc.doc_id, "F1", "absent", [], "M0")]})
    assert best["F1"].value == "absent"


def test_word_boundaries_and_normalisation():
    item = next(i for i in CL.items if i.id == "D06")
    ext = extract_html(read("policy.html"))
    doc = make_document("a.example", "u", "policy", ext)
    for text, expected in [("The nominee list is public.", "present"), ("Denominee is not a word we use.", "absent")]:
        segs = segment(doc.doc_id, text, [])
        assert label_item(item, doc, segs).value == expected
    assert normalise("It’s  A—B") == "it's a-b"
    d13 = next(i for i in CL.items if i.id == "D13").groups[0]
    segs = segment("d", "Use a Consent  Manager of your choice.", [])
    assert match_group(d13, segs) == [0]


def test_combine_takes_best_label():
    doc, segs, labels = run("policy.html")
    _, _, sparse = run("policy_sparse.html")
    best = combine({"a": list(sparse.values()), "b": list(labels.values())})
    assert best["D07"].value == "present" and best["D07"].doc_id == doc.doc_id
