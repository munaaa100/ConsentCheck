import copy

import pytest
import yaml

from consentcheck.checklist import ChecklistError, export_json, load_checklist, parse_checklist


def raw():
    from importlib import resources

    return yaml.safe_load(resources.files("consentcheck.checklist").joinpath("dpdp.yaml").read_text(encoding="utf-8"))


def test_loads_d01_to_d13():
    cl = load_checklist()
    assert [i.id for i in cl.items] == [f"D{n:02d}" for n in range(1, 14)]
    assert cl.status == "unverified"


def test_every_phrase_item_has_english_and_some_hindi():
    for item in load_checklist().items:
        if item.kind == "phrases":
            assert all(g.en for g in item.groups)
    assert sum(1 for i in load_checklist().items for g in i.groups if g.hi) >= 8


def test_schema_errors_are_all_listed():
    bad = copy.deepcopy(raw())
    bad["items"][0]["id"] = "X"
    bad["items"][1]["artefact"] = ["nowhere"]
    bad["items"][2]["groups"] = []
    with pytest.raises(ChecklistError) as err:
        parse_checklist(bad)
    msg = str(err.value)
    assert "bad id" in msg and "artefact" in msg and "groups" in msg


def test_bad_regex_and_duplicate_id_rejected():
    bad = copy.deepcopy(raw())
    bad["items"][1]["id"] = "D01"
    bad["items"][2]["groups"][0]["en"] = ["re:(unclosed"]
    with pytest.raises(ChecklistError) as err:
        parse_checklist(bad)
    assert "duplicate id" in str(err.value) and "bad regex" in str(err.value)


def test_missing_top_level_key():
    with pytest.raises(ChecklistError):
        parse_checklist({"items": []})


def test_export_json_roundtrip():
    import json

    data = json.loads(export_json(load_checklist()))
    assert len(data["items"]) == 13 and data["items"][0]["groups"][0]["en"]


def test_extension_checklist_is_in_sync_with_yaml():
    from pathlib import Path

    exported = Path(__file__).parent.parent / "extension" / "lib" / "dpdp.json"
    assert exported.read_text(encoding="utf-8") == export_json(load_checklist()), (
        "run: consentcheck export-checklist"
    )
