"""OPP-115: segments of the sanitised policies, labelled by the practices the three annotators recorded.

Each annotator saw every segment, so votes run from 0 to 3. A unit is the whole segment (the labels belong to the
segment, not to a sentence in it).
"""

from __future__ import annotations

import csv
import html
import json
import re
from collections import Counter
from pathlib import Path

from consentcheck.convert.schema import add_vote, load_crosswalk, normalise, unit_record, write_jsonl, write_manifest

UNSET = {"not-selected", "Not selected", "null", None}


def segment_text(raw: str) -> str:
    text = re.sub(r"<\s*br\s*/?>", " ", raw, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return normalise(html.unescape(text))


def practice_values(attrs: dict) -> dict[str, str]:
    out = {}
    for name, body in attrs.items():
        value = body.get("value") if isinstance(body, dict) else None
        out[name] = "not-selected" if value in UNSET else value
    return out


def rule_hits(category: str, values: dict[str, str], rules: list[dict]) -> list[tuple[dict, str | None]]:
    hits = []
    for rule in rules:
        if rule["category"] != category:
            continue
        if any(values.get(attr, "Unspecified") not in allowed for attr, allowed in rule.get("require", {}).items()):
            continue
        if any(values.get(attr, "Unspecified") in banned for attr, banned in rule.get("exclude", {}).items()):
            continue
        detail = None
        if rule.get("detail"):
            generic = any(values.get(attr, "Unspecified") in vals for attr, vals in rule["detail"].items())
            detail = "generic" if generic else "specific"
        hits.append((rule, detail))
    return hits


def convert_policy(name: str, annotation_rows: list[list[str]], segments: list[str], rules: list[dict]) -> list[dict]:
    annotators = {r[2] for r in annotation_rows}
    per_segment: dict[int, dict] = {}
    for r in annotation_rows:
        seg, category = int(r[4]), r[5]
        slot = per_segment.setdefault(seg, {"items": {}, "unmapped": []})
        values = practice_values(json.loads(r[6]))
        hits = rule_hits(category, values, rules)
        for rule, detail in hits:
            add_vote(slot["items"], rule["item"], rule["relation"], rule["id"], r[2], detail)
        if not hits:
            slot["unmapped"].append(category)
    policy_id, _, site = name.partition("_")
    out = []
    for i, raw in enumerate(segments):
        text = segment_text(raw)
        if not text:
            continue
        slot = per_segment.get(i, {"items": {}, "unmapped": []})
        out.append(unit_record("opp115", name, site, "segment", f"{name}#{i}", text, slot["items"],
                               slot["unmapped"], len(annotators), policy_id=policy_id))
    return out


def convert(raw: Path, out_dir: Path, crosswalk_path: Path | None = None) -> dict:
    cw = load_crosswalk(crosswalk_path)
    rules = cw["opp115"]["rules"]
    root = raw / "OPP-115"
    units, docs = [], 0
    categories = Counter()
    for f in sorted((root / "annotations").glob("*.csv")):
        with f.open(encoding="utf-8", newline="") as fh:
            rows = list(csv.reader(fh))
        categories.update(r[5] for r in rows)
        segments = (root / "sanitized_policies" / f"{f.stem}.html").read_text(encoding="utf-8").split("|||")
        units.extend(convert_policy(f.stem, rows, segments, rules))
        docs += 1
    n = write_jsonl(out_dir / "opp115.jsonl", units)
    counts = {"documents": docs, "units": n, "practice_category_counts": dict(categories)}
    return write_manifest(out_dir, "opp115", cw, counts, {"annotations": "raw annotations, three annotators per policy"})
