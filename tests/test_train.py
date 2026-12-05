import json

from consentcheck.train import baseline, data, score


def rows(spec):
    return [{"doc_id": d, "seg_id": f"s{i:04d}", "text": t, "labels": lab} for i, (d, t, lab) in enumerate(spec)]


def test_score_perfect_and_empty():
    r = rows([("a", "x", ["D01"]), ("a", "y", []), ("b", "z", ["D05", "D09"])])
    res = score.score(r, [x["labels"] for x in r], boot=50)
    assert res["sentence"]["micro_f1"] == 1.0
    assert res["document"]["micro_f1"] == 1.0
    none = score.score(r, [[] for _ in r], boot=50)
    assert none["sentence"]["micro_f1"] == 0.0
    assert none["sentence"]["items"]["D01"]["fn"] == 1


def test_document_level_counts_any_sentence():
    r = rows([("a", "x", ["D07"]), ("a", "y", [])])
    res = score.score(r, [[], ["D07"]], boot=10)
    assert res["sentence"]["items"]["D07"]["tp"] == 0
    assert res["document"]["items"]["D07"]["tp"] == 1


def test_bootstrap_interval_contains_point():
    r = rows([("a", "x", ["D01"]), ("b", "y", ["D01"]), ("c", "z", [])])
    res = score.score(r, [["D01"], [], ["D01"]], boot=200)
    lo, hi = res["sentence"]["micro_f1_ci95"]
    assert lo <= res["sentence"]["micro_f1"] <= hi


def test_baseline_marks_anchor_phrases():
    r = rows([("a", "You may contact our Grievance Officer at grievance@example.in.", []),
              ("a", "The weather is nice.", [])])
    p = baseline.predict(r)
    assert "D07" in p[0] and "D09" in p[0]
    assert p[1] == []


def test_corpus_dedups_and_excludes(tmp_path):
    for site, txt in [("a.in", "policy text " * 50), ("b.in", "policy text " * 50), ("c.in", "other words " * 50)]:
        (tmp_path / site).mkdir()
        (tmp_path / site / "policy-1.txt").write_text(txt)
    out = list(data.corpus([tmp_path], exclude_sites={"c.in"}))
    assert [o["site"] for o in out] == ["a.in"]


def test_transfer_masks_unreachable_items(tmp_path):
    (tmp_path / "coverage.json").write_text(json.dumps({"sources": {"s": {"items": {"D01": {}, "C04": {}}}}}))
    recs = [{"site": "x", "text": "we collect your name", "annotators": 1, "items": {"D01": {"votes": 1}, "C04": {}}},
            {"site": "x", "text": "hello", "annotators": 1, "items": {}}]
    (tmp_path / "s.jsonl").write_text("\n".join(json.dumps(r) for r in recs))
    out = list(data.transfer(tmp_path, negatives_per_positive=1.0))
    assert {tuple(o["labels"]) for o in out} == {("D01",), ()}
    assert all(o["mask"] == ["D01"] for o in out)
