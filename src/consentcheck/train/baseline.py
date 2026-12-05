"""The rules baseline (M0) at sentence level: a sentence is predicted for an item when the item's anchor group (its
first phrase group) matches it, as in `aggregate.label_item`. A document then addresses the item exactly when M0's
document label is not absent."""

from __future__ import annotations

from consentcheck.checklist import load_checklist
from consentcheck.rules import match_group
from consentcheck.train import SENTENCE_ITEMS
from consentcheck.types import Segment


def predict(rows: list[dict]) -> list[list[str]]:
    checklist = load_checklist()
    items = [it for it in checklist.items if it.id in SENTENCE_ITEMS and it.groups]
    segs = [Segment(r["doc_id"], r["seg_id"], 0, 0, [], r["text"]) for r in rows]
    out: list[set[str]] = [set() for _ in rows]
    for item in items:
        for i in match_group(item.groups[0], segs):
            out[i].add(item.id)
    return [sorted(s) for s in out]
