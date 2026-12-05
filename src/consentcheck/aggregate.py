"""Sentence matches to item labels, following the checklist rules.

For an item with phrase groups, group 0 is the anchor. No anchor match means absent. Every other
group must also match, within `window` sentences of an anchor match (anywhere when no window is set),
for the item to be present. Some but not all means partial. Language items look at the document language.
Manual items are beyond M0 and are reported as unknown."""

from __future__ import annotations

from consentcheck.checklist import Checklist, Item
from consentcheck.rules import METHOD_ID, match_item
from consentcheck.types import Document, ItemLabel, Segment

MAX_EVIDENCE_PER_GROUP = 3
RANK = {"present": 2, "partial": 1, "absent": 0, "na": -1, "unknown": -1}


def label_item(item: Item, doc: Document, segments: list[Segment]) -> ItemLabel:
    if item.kind == "manual":
        return ItemLabel(doc.doc_id, item.id, "unknown", [], METHOD_ID)
    if item.kind == "language":
        value = "present" if doc.language in item.languages else "absent"
        return ItemLabel(doc.doc_id, item.id, value, [], METHOD_ID)

    matches = match_item(item, segments)
    anchor = matches[0]
    if not anchor:
        return ItemLabel(doc.doc_id, item.id, "absent", [], METHOD_ID)

    evidence = list(anchor[:MAX_EVIDENCE_PER_GROUP])
    satisfied = 1
    for hits in matches[1:]:
        near = [h for h in hits if item.window is None or any(abs(h - a) <= item.window for a in anchor)]
        if near:
            satisfied += 1
            evidence.extend(near[:MAX_EVIDENCE_PER_GROUP])
    value = "present" if satisfied == len(matches) else "partial"
    seg_ids = [segments[i].seg_id for i in sorted(set(evidence))]
    return ItemLabel(doc.doc_id, item.id, value, seg_ids, METHOD_ID)


def label_document(checklist: Checklist, doc: Document, segments: list[Segment]) -> list[ItemLabel]:
    return [label_item(item, doc, segments) for item in checklist.items]


def combine(labels_by_doc: dict[str, list[ItemLabel]]) -> dict[str, ItemLabel]:
    """Best label per item over several documents of one site (present > partial > absent)."""
    best: dict[str, ItemLabel] = {}
    for labels in labels_by_doc.values():
        for lab in labels:
            if lab.item_id not in best or RANK[lab.value] > RANK[best[lab.item_id].value]:
                best[lab.item_id] = lab
    return best
