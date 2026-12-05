"""MAPP (English): consolidated segment labels joined to the sanitised policy text.

The consolidated rows carry no annotator votes. Segment k is the k-th non-empty line of the policy text.
"""

from __future__ import annotations

import ast
import csv
from collections import Counter
from pathlib import Path

from consentcheck.convert.schema import add_vote, load_crosswalk, normalise, unit_record, write_jsonl, write_manifest


def rule_hit(rule: dict, categories: list[str], values: list[str]) -> str | None:
    """None when the rule does not fire, else the detail ('specific' or 'generic', or '' when not graded)."""
    if not set(categories) & set(rule["category"]):
        return None
    if set(rule.get("exclude", [])) & set(values):
        return None
    if "any_of" in rule:
        return "" if set(rule["any_of"]) & set(values) else None
    ignored = set(rule.get("ignore_values", []))
    hits = [v for v in values if v.startswith(rule["any_prefix"]) and v not in ignored]
    if not hits:
        return None
    generic = set(rule.get("generic_values", []))
    return "generic" if all(v in generic for v in hits) else "specific"


def convert_policy(name: str, rows: list[list[str]], segments: list[str], rules: list[dict]) -> list[dict]:
    policy_id, _, app = name.partition("_")
    out = []
    for r in rows:
        seg = int(r[1])
        if not (1 <= seg <= len(segments)):
            raise ValueError(f"{name}: segment {seg} has no text")
        categories, values = ast.literal_eval(r[2]), ast.literal_eval(r[4])
        items: dict = {}
        for rule in rules:
            detail = rule_hit(rule, categories, values)
            if detail is not None:
                add_vote(items, rule["item"], rule["relation"], rule["id"], None, detail or None)
        unmapped = [] if items else list(categories)
        out.append(unit_record("mapp", name, app, "segment", f"{name}#{seg}", normalise(segments[seg - 1]), items,
                               unmapped, None, policy_id=policy_id, source_split=r[5]))
    return out


def convert(raw: Path, out_dir: Path, crosswalk_path: Path | None = None) -> dict:
    cw = load_crosswalk(crosswalk_path)
    rules = cw["mapp"]["rules"]
    root = raw / "MAPP_Corpus"
    units, docs = [], 0
    categories = Counter()
    for f in sorted((root / "English_consolidation").glob("*.csv")):
        with f.open(encoding="utf-8", newline="") as fh:
            rows = list(csv.reader(fh))[1:]
        text = (root / "English_sanitized_policies" / f"{f.stem}.txt").read_text(encoding="utf-8")
        segments = [line for line in text.split("\n") if line.strip()]
        if len(segments) != len(rows):
            raise ValueError(f"{f.stem}: {len(segments)} text segments but {len(rows)} annotated rows")
        for r in rows:
            categories.update(ast.literal_eval(r[2]))
        units.extend(convert_policy(f.stem, rows, segments, rules))
        docs += 1
    units = [u for u in units if u["text"]]
    n = write_jsonl(out_dir / "mapp.jsonl", units)
    counts = {"documents": docs, "units": n, "practice_category_counts": dict(categories)}
    return write_manifest(out_dir, "mapp", cw, counts, {"language": "English only; the German half is not converted"})
