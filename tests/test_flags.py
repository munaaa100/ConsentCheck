import json

import pytest

from consentcheck.flags import content_flag, flag_rows, read_pages, read_review
from consentcheck.sample import FrameRow, read_frame, write_frame


@pytest.mark.parametrize("domain, text, flag", [
    ("filmyzilla-hd.in", "", "piracy"),
    ("satta-king-fast.in", "", "betting"),
    ("freeporn.in", "", "adult"),
    ("abc123.in", "Bollywood movies download 720p", "piracy"),
    ("abc123.in", "Get your cricket betting ID today", "betting"),
    ("essex.in", "Unisex salon in Sussex", ""),
    ("escortsgroup.com", "Farm tractors and construction equipment", ""),
    ("abc123.in", "Tiranga colour prediction login", "betting"),
    ("alphabet.co.in", "A better alphabet for children", ""),
    ("betul.nic.in", "District Betul", ""),
    ("daily.in", "News: police bust a gambling den", ""),
])
def test_content_flag(domain, text, flag):
    assert content_flag(domain, text)[0] == flag


def row(domain):
    return FrameRow(domain, "in_general", "Unclassified", "none", "tranco")


def test_review_overrides_keywords(tmp_path):
    pages = tmp_path / "pages.jsonl"
    pages.write_text(json.dumps({"domain": "x.in", "title": "Online casino", "h1": ""}) + "\n")
    review = tmp_path / "review.csv"
    review.write_text("domain,rule_flag,matched,flag,note\nescorts.in,adult,domain: escort,,tractor maker\ny.in,,,piracy,missed\n")
    rows = flag_rows([row("x.in"), row("escorts.in"), row("y.in")], read_pages(pages), read_review(review))
    assert [r.flag for r in rows] == ["betting", "", "piracy"]
    write_frame(tmp_path / "f.csv", rows)
    assert [r.flag for r in read_frame(tmp_path / "f.csv")] == ["betting", "", "piracy"]


def test_unknown_flag_in_review_is_refused(tmp_path):
    review = tmp_path / "review.csv"
    review.write_text("domain,rule_flag,matched,flag,note\nx.in,,,gambling,\n")
    with pytest.raises(ValueError):
        read_review(review)


def test_frame_without_flag_column_still_reads(tmp_path):
    old = tmp_path / "old.csv"
    old.write_text("domain,stratum,sector,sector_basis,sources\nx.in,in_general,Unclassified,none,tranco\n")
    assert read_frame(old)[0].flag == ""
