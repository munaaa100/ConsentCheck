import json

import pytest

from annotate_support import CONTACT_ID, POLICY_ID, clone, env, item, seg_by_start, valid_document  # noqa: F401
from consentcheck.annotate import model
from consentcheck.annotate.library import sha256_text
from consentcheck.annotate.validate import validate_document, validate_path, validate_site


def rules(issues, level="error"):
    return sorted({i.rule for i in issues if i.level == level})


def check(env, a, library=True):
    return validate_document(a, env.spec, env.library if library else None)


@pytest.fixture()
def good(env):
    return valid_document(env.library, env.spec)


def test_a_valid_document_has_no_issues(env, good):
    assert check(env, good) == []


# rule 1
def test_rule1_unknown_format(env, good):
    good["format"] = "something/9"
    assert rules(check(env, good)) == [1]


def test_rule1_missing_field(env, good):
    del good["segments"]
    assert any("segments" in i.where for i in check(env, good) if i.rule == 1)


def test_rule1_wrong_type(env, good):
    good["minutes"] = "48"
    assert rules(check(env, good)) == [1]
    good = valid_document(env.library, env.spec)
    good["items"][0]["evidence"] = "s0001"
    assert rules(check(env, good)) == [1]


def test_rule1_file_that_does_not_parse(env, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    results = validate_path(bad, env.spec)
    assert rules(results[str(bad)]) == [1]


def test_rule1_top_level_is_not_an_object(env):
    assert rules(validate_document([], env.spec)) == [1]


# rule 2
def test_rule2_hash_that_does_not_match(env, good):
    good["doc"]["text_sha256"] = sha256_text("another text")
    assert 2 in rules(check(env, good))


def test_rule2_text_not_available_is_a_warning(env, good):
    issues = check(env, good, library=False)
    assert rules(issues) == [] and rules(issues, "warning") == [2]


# rule 3
def test_rule3_out_of_order(env, good):
    good["segments"][0], good["segments"][1] = good["segments"][1], good["segments"][0]
    assert 3 in rules(check(env, good))


def test_rule3_overlap(env, good):
    good["segments"][1]["start"] = good["segments"][0]["end"] - 3
    assert 3 in rules(check(env, good, library=False))


def test_rule3_outside_the_text(env, good):
    good["segments"][-1]["end"] += 500
    assert 3 in rules(check(env, good))


def test_rule3_start_not_before_end(env, good):
    good["segments"][0]["end"] = good["segments"][0]["start"]
    assert 3 in rules(check(env, good, library=False))


def test_rule3_offsets_differ_from_the_segmenter(env, good):
    good["segments"][0]["end"] -= 1
    issues = check(env, good)
    assert any(i.rule == 3 and "segmenter" in i.message for i in issues)
    assert not any(i.rule == 3 for i in check(env, good, library=False))


def test_rule3_a_missing_segment(env, good):
    del good["segments"][-1]
    assert 3 in rules(check(env, good))


# rule 4
def test_rule4_unknown_item_on_a_segment(env, good):
    good["segments"][2]["items"].append("D99")
    assert 4 in rules(check(env, good))


def test_rule4_f2_is_never_labelled(env, good):
    good["segments"][2]["items"].append("F2")
    assert any(i.rule == 4 and "F2" in i.message for i in check(env, good))
    good = valid_document(env.library, env.spec)
    good["items"].append({"item_id": "F2", "value": "absent", "evidence": [], "scope": "all", "also_record": {}, "note": ""})
    assert 4 in rules(check(env, good))


def test_rule4_item_outside_the_kind(env, good):
    good["segments"][2]["items"].append("D10")  # a notice item, on a policy
    assert any(i.rule == 4 and "D10" in i.message for i in check(env, good))


def test_rule4_unknown_tag_and_flag(env, good):
    good["segments"][2]["tags"].append("L9")
    good["segments"][3]["flags"].append("XX")
    assert len([i for i in check(env, good) if i.rule == 4]) == 2


def test_rule4_a_contact_page_takes_site_items_only(env):
    a = model.new_document(env.library.load(CONTACT_ID), env.spec, "pilot", "A1", "v1")
    a["segments"][0]["items"] = ["D01"]
    assert any(i.rule == 4 and "D01" in i.message for i in check(env, a))
    a["segments"][0]["items"] = ["D07"]
    assert not any(i.rule == 4 for i in check(env, a))


# rule 5
def test_rule5_missing_label_is_an_error_when_complete(env, good):
    good["items"] = [e for e in good["items"] if e["item_id"] != "D03"]
    assert 5 in rules(check(env, good))


def test_rule5_missing_label_is_a_warning_while_in_progress(env, good):
    good["items"] = [e for e in good["items"] if e["item_id"] != "D03"]
    good["status"] = "in_progress"
    issues = check(env, good)
    assert 5 not in rules(issues) and 5 in rules(issues, "warning")


def test_rule5_empty_value_when_complete(env, good):
    item(good, "D03")["value"] = ""
    assert 5 in rules(check(env, good))


def test_rule5_two_labels_for_one_item(env, good):
    good["items"].append(clone(item(good, "D03")))
    assert 5 in rules(check(env, good))


def test_rule5_unknown_value(env, good):
    item(good, "D03")["value"] = "yes"
    assert 5 in rules(check(env, good))


# rule 6
@pytest.mark.parametrize("value", ["present", "partial"])
def test_rule6_present_and_partial_need_evidence(env, good, value):
    e = item(good, "D01")
    e["value"], e["evidence"] = value, []
    assert 6 in rules(check(env, good))


def test_rule6_absent_has_no_evidence(env, good):
    e = item(good, "D12")
    e["evidence"] = [seg_by_start(good, env.library, "We collect")["seg_id"]]
    assert 6 in rules(check(env, good))


# rule 7
def test_rule7_evidence_that_does_not_exist(env, good):
    item(good, "D01")["evidence"].append("s0099")
    assert 7 in rules(check(env, good))


def test_rule7_evidence_not_tagged_with_the_item(env, good):
    item(good, "D01")["evidence"].append(seg_by_start(good, env.library, "You can ask")["seg_id"])
    assert any(i.rule == 7 and "not tagged D01" in i.message for i in check(env, good))


# rule 8
def test_rule8_na_where_the_item_applies(env, good):
    e = item(good, "D01")
    e["value"], e["evidence"] = "na", []
    assert 8 in rules(check(env, good))


def test_rule8_d11_na_is_allowed_and_may_cite_the_sentence(env, good):
    seg = seg_by_start(good, env.library, "Last updated")
    seg["items"] = ["X3", "D11"]
    e = item(good, "D11")
    e["value"], e["evidence"] = "na", [seg["seg_id"]]
    assert check(env, good) == []


def test_rule8_label_other_than_na_outside_the_kind(env, good):
    item(good, "D10")["value"] = "absent"
    assert 8 in rules(check(env, good))


def test_rule8_d15_na_only_if_d11_na(env, good):
    seg = seg_by_start(good, env.library, "We collect")
    seg["items"] = ["D01", "D02", "D11"]
    e = item(good, "D11")
    e["value"], e["evidence"] = "partial", [seg["seg_id"]]
    assert any(i.rule == 8 and "D15" in i.where for i in check(env, good))
    item(good, "D15")["value"] = "absent"
    assert check(env, good) == []


# rule 9
def test_rule9_absent_but_a_sentence_is_tagged(env, good):
    e = item(good, "D05")
    e["value"], e["evidence"] = "absent", []
    assert 9 in rules(check(env, good))


# rule 10
def test_rule10_other_region_only_needs_partial(env, good):
    item(good, "D01")["scope"] = "other_region_only"
    assert 10 in rules(check(env, good))
    item(good, "D01")["value"] = "partial"
    assert 10 not in rules(check(env, good))


def test_rule10_unknown_scope(env, good):
    item(good, "D01")["scope"] = "eu"
    assert 10 in rules(check(env, good))


# rule 11
def test_rule11_unknown_also_record_key(env, good):
    item(good, "D01")["also_record"] = {"period_days": "30"}
    assert 11 in rules(check(env, good))
    item(good, "D01")["also_record"] = {}
    item(good, "D07")["also_record"] = {"period_days": "30", "officer_basis": "it_rules_2021", "same_route_as_D05": "no"}
    assert check(env, good) == []


def test_rule11_odd_choice_is_a_warning(env, good):
    item(good, "D07")["also_record"] = {"officer_basis": "the IT Rules"}
    issues = check(env, good)
    assert rules(issues) == [] and rules(issues, "warning") == [11]


# rule 12
def test_rule12_complete_needs_finish_time_and_minutes(env, good):
    good["finished_at"], good["minutes"] = None, None
    issues = [i for i in check(env, good) if i.rule == 12]
    assert {i.where for i in issues} == {"finished_at", "minutes"}


def test_rule12_not_needed_while_in_progress(env, good):
    good["status"], good["finished_at"], good["minutes"] = "in_progress", None, None
    assert 12 not in rules(check(env, good))


def test_rule12_finish_before_start(env, good):
    good["finished_at"] = "2026-12-06T04:00:00Z"
    assert 12 in rules(check(env, good))


# rule 13
@pytest.fixture()
def site_setup(env, good):
    contact = model.new_document(env.library.load(CONTACT_ID), env.spec, "pilot", "A1", "v1")
    contact["segments"][0]["items"] = ["D07"]
    docs = {POLICY_ID: good, CONTACT_ID: contact}
    site = model.new_site("acme.example", "S1", [POLICY_ID, CONTACT_ID], env.spec, "pilot", "A1", "v1")
    policy_ids = {i: [s["seg_id"] for s in good["segments"] if i in s["items"]] for i in ("D05", "D07", "D09")}
    for entry in site["items"]:
        iid = entry["item_id"]
        entry["value"] = "present" if policy_ids.get(iid) else "absent"
        entry["evidence"] = [{"doc_id": POLICY_ID, "seg_id": s} for s in policy_ids.get(iid, [])]
        if iid == "D07":
            entry["evidence"].append({"doc_id": CONTACT_ID, "seg_id": "s0000"})
    return site, docs


def test_rule13_a_valid_site_file(env, site_setup):
    site, docs = site_setup
    assert validate_site(site, env.spec, docs) == []


def test_rule13_every_site_item_exactly_once(env, site_setup):
    site, docs = site_setup
    site["items"] = site["items"][1:]
    assert any(i.rule == 13 and "needs exactly one" in i.message for i in validate_site(site, env.spec, docs))
    site, docs = site_setup
    site["items"].append(clone(site["items"][0]))
    assert 13 in rules(validate_site(site, env.spec, docs))


def test_rule13_item_that_is_not_site_level(env, site_setup):
    site, docs = site_setup
    site["items"].append({"item_id": "D01", "value": "absent", "evidence": [], "scope": "all", "also_record": {}, "note": ""})
    assert 13 in rules(validate_site(site, env.spec, docs))


def test_rule13_evidence_document_not_in_doc_ids(env, site_setup):
    site, docs = site_setup
    site["doc_ids"] = [CONTACT_ID]
    assert any(i.rule == 13 and "not in doc_ids" in i.message for i in validate_site(site, env.spec, docs))


def test_rule13_evidence_segment_not_tagged_with_the_item(env, site_setup):
    site, docs = site_setup
    d07 = next(e for e in site["items"] if e["item_id"] == "D07")
    d07["evidence"].append({"doc_id": POLICY_ID, "seg_id": seg_by_start(docs[POLICY_ID], env.library, "We collect")["seg_id"]})
    assert 13 in rules(validate_site(site, env.spec, docs))


def test_rule13_evidence_document_file_missing_is_a_warning(env, site_setup):
    site, docs = site_setup
    issues = validate_site(site, env.spec, {})
    assert rules(issues) == [] and rules(issues, "warning") == [13]


def test_site_values_follow_the_same_rules(env, site_setup):
    site, docs = site_setup
    site["items"][0]["value"], site["items"][0]["evidence"] = "present", []
    assert 6 in rules(validate_site(site, env.spec, docs))
    site, docs = site_setup
    site["items"][0]["value"] = "na"
    assert 5 in rules(validate_site(site, env.spec, docs))


def test_validate_path_finds_documents_and_sites_in_a_folder(env, site_setup, good):
    site, docs = site_setup
    folder = env.gold / "pilot" / "A1"
    (folder / "sites").mkdir(parents=True)
    for doc_id, data in docs.items():
        (folder / f"{doc_id}.json").write_text(json.dumps(data), encoding="utf-8")
    (folder / "sites" / "acme.example.json").write_text(json.dumps(site), encoding="utf-8")
    results = validate_path(env.gold, env.spec, env.library)
    assert len(results) == 3
    site_issues = results[str(folder / "sites" / "acme.example.json")]
    assert rules(site_issues) == []
