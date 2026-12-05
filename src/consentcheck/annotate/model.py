"""Building annotation files and filling in what the guideline fixes.

Nothing here produces a judgement. A blank file has no labels; the only values written for the annotator are the
fixed na of items not labelled in the kind of document (guideline 5.2), absent for an item with no tagged sentence
(5.1 step 3) and the evidence list, which is the annotator's own tagged sentences (5.1 step 6). present and partial
are never filled in."""

from __future__ import annotations

from consentcheck.annotate.library import Loaded, segmenter_id
from consentcheck.annotate.spec import ALSO_RECORD, DOC_FORMAT, NA_RULE_ITEMS, SITE_FORMAT, Spec


def blank_item(item_id: str) -> dict:
    return {"item_id": item_id, "value": "", "evidence": [], "scope": "all",
            "also_record": {k: "" for k in ALSO_RECORD.get(item_id, ())}, "note": ""}


def new_document(loaded: Loaded, spec: Spec, round_: str, annotator: str, guideline: str) -> dict:
    m = loaded.meta
    items = []
    for item in spec.labelled():
        entry = blank_item(item.id)
        if not spec.applies(item.id, m.kind):
            entry["value"], entry["note"] = "na", f"fixed: {m.kind}"
        items.append(entry)
    return {
        "format": DOC_FORMAT, "round": round_, "guideline_version": guideline, "checklist_version": spec.version,
        "annotator": annotator,
        "doc": {"doc_id": m.doc_id, "domain": m.domain, "url": m.url, "kind": m.kind, "language": m.language,
                "snapshot": m.snapshot, "fetched_at": m.fetched_at, "wayback_id": m.wayback_id,
                "text_sha256": m.sha256, "segmenter": segmenter_id()},
        "status": "in_progress", "started_at": None, "finished_at": None, "minutes": 0,
        "segments": [{"seg_id": s.seg_id, "start": s.start, "end": s.end, "items": [], "tags": [], "flags": [], "note": ""}
                     for s in loaded.segments],
        "items": items,
        "doc_flags": {"extraction_problem": False, "hidden_email": False, "note": ""},
        "hesitations": [],
    }


def tagged_segments(annotation: dict) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for seg in annotation.get("segments", []):
        for item_id in seg.get("items", []):
            out.setdefault(item_id, []).append(seg["seg_id"])
    return out


def prefill_document(annotation: dict, spec: Spec) -> dict:
    """Fill empty document fields from the annotator's own sentence labels. Typed values are never changed."""
    kind = annotation["doc"]["kind"]
    tagged = tagged_segments(annotation)
    for entry in annotation["items"]:
        iid = entry["item_id"]
        if iid not in spec.items:
            continue
        if not entry.get("value"):
            if not spec.applies(iid, kind):
                entry["value"], entry["note"] = "na", entry.get("note") or f"fixed: {kind}"
            elif not tagged.get(iid) and iid not in NA_RULE_ITEMS:
                entry["value"] = "absent"
        if entry.get("value") in ("", "present", "partial") and not entry.get("evidence"):
            entry["evidence"] = list(tagged.get(iid, []))
    return annotation


def new_site(domain: str, snapshot: str | None, doc_ids: list[str], spec: Spec, round_: str, annotator: str,
             guideline: str) -> dict:
    return {
        "format": SITE_FORMAT, "round": round_, "guideline_version": guideline, "annotator": annotator,
        "domain": domain, "snapshot": snapshot, "doc_ids": doc_ids,
        "items": [{**blank_item(i), "evidence": []} for i in spec.site_items],
    }


def prefill_site(site: dict, documents: dict[str, dict]) -> dict:
    """Same idea for a site label: candidates are the annotator's own tagged sentences in the site's documents."""
    for entry in site["items"]:
        iid = entry["item_id"]
        pairs = [{"doc_id": d, "seg_id": s} for d in site["doc_ids"] for s in tagged_segments(documents.get(d, {})).get(iid, [])]
        if not entry.get("value") and not pairs:
            entry["value"] = "absent"
        if entry.get("value") in ("", "present", "partial") and not entry.get("evidence"):
            entry["evidence"] = pairs
    return site
