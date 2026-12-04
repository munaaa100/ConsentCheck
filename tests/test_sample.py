import io
import zipfile

from consentcheck.sample import (
    FrameRow, domain_guesses, is_generic_host, merge_frame, name_tokens, nifty_frame, page_matches_company, parse_nifty,
    parse_play_category, parse_play_details, parse_tranco, pilot_sample, play_frame, read_frame, sector_from_domain,
    tranco_frame, tranco_stratum, write_frame,
)

TRANCO = "1,google.com\n2,facebook.com\n3,nic.in\n4,irctc.co.in\n5,mygov.in\n6,xyz.gov.in\n7,iitd.ac.in\n8,flipkart.com\n9,a.b.c.d.in\n10,zerodha.com\n"


def test_parse_tranco_zip_and_plain():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("top-1m.csv", TRANCO)
    assert parse_tranco(buf.getvalue())[:2] == [(1, "google.com"), (2, "facebook.com")]
    assert len(parse_tranco(TRANCO.encode())) == 10


def test_strata_and_quotas():
    assert [tranco_stratum(d) for d in ("nic.in", "x.gov.in", "iitd.ac.in", "mygov.in", "flipkart.com")] == [
        "government", "government", "education", "in_general", None]
    rows = tranco_frame(parse_tranco(TRANCO.encode()), general=1, government=5, education=5)
    assert [(r.domain, r.stratum) for r in rows] == [
        ("nic.in", "government"), ("irctc.co.in", "in_general"), ("xyz.gov.in", "government"), ("iitd.ac.in", "education")]
    assert rows[1].tranco_rank == "4"


def test_sector_rules_say_their_basis():
    assert sector_from_domain("x.gov.in") == ("Government", "tld")
    assert sector_from_domain("sbi.bank.in") == ("Financial services", "tld")
    assert sector_from_domain("apollohospitals.in")[0] == "Healthcare"
    assert sector_from_domain("zzqq.in") == ("Unclassified", "none")


def test_nifty_parse_and_frame():
    nifty = parse_nifty("﻿Company Name,Industry,Symbol,Series,ISIN Code\nTata Motors Ltd.,Automobile and Auto Components,TATAMOTORS,EQ,INE155A01022\nObscure Ltd.,Services,OBS,EQ,INE000000000\n")
    rows, missing = nifty_frame(nifty, {"TATAMOTORS": "https://www.tatamotors.com/"}, {})
    assert [(r.domain, r.sector, r.site_source) for r in rows] == [("tatamotors.com", "Automobile", "wikidata")]
    assert [m["Symbol"] for m in missing] == ["OBS"]


def test_guesses_and_page_check():
    assert name_tokens("Tata Motors Ltd.") == ["tata", "motors"]
    assert domain_guesses("Tata Motors Ltd.")[:3] == ["tatamotors.com", "tatamotors.in", "tatamotors.co.in"]
    assert page_matches_company("<title>Tata Motors | Cars</title>", "Tata Motors Ltd.")
    assert not page_matches_company("<title>Domain for sale</title>", "Tata Motors Ltd.")
    assert not page_matches_company("<title>Tata Steel</title>", "Tata Motors Ltd.")
    assert not page_matches_company("<title>Action | Home</title>", "Action Construction Equipment Ltd.")
    assert not page_matches_company("<title>Abbott | Global healthcare</title>", "Abbott India Ltd.")


PLAY_CAT = "".join(f'<a href="/store/apps/details?id=com.app{i}">x</a>' for i in (1, 2, 1, 3, 4)) 
PLAY_DETAILS = (
    '<html><head><meta property="og:title" content="Acme Pay - Apps on Google Play">'
    '<meta name="appstore:developer_url" content="http://www.acme.in"></head><body>'
    '<a href="https://acme.in/en/policy.html" aria-label="Privacy Policy https://acme.in/en/policy.html will open">Privacy Policy</a>'
    "</body></html>"
)


def test_play_parsers_and_frame():
    assert parse_play_category(PLAY_CAT, limit=3) == ["com.app1", "com.app2", "com.app3"]
    info = parse_play_details(PLAY_DETAILS)
    assert info == {"policy_url": "https://acme.in/en/policy.html", "developer_url": "http://www.acme.in", "name": "Acme Pay"}
    rows = play_frame([{"app_id": "com.acme", "category": "FINANCE", **info},
                       {"app_id": "com.x", "category": "TOOLS", "policy_url": "https://sites.google.com/view/x", "developer_url": None, "name": "X"}])
    assert [(r.domain, r.sector, r.policy_hint) for r in rows] == [("acme.in", "Financial services", "https://acme.in/en/policy.html")]
    assert is_generic_host("https://sites.google.com/view/x") and not is_generic_host("https://acme.in/p")


def test_merge_keeps_sources_and_best_sector():
    a = FrameRow("hdfc.com", "in_general", "Unclassified", "none", "tranco", tranco_rank="9")
    b = FrameRow("hdfc.com", "nifty500", "Financial services", "nifty industry", "nifty500", name="HDFC")
    m = merge_frame([a], [b])
    assert len(m) == 1 and m[0].sources == "nifty500;tranco" and m[0].sector == "Financial services" and m[0].tranco_rank == "9"
    gov = merge_frame([FrameRow("x.gov.in", "government", "Government", "tld", "tranco")], [FrameRow("x.gov.in", "play_india", "Other", "play category", "play")])
    assert gov[0].stratum == "government"


def test_pilot_sample_is_seeded_and_unique(tmp_path):
    rows = [FrameRow(f"s{i}.in", "in_general", "Unclassified", "none", "tranco") for i in range(50)]
    rows += [FrameRow(f"g{i}.gov.in", "government", "Government", "tld", "tranco") for i in range(10)]
    a = pilot_sample(rows, {"government": 4, "in_general": 6})
    b = pilot_sample(rows, {"government": 4, "in_general": 6})
    assert [r.domain for r in a] == [r.domain for r in b] and len({r.domain for r in a}) == 10
    write_frame(tmp_path / "f.csv", a)
    assert [r.domain for r in read_frame(tmp_path / "f.csv")] == [r.domain for r in a]
