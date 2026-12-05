"""Sentence-level and document-level scores per item, with bootstrap intervals over documents."""

from __future__ import annotations

import random
from collections import defaultdict

from consentcheck.train import SENTENCE_ITEMS


def _prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return p, r, f


def _counts(rows: list[dict], preds: list[list[str]], docs: list[str], level: str) -> dict[str, list[int]]:
    """tp, fp, fn per item over the chosen documents. Document level asks whether any sentence carries the item."""
    by_doc: dict[str, list[int]] = defaultdict(list)
    for i, r in enumerate(rows):
        by_doc[r["doc_id"]].append(i)
    c = {item: [0, 0, 0] for item in SENTENCE_ITEMS}
    for d in docs:
        idx = by_doc[d]
        if level == "sentence":
            for i in idx:
                g, p = set(rows[i]["labels"]), set(preds[i])
                for item in SENTENCE_ITEMS:
                    c[item][0] += item in g and item in p
                    c[item][1] += item not in g and item in p
                    c[item][2] += item in g and item not in p
        else:
            g = set().union(*(rows[i]["labels"] for i in idx)) if idx else set()
            p = set().union(*(preds[i] for i in idx)) if idx else set()
            for item in SENTENCE_ITEMS:
                c[item][0] += item in g and item in p
                c[item][1] += item not in g and item in p
                c[item][2] += item in g and item not in p
    return c


def _summary(c: dict[str, list[int]]) -> dict:
    per = {}
    for item, (tp, fp, fn) in c.items():
        p, r, f = _prf(tp, fp, fn)
        per[item] = {"precision": p, "recall": r, "f1": f, "support": tp + fn, "tp": tp, "fp": fp, "fn": fn}
    supported = [v["f1"] for v in per.values() if v["support"] > 0]
    tp = sum(v[0] for v in c.values()); fp = sum(v[1] for v in c.values()); fn = sum(v[2] for v in c.values())
    return {"items": per, "micro_f1": _prf(tp, fp, fn)[2],
            "macro_f1": sum(supported) / len(supported) if supported else 0.0,
            "items_with_support": len(supported)}


def score(rows: list[dict], preds: list[list[str]], boot: int = 1000, seed: int = 7) -> dict:
    if len(rows) != len(preds):
        raise ValueError("one prediction list per sentence")
    docs = sorted({r["doc_id"] for r in rows})
    out = {"documents": len(docs), "sentences": len(rows)}
    rng = random.Random(seed)
    for level in ("sentence", "document"):
        res = _summary(_counts(rows, preds, docs, level))
        draws = {"micro_f1": [], "macro_f1": []}
        for _ in range(boot):
            sample = [rng.choice(docs) for _ in docs]
            s = _summary(_counts(rows, preds, sample, level))
            draws["micro_f1"].append(s["micro_f1"]); draws["macro_f1"].append(s["macro_f1"])
        for k, v in draws.items():
            v.sort()
            res[f"{k}_ci95"] = [v[int(0.025 * boot)], v[int(0.975 * boot) - 1]]
        out[level] = res
    return out
