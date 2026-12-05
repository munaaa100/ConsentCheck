"""The validator: the 13 rules of docs/annotation.md section 12.3, applied to document and site files.

Rules 7 and 9 compare an annotator's labels with each other. Nothing here suggests a label."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from consentcheck.annotate.library import DocLibrary, sha256_text
from consentcheck.annotate.spec import (
    ALSO_RECORD, ALSO_RECORD_CHOICES, DOC_FORMAT, FLAGS, HESITATION_TYPES, NA_RULE_ITEMS, NOT_LABELLED, SCOPES,
    SITE_FORMAT, STATUSES, TAGS, VALUES, Spec,
)
from consentcheck.types import DOC_KINDS

SEG_ID = re.compile(r"^s\d{4}$")
UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


@dataclass(slots=True)
class Issue:
    rule: int
    level: str  # "error" or "warning"
    where: str
    message: str

    def __str__(self) -> str:
        return f"{self.level} rule {self.rule}: {self.where}: {self.message}" if self.rule else f"{self.level}: {self.where}: {self.message}"


class _Report:
    def __init__(self) -> None:
        self.issues: list[Issue] = []

    def error(self, rule: int, where: str, message: str) -> None:
        self.issues.append(Issue(rule, "error", where, message))

    def warn(self, rule: int, where: str, message: str) -> None:
        self.issues.append(Issue(rule, "warning", where, message))


def errors(issues: list[Issue]) -> list[Issue]:
    return [i for i in issues if i.level == "error"]


def _is_str(v: object) -> bool:
    return isinstance(v, str)


def _number(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0


def _utc(v: object) -> bool:
    if not (isinstance(v, str) and UTC.match(v)):
        return False
    try:
        datetime.strptime(v, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


def validate_document(data: object, spec: Spec, library: DocLibrary | None = None) -> list[Issue]:
    r = _Report()
    if not _check_shape(data, r):
        return r.issues
    assert isinstance(data, dict)
    doc, segments, items = data["doc"], data["segments"], data["items"]
    kind, complete = doc["kind"], data["status"] == "complete"

    if data["checklist_version"] != spec.version:
        r.warn(1, "checklist_version", f"file says {data['checklist_version']!r}, the checklist in use is {spec.version!r}")

    loaded = None
    if library is not None and doc["doc_id"] in library.docs:
        loaded = library.load(doc["doc_id"])
    # rule 2
    if loaded is None:
        r.warn(2, "doc.text_sha256", "the text of this document is not available, so the hash and the offsets were not checked")
    elif sha256_text(loaded.text) != doc["text_sha256"]:
        r.error(2, "doc.text_sha256", "does not match the text held for this document")

    _check_segments(r, segments, spec, kind, loaded if loaded and sha256_text(loaded.text) == doc["text_sha256"] else None)
    seg_items = {s["seg_id"]: set(s["items"]) for s in segments if isinstance(s.get("seg_id"), str)}
    tagged: dict[str, list[str]] = {}
    for s in segments:
        for iid in s["items"]:
            tagged.setdefault(iid, []).append(s["seg_id"])

    # rule 5: one label for each item but the measures
    expected = [i.id for i in spec.labelled()]
    seen: dict[str, dict] = {}
    for n, entry in enumerate(items):
        iid = entry["item_id"]
        where = f"items[{n}] {iid}"
        if iid not in spec.items:
            r.error(4, where, "unknown item id")
        elif iid in NOT_LABELLED:
            r.error(4, where, f"{iid} is a measure and is never labelled")
        elif iid in seen:
            r.error(5, where, "more than one label for this item")
        else:
            seen[iid] = entry
    for iid in expected:
        if iid not in seen:
            (r.error if complete else r.warn)(5, iid, "no label for this item")

    for iid, entry in seen.items():
        _check_item(r, entry, f"item {iid}", iid, spec, kind, complete, seg_items, tagged.get(iid, []))
    by_value = {iid: e["value"] for iid, e in seen.items()}
    if by_value.get("D15") == "na" and by_value.get("D11") not in ("na", ""):
        r.error(8, "D15", "na only when D11 is na")

    # rule 12
    if complete:
        if not _utc(data["finished_at"]):
            r.error(12, "finished_at", "a complete file needs finished_at as a UTC time")
        if not _number(data["minutes"]) or data["minutes"] <= 0:
            r.error(12, "minutes", "a complete file needs the active minutes (more than 0)")
        if not _utc(data["started_at"]):
            r.error(12, "started_at", "a complete file needs started_at as a UTC time")
        elif _utc(data["finished_at"]) and data["finished_at"] < data["started_at"]:
            r.error(12, "finished_at", "is before started_at")
    else:
        for key in ("started_at", "finished_at"):
            if data[key] is not None and not _utc(data[key]):
                r.error(1, key, "must be null or a UTC time like 2026-12-06T04:30:00Z")
    for n, h in enumerate(data["hesitations"]):
        if h["type"] not in HESITATION_TYPES:
            r.warn(1, f"hesitations[{n}]", f"type {h['type']!r} is not one of {', '.join(HESITATION_TYPES)}")
    return r.issues


def _check_shape(data: object, r: _Report) -> bool:
    """Rule 1 for a document file. Returns False when the rest cannot be checked."""
    if not isinstance(data, dict):
        r.error(1, "file", "the top level must be an object")
        return False
    if data.get("format") != DOC_FORMAT:
        r.error(1, "format", f"expected {DOC_FORMAT!r}, got {data.get('format')!r}")
        return False
    start = len(r.issues)
    for key, test, what in (
        ("round", _is_str, "a string"), ("guideline_version", _is_str, "a string"),
        ("checklist_version", _is_str, "a string"), ("annotator", _is_str, "a string"),
        ("doc", lambda v: isinstance(v, dict), "an object"), ("status", lambda v: v in STATUSES, f"one of {', '.join(STATUSES)}"),
        ("started_at", lambda v: v is None or _is_str(v), "a string or null"),
        ("finished_at", lambda v: v is None or _is_str(v), "a string or null"),
        ("minutes", lambda v: v is None or _number(v), "a number or null"),
        ("segments", lambda v: isinstance(v, list), "a list"), ("items", lambda v: isinstance(v, list), "a list"),
        ("doc_flags", lambda v: isinstance(v, dict), "an object"), ("hesitations", lambda v: isinstance(v, list), "a list"),
    ):
        if key not in data:
            r.error(1, key, "missing")
        elif not test(data[key]):
            r.error(1, key, f"must be {what}")
    if len(r.issues) > start:
        return False
    doc = data["doc"]
    for key in ("doc_id", "domain", "url", "kind", "language", "fetched_at", "text_sha256", "segmenter"):
        if not _is_str(doc.get(key)):
            r.error(1, f"doc.{key}", "missing or not a string")
    for key in ("snapshot", "wayback_id"):
        if key not in doc or not (doc[key] is None or _is_str(doc[key])):
            r.error(1, f"doc.{key}", "must be a string or null")
    if _is_str(doc.get("kind")) and doc["kind"] not in DOC_KINDS:
        r.error(1, "doc.kind", f"must be one of {', '.join(DOC_KINDS)}")
    for n, s in enumerate(data["segments"]):
        ok = isinstance(s, dict) and _is_str(s.get("seg_id")) and all(
            isinstance(s.get(k), int) and not isinstance(s.get(k), bool) for k in ("start", "end")
        ) and all(isinstance(s.get(k), list) and all(_is_str(x) for x in s[k]) for k in ("items", "tags", "flags")) and _is_str(s.get("note"))
        if not ok:
            r.error(1, f"segments[{n}]", "needs seg_id, integer start and end, lists items, tags and flags, and a note")
    for n, e in enumerate(data["items"]):
        ok = isinstance(e, dict) and _is_str(e.get("item_id")) and _is_str(e.get("value")) and isinstance(e.get("evidence"), list) \
            and _is_str(e.get("scope")) and isinstance(e.get("also_record"), dict) and _is_str(e.get("note")) \
            and all(_is_str(x) for x in e["evidence"] if isinstance(e.get("evidence"), list)) \
            and all(_is_str(v) for v in e["also_record"].values())
        if not ok:
            r.error(1, f"items[{n}]", "needs item_id, value, a list evidence, scope, an object also_record and a note")
    for key in ("extraction_problem", "hidden_email"):
        if not isinstance(data["doc_flags"].get(key), bool):
            r.error(1, f"doc_flags.{key}", "must be true or false")
    if not _is_str(data["doc_flags"].get("note")):
        r.error(1, "doc_flags.note", "must be a string")
    for n, h in enumerate(data["hesitations"]):
        if not (isinstance(h, dict) and all(_is_str(h.get(k)) for k in ("ref", "type", "text"))):
            r.error(1, f"hesitations[{n}]", "needs ref, type and text as strings")
    return len(r.issues) == start


def _check_segments(r: _Report, segments: list[dict], spec: Spec, kind: str, loaded) -> None:
    length = len(loaded.text) if loaded else None
    prev_end = 0
    ids: set[str] = set()
    for n, s in enumerate(segments):
        where = f"segment {s['seg_id']}"
        if not SEG_ID.match(s["seg_id"]) or s["seg_id"] in ids:
            r.error(3, where, "seg_id must look like s0000 and be unique")
        ids.add(s["seg_id"])
        if s["seg_id"] != f"s{n:04d}":
            r.error(3, where, f"segments must be in order; position {n} should be s{n:04d}")
        if not 0 <= s["start"] < s["end"]:
            r.error(3, where, "start must be before end and not negative")
        if s["start"] < prev_end:
            r.error(3, where, "overlaps the segment before it")
        prev_end = max(prev_end, s["end"])
        if length is not None and s["end"] > length:
            r.error(3, where, f"ends at {s['end']}, after the end of the text ({length})")
        # rule 4
        for iid in s["items"]:
            if iid not in spec.items:
                r.error(4, where, f"unknown item id {iid!r}")
            elif iid in NOT_LABELLED:
                r.error(4, where, f"{iid} is never labelled")
            elif not spec.applies(iid, kind):
                r.error(4, where, f"{iid} is not labelled in a {kind}")
        for tag in s["tags"]:
            if tag not in TAGS:
                r.error(4, where, f"unknown tag {tag!r}")
        for flag in s["flags"]:
            if flag not in FLAGS:
                r.error(4, where, f"unknown flag {flag!r}")
    if loaded is not None:
        want = [(g.seg_id, g.start, g.end) for g in loaded.segments]
        have = [(s["seg_id"], s["start"], s["end"]) for s in segments]
        if want != have:
            bad = next((i for i, (a, b) in enumerate(zip(want, have)) if a != b), min(len(want), len(have)))
            message = f"does not match the segmenter's offsets for this text (first difference at position {bad}; {len(have)} segments in the file, {len(want)} from the segmenter)"
            if loaded.headings_known:
                r.error(3, "segments", message)
            else:
                r.warn(3, "segments", message + "; the headings of the original extraction are not available, so this may be harmless")


def _check_item(r: _Report, entry: dict, where: str, iid: str, spec: Spec, kind: str, complete: bool,
                seg_items: dict[str, set[str]], tagged: list[str]) -> None:
    value, evidence = entry["value"], entry["evidence"]
    if value == "":
        (r.error if complete else r.warn)(5, where, "no value yet")
    elif value not in VALUES:
        r.error(5, where, f"value {value!r} is not one of {', '.join(VALUES)}")
    # rule 6
    if value in ("present", "partial") and not evidence:
        r.error(6, where, f"{value} needs at least one evidence sentence")
    if value == "absent" and evidence:
        r.error(6, where, "absent has no evidence")
    # rule 7
    if len(set(evidence)) != len(evidence):
        r.error(7, where, "an evidence sentence is listed twice")
    for seg_id in evidence:
        if seg_id not in seg_items:
            r.error(7, where, f"evidence {seg_id} is not a segment of this document")
        elif iid not in seg_items[seg_id]:
            r.error(7, where, f"evidence {seg_id} is not tagged {iid}")
    # rule 8
    applies = spec.applies(iid, kind)
    if value == "na" and applies and iid not in NA_RULE_ITEMS:
        r.error(8, where, f"na is allowed here only for items outside a {kind} and for D11 and D15")
    if value in ("present", "partial", "absent") and not applies:
        r.error(8, where, f"{iid} is not labelled in a {kind}, so its label is na")
    # rule 9
    if value == "absent" and tagged:
        shown = ", ".join(tagged[:5]) + (" ..." if len(tagged) > 5 else "")
        r.error(9, where, f"absent, but tagged {iid} in {shown}; the label must be at least partial")
    # rule 10
    if entry["scope"] not in SCOPES:
        r.error(10, where, f"scope {entry['scope']!r} is not one of {', '.join(SCOPES)}")
    elif entry["scope"] == "other_region_only" and value != "partial":
        r.error(10, where, "scope other_region_only is allowed only with partial")
    # rule 11
    known = ALSO_RECORD.get(iid, ())
    for key, text in entry["also_record"].items():
        if key not in known:
            r.error(11, where, f"also_record key {key!r} is not known for {iid}" + (f" (known: {', '.join(known)})" if known else ""))
        elif text and (iid, key) in ALSO_RECORD_CHOICES and text not in ALSO_RECORD_CHOICES[(iid, key)]:
            r.warn(11, where, f"{key} {text!r} is not one of {', '.join(ALSO_RECORD_CHOICES[(iid, key)])}")


def validate_site(data: object, spec: Spec, documents: dict[str, dict] | None = None) -> list[Issue]:
    """`documents` maps doc_id to the same annotator's document files, to check the evidence pairs (rule 13)."""
    r = _Report()
    if not isinstance(data, dict):
        r.error(1, "file", "the top level must be an object")
        return r.issues
    if data.get("format") != SITE_FORMAT:
        r.error(1, "format", f"expected {SITE_FORMAT!r}, got {data.get('format')!r}")
        return r.issues
    for key in ("round", "guideline_version", "annotator", "domain"):
        if not _is_str(data.get(key)):
            r.error(1, key, "missing or not a string")
    if "snapshot" not in data or not (data["snapshot"] is None or _is_str(data["snapshot"])):
        r.error(1, "snapshot", "must be a string or null")
    doc_ids = data.get("doc_ids")
    if not (isinstance(doc_ids, list) and doc_ids and all(_is_str(d) for d in doc_ids)):
        r.error(1, "doc_ids", "must be a list of document ids with at least one")
        doc_ids = []
    if not isinstance(data.get("items"), list):
        r.error(1, "items", "must be a list")
        return r.issues
    if r.issues:
        return r.issues

    site_items = spec.site_items
    seen: set[str] = set()
    for n, e in enumerate(data["items"]):
        ok = isinstance(e, dict) and _is_str(e.get("item_id")) and _is_str(e.get("value")) and isinstance(e.get("evidence"), list) \
            and _is_str(e.get("scope")) and isinstance(e.get("also_record"), dict) and _is_str(e.get("note")) \
            and all(isinstance(p, dict) and _is_str(p.get("doc_id")) and _is_str(p.get("seg_id")) for p in e["evidence"]) \
            and all(_is_str(v) for v in e["also_record"].values())
        if not ok:
            r.error(1, f"items[{n}]", "needs item_id, value, evidence as {doc_id, seg_id} pairs, scope, also_record and note")
            continue
        iid = e["item_id"]
        where = f"site item {iid}"
        if iid not in site_items:
            r.error(13, where, f"not a site-level item (site items: {', '.join(site_items)})")
            continue
        if iid in seen:
            r.error(13, where, "more than one entry for this item")
        seen.add(iid)
        if e["value"] not in VALUES or e["value"] == "na":
            r.error(5, where, f"value {e['value']!r} must be present, partial or absent")
        if e["value"] in ("present", "partial") and not e["evidence"]:
            r.error(6, where, f"{e['value']} needs at least one evidence pair")
        if e["value"] == "absent" and e["evidence"]:
            r.error(6, where, "absent has no evidence")
        if e["scope"] not in SCOPES:
            r.error(10, where, f"scope {e['scope']!r} is not one of {', '.join(SCOPES)}")
        elif e["scope"] == "other_region_only" and e["value"] != "partial":
            r.error(10, where, "scope other_region_only is allowed only with partial")
        known = ALSO_RECORD.get(iid, ())
        for key in e["also_record"]:
            if key not in known:
                r.error(11, where, f"also_record key {key!r} is not known for {iid}")
        pairs = [(p["doc_id"], p["seg_id"]) for p in e["evidence"]]
        if len(set(pairs)) != len(pairs):
            r.error(13, where, "an evidence pair is listed twice")
        for doc_id, seg_id in pairs:
            if doc_id not in doc_ids:
                r.error(13, where, f"evidence document {doc_id} is not in doc_ids")
            elif documents is None or doc_id not in documents:
                r.warn(13, where, f"the document file of {doc_id} was not found, so {seg_id} was not checked")
            else:
                carriers = {s["seg_id"]: s["items"] for s in documents[doc_id].get("segments", [])}
                if iid not in carriers.get(seg_id, ()):
                    r.error(13, where, f"{doc_id} {seg_id} does not exist or is not tagged {iid}")
        if e["value"] == "absent" and documents:
            hits = [d for d in doc_ids if any(iid in s.get("items", []) for s in documents.get(d, {}).get("segments", []))]
            if hits:
                r.warn(13, where, f"absent, but sentences of {', '.join(hits)} are tagged {iid}")
    for iid in site_items:
        if iid not in seen:
            r.error(13, iid, "a site file needs exactly one entry for this item")
    return r.issues


def validate_path(path: str | Path, spec: Spec, library: DocLibrary | None = None) -> dict[str, list[Issue]]:
    """Validate one file, or every .json file below a folder. Keys are the file paths."""
    path = Path(path)
    files = sorted(path.rglob("*.json")) if path.is_dir() else [path]
    results: dict[str, list[Issue]] = {}
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as err:
            results[str(f)] = [Issue(1, "error", "file", f"does not parse as UTF-8 JSON: {err}")]
            continue
        if isinstance(data, dict) and data.get("format") == SITE_FORMAT:
            results[str(f)] = validate_site(data, spec, _sibling_documents(f, data))
        else:
            results[str(f)] = validate_document(data, spec, library)
    return results


def _sibling_documents(site_file: Path, site: dict) -> dict[str, dict]:
    folder = site_file.parent.parent if site_file.parent.name == "sites" else site_file.parent
    docs: dict[str, dict] = {}
    for doc_id in site.get("doc_ids", []) if isinstance(site.get("doc_ids"), list) else []:
        candidate = folder / f"{doc_id}.json"
        if isinstance(doc_id, str) and candidate.is_file():
            try:
                docs[doc_id] = json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                pass
    return docs
