import copy
import json
from importlib import resources
from pathlib import Path

import pytest
import yaml

from consentcheck.checklist import (
    ChecklistError,
    export_json,
    load_checklist,
    load_crosswalk,
    load_law_items,
    parse_checklist,
)


def read_yaml(name):
    return yaml.safe_load(resources.files("consentcheck.checklist").joinpath(name).read_text(encoding="utf-8"))


def raw():
    return read_yaml("dpdp.yaml")


def rules():
    return read_yaml("m0_rules.yaml")


V1_IDS = [f"D{n:02d}" for n in range(1, 17)] + ["F1", "F2", "X1", "X2", "X3"]


def test_loads_all_21_dpdp_items_from_the_generated_file():
    cl = load_checklist()
    assert [i.id for i in cl.items] == V1_IDS
    assert cl.version == "v1" and cl.status.startswith("verified")
    assert {i.duty_type for i in cl.items} == {"disclosure", "conduct", "indicator", "form", "measure"}


def test_every_item_has_a_rule_and_the_rule_matches_its_kind():
    cl = load_checklist()
    assert set(rules()["rules"]) == set(V1_IDS)
    for item in cl.items:
        if item.kind == "phrases":
            assert item.groups and all(g.en for g in item.groups)
        else:
            assert item.kind == "manual" and not item.groups
    assert sum(1 for i in cl.items for g in i.groups if g.hi) >= 8


def test_gdpr_and_ccpa_columns_load():
    gdpr, ccpa = load_law_items("gdpr"), load_law_items("ccpa")
    assert [i.id for i in gdpr.items] == [f"G{n:02d}" for n in range(1, 18)]
    assert [i.id for i in ccpa.items] == [f"C{n:02d}" for n in range(1, 23)]
    assert [i.c3pa for i in ccpa.items[:12]] == [f"L{n}" for n in range(1, 13)]
    assert all(i.source for i in gdpr.items + ccpa.items)


def test_crosswalk_resolves_both_ways():
    cw = load_crosswalk()
    assert cw["dpdp"]["D04"]["gdpr"]["items"] == ["G10"]
    assert cw["gdpr"]["G10"] == ["D04"]
    assert [x["label"] for x in cw["c3pa"]] == [f"L{n}" for n in range(1, 13)]


def test_crosswalk_with_an_unknown_id_is_rejected(tmp_path):
    bad = copy.deepcopy(read_yaml("crosswalk.yaml"))
    bad["dpdp"]["D01"]["gdpr"]["items"] = ["G99"]
    path = tmp_path / "crosswalk.yaml"
    path.write_text(yaml.safe_dump(bad), encoding="utf-8")
    with pytest.raises(ChecklistError) as err:
        load_crosswalk(path)
    assert "G99" in str(err.value)


def test_generated_files_keep_references_and_leave_out_internal_notes():
    for name in ("dpdp.yaml", "gdpr.yaml", "ccpa.yaml", "crosswalk.yaml"):
        text = resources.files("consentcheck.checklist").joinpath(name).read_text(encoding="utf-8")
        for banned in ("our_reading", "questions:", "v0_change", "quote:"):
            assert banned not in text, (name, banned)
    d05 = next(i for i in load_checklist().items if i.id == "D05")
    assert "r.14(1)" in d05.source or "s.11" in d05.source


def test_schema_errors_are_all_listed():
    bad = copy.deepcopy(raw())
    bad["items"][0]["id"] = "X"
    bad["items"][1]["artefact"] = ["nowhere"]
    bad["items"][2]["duty_type"] = "mood"
    r = copy.deepcopy(rules())
    r["rules"]["D04"]["groups"] = []
    with pytest.raises(ChecklistError) as err:
        parse_checklist(bad, r)
    msg = str(err.value)
    assert "bad id" in msg and "artefact" in msg and "duty_type" in msg and "groups" in msg


def test_bad_regex_duplicate_id_and_missing_rule_rejected():
    bad = copy.deepcopy(raw())
    bad["items"][1]["id"] = "D01"
    r = copy.deepcopy(rules())
    r["rules"]["D03"]["groups"][0]["en"] = ["re:(unclosed"]
    del r["rules"]["D05"]
    r["rules"]["Z99"] = {"kind": "manual"}
    with pytest.raises(ChecklistError) as err:
        parse_checklist(bad, r)
    msg = str(err.value)
    assert "duplicate id" in msg and "bad regex" in msg and "no M0 rule" in msg and "unknown item Z99" in msg


def test_missing_top_level_key():
    with pytest.raises(ChecklistError):
        parse_checklist({"items": []}, rules())


def test_export_json_roundtrip():
    data = json.loads(export_json(load_checklist()))
    assert len(data["items"]) == 21 and data["items"][0]["groups"][0]["en"]
    assert data["items"][0]["duty_type"] == "disclosure"


def test_extension_checklist_is_in_sync_with_yaml():
    exported = Path(__file__).parent.parent / "extension" / "lib" / "dpdp.json"
    assert exported.read_text(encoding="utf-8") == export_json(load_checklist()), "run: consentcheck export-checklist"
