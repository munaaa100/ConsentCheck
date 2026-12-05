"""python -m consentcheck.train corpus | transfer | gold | baseline | score"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from consentcheck.annotate.library import DocLibrary
from consentcheck.train import baseline, data, score


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m consentcheck.train")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("corpus", help="unlabelled policy texts for domain-adaptive pre-training")
    c.add_argument("--roots", nargs="+", required=True)
    c.add_argument("--exclude-splits", help="splits.csv; sites in dev and test are left out")
    c.add_argument("--out", required=True)

    t = sub.add_parser("transfer", help="examples from the converted corpora")
    t.add_argument("--converted", required=True)
    t.add_argument("--negatives", type=float, default=2.0)
    t.add_argument("--out", required=True)

    g = sub.add_parser("gold", help="gold sentences from complete annotation files, one file per split")
    g.add_argument("--annotations", nargs="+", required=True, help="pairs of folder=manifest=data")
    g.add_argument("--splits", required=True)
    g.add_argument("--out", required=True, help="folder for train.jsonl, dev.jsonl, test.jsonl")

    b = sub.add_parser("baseline", help="M0 predictions for a gold file")
    b.add_argument("--gold", required=True)
    b.add_argument("--out", required=True)

    s = sub.add_parser("score", help="score predictions against a gold file")
    s.add_argument("--gold", required=True)
    s.add_argument("--pred", required=True, help="JSONL with doc_id, seg_id, labels")
    s.add_argument("--out", required=True)

    a = ap.parse_args(argv)
    if a.cmd == "corpus":
        exclude = set()
        if a.exclude_splits:
            with open(a.exclude_splits, newline="") as fh:
                exclude = {r["site"] for r in csv.DictReader(fh) if r["split"] in ("dev", "test")}
        n = data.write_jsonl(Path(a.out), data.corpus([Path(r) for r in a.roots], exclude))
        print(f"{n} texts, {len(exclude)} sites left out")
    elif a.cmd == "transfer":
        n = data.write_jsonl(Path(a.out), data.transfer(Path(a.converted), a.negatives))
        print(f"{n} examples")
    elif a.cmd == "gold":
        with open(a.splits, newline="") as fh:
            split_of = {r["site"]: r["split"] for r in csv.DictReader(fh)}
        rows: list[dict] = []
        for spec in a.annotations:
            folder, manifest, texts = spec.split("=")
            rows.extend(data.gold(Path(folder), DocLibrary.open(manifest, texts), split_of))
        out = Path(a.out)
        for split in ("train", "dev", "test"):
            part = [r for r in rows if r["split"] == split]
            data.write_jsonl(out / f"{split}.jsonl", part)
            print(f"{split}: {len({r['doc_id'] for r in part})} documents, {len(part)} sentences")
    elif a.cmd == "baseline":
        rows = list(data.read_jsonl(Path(a.gold)))
        preds = baseline.predict(rows)
        data.write_jsonl(Path(a.out), ({"doc_id": r["doc_id"], "seg_id": r["seg_id"], "labels": p}
                                       for r, p in zip(rows, preds)))
    elif a.cmd == "score":
        rows = list(data.read_jsonl(Path(a.gold)))
        pred = {(p["doc_id"], p["seg_id"]): p["labels"] for p in data.read_jsonl(Path(a.pred))}
        missing = [r for r in rows if (r["doc_id"], r["seg_id"]) not in pred]
        if missing:
            raise SystemExit(f"{len(missing)} sentences have no prediction")
        res = score.score(rows, [pred[(r["doc_id"], r["seg_id"])] for r in rows])
        Path(a.out).write_text(json.dumps(res, indent=2), encoding="utf-8")
        for level in ("sentence", "document"):
            r = res[level]
            print(f"{level}: micro F1 {r['micro_f1']:.3f} {r['micro_f1_ci95']}, macro F1 {r['macro_f1']:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
