import json

from conftest import read

from consentcheck import DISCLAIMER
from consentcheck.cli import main, run_check
from consentcheck.fetch import Fetcher
from consentcheck.report import render_table, to_dict, to_json, validate_report


def make_site(site):
    site.add("/", read("home.html"))
    site.add("/legal/privacy-policy", read("policy.html"))
    site.add("/grievance", read("policy_hi.html"))


def test_end_to_end_report(site):
    make_site(site)
    with Fetcher(min_interval=0) as f:
        report, notes = run_check(site.base + "/", f)
    assert report is not None and notes == []
    data = to_dict(report)
    assert validate_report(data) == []
    assert data["disclaimer"] == DISCLAIMER == "Checks what the text says. Not legal advice."
    assert {d["kind"] for d in data["documents"]} == {"policy", "contact"}
    items = {i["item_id"]: i for i in data["items"]["DPDP"]}
    assert items["D07"]["value"] == "present" and items["D07"]["evidence"]
    assert data["site_signals"]["do_not_sell_link"].endswith("/optout")
    assert "text" not in data["documents"][0]


def test_report_has_no_policy_text(site):
    make_site(site)
    with Fetcher(min_interval=0) as f:
        report, _ = run_check(site.base, f)
    raw = to_json(report)
    assert read("policy.html") not in raw
    longest = max(len(e["text"]) for it in json.loads(raw)["items"]["DPDP"] for e in it["evidence"])
    assert longest < 400


def test_schema_validator_catches_problems(site):
    make_site(site)
    with Fetcher(min_interval=0) as f:
        report, _ = run_check(site.base, f)
    data = to_dict(report)
    data["disclaimer"] = "x"
    data["generated_at"] = "yesterday"
    data["items"]["DPDP"][0]["value"] = "maybe"
    problems = validate_report(data)
    assert len(problems) == 3
    del data["method"]
    assert validate_report(data) == ["missing 'method'"]


def test_table_always_ends_with_disclaimer(site):
    make_site(site)
    with Fetcher(min_interval=0) as f:
        report, _ = run_check(site.base, f)
    table = render_table(report)
    assert table.rstrip().endswith(DISCLAIMER)
    assert "D07" in table and "present" in table


def test_policy_found_by_common_path_when_not_linked(site):
    site.add("/", "<html><body><main><h1>Shop</h1><p>Nothing here.</p></main></body></html>")
    site.add("/privacy-policy", read("policy.html"))
    with Fetcher(min_interval=0) as f:
        report, notes = run_check(site.base, f)
    assert report is not None and any("no policy link" in n for n in notes)


def test_blocked_home_gives_no_report_and_a_reason(site):
    site.add("/", read("challenge.html"), status=403)
    with Fetcher(min_interval=0) as f:
        report, notes = run_check(site.base, f)
    assert report is None and "blocked" in notes[0]


def test_js_only_policy_is_explained(site):
    site.add("/", read("home.html"))
    site.add("/legal/privacy-policy", "<html><body><div id='app'></div><script>load()</script></body></html>")
    with Fetcher(min_interval=0) as f:
        report, notes = run_check(site.base, f)
    assert report is None and any("JavaScript" in n for n in notes)


def test_cli_writes_json_and_prints_disclaimer(site, tmp_path, capsys, monkeypatch):
    make_site(site)
    monkeypatch.setattr("consentcheck.cli.Fetcher", lambda **kw: Fetcher(min_interval=0))
    out = tmp_path / "r.json"
    code = main(["check", site.base, "-o", str(out)])
    captured = capsys.readouterr()
    assert code == 0
    assert DISCLAIMER in captured.out and DISCLAIMER in captured.err
    assert validate_report(json.loads(out.read_text(encoding="utf-8"))) == []


def test_cli_failure_still_prints_disclaimer(site, capsys, monkeypatch):
    site.add("/", read("challenge.html"), status=403)
    monkeypatch.setattr("consentcheck.cli.Fetcher", lambda **kw: Fetcher(min_interval=0))
    code = main(["check", site.base])
    captured = capsys.readouterr()
    assert code == 2 and DISCLAIMER in captured.out


def test_cli_help_for_every_command(capsys):
    import pytest

    for argv in (["--help"], ["check", "--help"], ["export-checklist", "--help"]):
        with pytest.raises(SystemExit) as e:
            main(argv)
        assert e.value.code == 0
    assert DISCLAIMER in capsys.readouterr().out
