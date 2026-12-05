import csv
import json
from pathlib import Path

import pytest
import yaml

from consentcheck.convert import c3pa, mapp, opp115, report
from consentcheck.convert.__main__ import main as convert_main
from consentcheck.convert.schema import load_crosswalk, read_jsonl


def write_csv(path: Path, header, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        if header:
            w.writerow(header)
        w.writerows(rows)


# ---------- C3PA ----------

PAGE = (
    "<html><body><h1>Privacy notice</h1>"
    "<p>This notice was last updated on 1 March 2024. We collect your name and email address when you register.</p>"
    "<p>You may ask us to delete your account at any time. Our offices are open on weekdays from nine to five.</p>"
    "<p>Cookies help the site remember what is in your basket, and we also keep simple server logs for security.</p>"
    "</body></html>"
)


def make_c3pa(root: Path, with_page=False):
    rows = [
        ["ra1", "This notice was last updated on 1 March 2024.", "Updated Privacy Policy"],
        ["ra2", "This notice was last updated on 1 March 2024.", "Updated Privacy Policy"],
        ["ra1", "We collect your name and email address when you register.", "Categories of Personal Information Collected"],
        ["ra1", "We collect your name and email address when you register.", "Categories of Personal Information Collected"],
        ["ra2", "You may ask us to delete your account at any time. Write to us by post.", "Description of Right to Delete"],
        ["ra1", "We never sell personal   information.", "Categories of Personal Information Sold"],
        ["ra1", "Thank you for reading this far.", "Others"],
    ]
    write_csv(root / "Annotations" / "DB" / "1.csv", ["RANumb", "Text", "Label"], rows)
    (root / "Annotations" / "WS").mkdir(parents=True)
    if with_page:
        (root / "Htmls" / "DB").mkdir(parents=True)
        (root / "Htmls" / "DB" / "1.html").write_text(PAGE, encoding="utf-8")


def by_text(units):
    return {u["text"]: u for u in units}


def test_c3pa_maps_labels_through_the_crosswalk(tmp_path):
    make_c3pa(tmp_path / "repo")
    out = tmp_path / "out"
    m = c3pa.convert(tmp_path / "repo", out)
    units = by_text(read_jsonl(out / "c3pa.jsonl"))
    assert m["counts"]["documents"] == 1
    assert m["counts"]["source_label_counts"]["Categories of Personal Information Collected"] == 1  # duplicate dropped

    updated = units["This notice was last updated on 1 March 2024."]
    assert set(updated["items"]) == {"C01", "X3"}
    assert updated["items"]["X3"]["relation"] == "equivalent"
    assert updated["items"]["X3"]["votes"] == 2 and updated["annotators"] == 2

    collected = units["We collect your name and email address when you register."]
    assert collected["items"]["C04"]["relation"] == "equivalent"
    assert collected["items"]["D01"] == {"relation": "related", "source_labels": ["L4"], "votes": 1, "detail": None}

    delete = units["You may ask us to delete your account at any time."]
    assert delete["items"]["D05"]["relation"] == "partial" and delete["items"]["C05"]["votes"] == 1
    assert "Write to us by post." in units  # spans are split into sentences


def test_c3pa_labels_without_a_dpdp_item_keep_only_the_california_item(tmp_path):
    make_c3pa(tmp_path / "repo")
    units = by_text(read_jsonl(_convert(tmp_path, c3pa)))
    sold = units["We never sell personal information."]  # whitespace normalised
    assert list(sold["items"]) == ["C02"]


def test_c3pa_others_stays_unmapped(tmp_path):
    make_c3pa(tmp_path / "repo")
    thanks = by_text(read_jsonl(_convert(tmp_path, c3pa)))["Thank you for reading this far."]
    assert thanks["items"] == {} and thanks["unmapped"] == ["Others"] and thanks["labelled"]


def test_c3pa_rejects_a_label_the_crosswalk_does_not_know(tmp_path):
    make_c3pa(tmp_path / "repo")
    write_csv(tmp_path / "repo" / "Annotations" / "WS" / "2.csv", ["RANumb", "Text", "Label"],
              [["ra1", "Some new kind of disclosure here.", "Description of Right to Port Data"]])
    with pytest.raises(ValueError, match="Port Data"):
        c3pa.convert(tmp_path / "repo", tmp_path / "out")


def test_c3pa_weak_negatives_skip_covered_sentences(tmp_path):
    make_c3pa(tmp_path / "repo", with_page=True)
    out = tmp_path / "out"
    m = c3pa.convert(tmp_path / "repo", out, with_html=True)
    units = list(read_jsonl(out / "c3pa.jsonl"))
    negatives = [u["text"] for u in units if not u["labelled"]]
    assert any("server logs" in t for t in negatives)
    assert any("offices are open" in t for t in negatives)
    assert not any("last updated" in t or "name and email" in t or "delete your account" in t for t in negatives)
    assert m["counts"]["negatives"] == len(negatives)
    assert 0 < m["span_sentences_found_in_page_share"] <= 1


def _convert(tmp_path, module):
    out = tmp_path / "out"
    module.convert(tmp_path / "repo", out)
    return out / "c3pa.jsonl"


# ---------- OPP-115 ----------

def practice(**attrs):
    return json.dumps({k: {"selectedText": "x", "startIndexInSegment": 0, "endIndexInSegment": 1, "value": v} for k, v in attrs.items()})


def make_opp(raw: Path):
    root = raw / "OPP-115"
    segments = [
        "Privacy Policy <br> <br> We collect your name and phone number.",
        "We use it only to deliver your order &amp; to send invoices.",
        "You can delete your account from the settings page.",
        "We do not collect anything from children&#39;s accounts.",
        "You cannot see the data we hold about you.",
        "Contact privacy@example.com with any question.",
        "Our servers are protected.",
        "Nothing happens in this segment.",
    ]
    (root / "sanitized_policies").mkdir(parents=True)
    (root / "sanitized_policies" / "7_example.com.html").write_text("|||".join(segments), encoding="utf-8")
    base = ["b", "a1"]
    def row(ann, seg, cat, attrs):
        return [f"id{ann}{seg}{cat[:3]}", "batch", ann, "7", str(seg), cat, attrs, "http://example.com", "2016"]
    rows = [
        row("a1", 0, "First Party Collection/Use", practice(**{"Personal Information Type": "Contact", "Purpose": "Unspecified"})),
        row("a2", 0, "First Party Collection/Use", practice(**{"Personal Information Type": "Generic personal information", "Purpose": "Unspecified"})),
        row("a3", 0, "Other", practice(**{"Other Type": "Introductory/Generic"})),
        row("a1", 1, "First Party Collection/Use", practice(**{"Personal Information Type": "Unspecified", "Purpose": "Basic service/feature"})),
        row("a2", 1, "Third Party Sharing/Collection", practice(**{"Does/Does Not": "Does Not", "Purpose": "Advertising"})),
        row("a1", 2, "User Access, Edit and Deletion", practice(**{"Access Type": "Delete account (full)"})),
        row("a2", 2, "User Access, Edit and Deletion", practice(**{"Access Type": "Delete account (full)"})),
        row("a1", 3, "International and Specific Audiences", practice(**{"Audience Type": "Children"})),
        row("a1", 3, "First Party Collection/Use", practice(**{"Does/Does Not": "Does Not", "Personal Information Type": "Contact", "Purpose": "Marketing"})),
        row("a1", 4, "User Access, Edit and Deletion", practice(**{"Access Type": "None"})),
        row("a1", 5, "Other", practice(**{"Other Type": "Privacy contact information"})),
        row("a1", 6, "Data Security", practice(**{"Security Measure": "Generic"})),
        row("a2", 6, "Data Security", practice(**{"Security Measure": "Generic"})),
        row("a3", 6, "Data Security", practice(**{"Security Measure": "Generic"})),
    ]
    write_csv(root / "annotations" / "7_example.com.csv", None, rows)


def test_opp115_segments_items_and_votes(tmp_path):
    make_opp(tmp_path / "raw")
    out = tmp_path / "out"
    m = opp115.convert(tmp_path / "raw", out)
    units = {u["unit_id"].split("#")[1]: u for u in read_jsonl(out / "opp115.jsonl")}
    assert m["counts"]["documents"] == 1 and len(units) == 8

    s0 = units["0"]
    assert s0["text"] == "Privacy Policy We collect your name and phone number."
    assert s0["items"]["D01"]["votes"] == 2 and s0["items"]["D01"]["detail"] == "generic"  # one annotator was generic
    assert "D02" not in s0["items"]  # purpose unspecified
    assert s0["unmapped"] == ["Other"] and s0["annotators"] == 3 and s0["site"] == "example.com"

    s1 = units["1"]
    assert s1["text"] == "We use it only to deliver your order & to send invoices."
    assert s1["items"]["D02"]["detail"] == "specific" and s1["items"]["D01"]["detail"] == "generic"
    assert s1["unmapped"] == ["Third Party Sharing/Collection"]  # "Does Not" practice maps to nothing

    assert units["2"]["items"]["D05"] == {"relation": "partial", "source_labels": ["opp-access"], "votes": 2, "detail": "specific"}
    assert set(units["3"]["items"]) == {"D11"}  # the negated first-party practice is dropped
    assert units["4"]["items"] == {} and units["4"]["unmapped"] == ["User Access, Edit and Deletion"]
    assert units["5"]["items"]["D09"]["relation"] == "partial"
    assert units["6"]["items"] == {} and units["6"]["unmapped"] == ["Data Security"]
    assert units["7"]["items"] == {} and not units["7"]["labelled"]


# ---------- MAPP ----------

def make_mapp(raw: Path, drop_line=False):
    root = raw / "MAPP_Corpus"
    lines = ["We collect your email address and location.", "Ads are shown based on your usage.", "Hello.", "We share data with partners."]
    if drop_line:
        lines = lines[:3]
    (root / "English_sanitized_policies").mkdir(parents=True)
    (root / "English_sanitized_policies" / "5_com.example.app.txt").write_text("\n\n".join(lines) + "\n", encoding="utf-8")
    header = ["policy id", "segment_id", "category name", "attribute name", "value name", "policy_type", "privacy_policy_link", "MAPP_59"]
    rows = [
        ["5", "1", "['First Party']", "[]", "['Information Type_Contact information', 'Information Type_Location', 'Purpose_Unspecified', 'Choice Type (opt)_Opt-in']", "TRAIN", "u", "True"],
        ["5", "2", "['First Party']", "[]", "['Information Type_Unspecified', 'Purpose_Advertising or marketing']", "TRAIN", "u", "True"],
        ["5", "3", "[]", "[]", "[]", "TRAIN", "u", "True"],
        ["5", "4", "['Third Party']", "[]", "['Third-Party Entity_Unnamed third party', 'Legal Basis for Collection_Consent']", "TEST", "u", "True"],
    ]
    write_csv(root / "English_consolidation" / "5_com.example.app.csv", header, rows)


def test_mapp_joins_text_and_maps_values(tmp_path):
    make_mapp(tmp_path / "raw")
    out = tmp_path / "out"
    m = mapp.convert(tmp_path / "raw", out)
    units = {u["unit_id"].split("#")[1]: u for u in read_jsonl(out / "mapp.jsonl")}
    assert m["counts"] == {"documents": 1, "units": 4, "practice_category_counts": {"First Party": 2, "Third Party": 1}}
    assert units["1"]["text"].startswith("We collect your email")
    assert set(units["1"]["items"]) == {"D01", "D04"} and units["1"]["items"]["D01"]["detail"] == "specific"
    assert units["1"]["items"]["D01"]["votes"] is None and units["1"]["annotators"] is None
    assert set(units["2"]["items"]) == {"D02"}
    assert not units["3"]["labelled"]
    assert units["4"]["items"] == {} and units["4"]["unmapped"] == ["Third Party"] and units["4"]["source_split"] == "TEST"


def test_mapp_refuses_text_that_does_not_line_up(tmp_path):
    make_mapp(tmp_path / "raw", drop_line=True)
    with pytest.raises(ValueError, match="3 text segments but 4 annotated rows"):
        mapp.convert(tmp_path / "raw", tmp_path / "out")


# ---------- report and crosswalk checks ----------

def tiny_checklist(drop_item=None, relation="related"):
    c = load_crosswalk()
    ids = {"X3", "D01", "D04", "D05", "D02", "D09", "D11", "D12", "X2", "D03", "D06"} - {drop_item}
    labels = [
        {"label": spec["label"], "ccpa": spec["ccpa"], "dpdp": spec["dpdp"],
         "relation": relation if spec["label"] == "L4" else spec["relation"]}
        for spec in c["c3pa"]["labels"].values()
    ]
    return {
        "items": [{"id": i} for i in sorted(ids)],
        "gdpr_items": {"items": [{"id": "G01"}]},
        "ccpa_items": {"items": [{"id": f"C{n:02d}"} for n in range(1, 14)]},
        "c3pa": {"labels": labels},
    }


def test_validate_accepts_a_matching_checklist():
    assert report.validate(load_crosswalk(), tiny_checklist()) == []


def test_validate_flags_missing_items_and_changed_relations():
    problems = report.validate(load_crosswalk(), tiny_checklist(drop_item="D12"))
    assert any("D12" in p for p in problems)
    problems = report.validate(load_crosswalk(), tiny_checklist(relation="partial"))
    assert any("L4" in p for p in problems)


def test_coverage_lists_items_with_no_source(tmp_path):
    make_opp(tmp_path / "raw")
    opp115.convert(tmp_path / "raw", tmp_path / "out")
    checklist = tmp_path / "checklist.yaml"
    checklist.write_text(yaml.safe_dump(tiny_checklist()), encoding="utf-8")
    cov = report.run(tmp_path / "out", checklist)
    assert cov["problems"] == []
    assert cov["dpdp_items_without_source"] == ["D03", "D06"]
    assert cov["sources"]["opp115"]["items"]["D01"]["units"] == 2
    assert "D03, D06" in (tmp_path / "out" / "coverage.md").read_text(encoding="utf-8")


def test_cli_converts_and_reports(tmp_path, capsys):
    make_opp(tmp_path / "raw")
    assert convert_main(["opp115", "--raw", str(tmp_path / "raw"), "--out", str(tmp_path / "out")]) == 0
    assert "8 units, 1 documents" in capsys.readouterr().out
    checklist = tmp_path / "checklist.yaml"
    checklist.write_text(yaml.safe_dump(tiny_checklist(relation="partial")), encoding="utf-8")
    assert convert_main(["report", "--out", str(tmp_path / "out"), "--checklist", str(checklist)]) == 1
