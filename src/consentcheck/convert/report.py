"""Per-item and per-source counts of converted units, and the checklist items no source reaches."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import yaml

from consentcheck.convert.schema import load_crosswalk, read_jsonl

SOURCES = ("c3pa", "opp115", "mapp")


def checklist_ids(checklist: dict) -> dict[str, list[str]]:
    dpdp = [i["id"] for i in checklist["items"]]
    return {
        "dpdp": dpdp,
        "gdpr": [i["id"] for i in checklist["gdpr_items"]["items"]],
        "ccpa": [i["id"] for i in checklist["ccpa_items"]["items"]],
    }


def mapped_ids(cw: dict) -> dict[str, set[str]]:
    """Every item id the crosswalk can produce, by source."""
    out = {s: set() for s in SOURCES}
    for spec in cw["c3pa"]["labels"].values():
        out["c3pa"].add(spec["ccpa"])
        if spec["relation"] != "none":
            out["c3pa"].update(spec["dpdp"])
    for s in ("opp115", "mapp"):
        out[s].update(r["item"] for r in cw[s]["rules"])
    return out


def validate(cw: dict, checklist: dict) -> list[str]:
    """Problems found when the crosswalk is held against the checklist (empty when consistent)."""
    ids = checklist_ids(checklist)
    known = set(ids["dpdp"]) | set(ids["ccpa"])
    problems = []
    for source, items in mapped_ids(cw).items():
        for item in sorted(items - known):
            problems.append(f"{source}: item {item} is not in the checklist")
    table = {row["label"]: row for row in checklist["c3pa"]["labels"]}
    for name, spec in cw["c3pa"]["labels"].items():
        row = table.get(spec["label"])
        if row is None:
            problems.append(f"c3pa: label {spec['label']} is not in the checklist table")
        elif (row["ccpa"], sorted(row["dpdp"]), row["relation"]) != (spec["ccpa"], sorted(spec["dpdp"]), spec["relation"]):
            problems.append(f"c3pa: {spec['label']} ({name}) differs from the checklist table")
    return problems


def count(out_dir: Path) -> dict:
    stats: dict = {}
    for source in SOURCES:
        path = out_dir / f"{source}.jsonl"
        if not path.exists():
            continue
        s = {"units": 0, "labelled_units": 0, "documents": set(), "sites": set(), "items": defaultdict(lambda: defaultdict(int)),
             "item_docs": defaultdict(set), "item_sites": defaultdict(set)}
        for u in read_jsonl(path):
            s["units"] += 1
            s["labelled_units"] += bool(u["labelled"])
            s["documents"].add(u["doc"])
            s["sites"].add(u["site"])
            for item, e in u["items"].items():
                row = s["items"][item]
                row["units"] += 1
                row["relation"] = e["relation"]
                if e["votes"] is not None:
                    row["voted"] = True
                    row["units_2plus_votes"] += e["votes"] >= 2
                if e["detail"] == "generic":
                    row["generic"] += 1
                s["item_docs"][item].add(u["doc"])
        stats[source] = {
            "units": s["units"], "labelled_units": s["labelled_units"], "documents": len(s["documents"]),
            "items": {i: {**dict(v), "documents": len(s["item_docs"][i])} for i, v in sorted(s["items"].items())},
        }
    return stats


def coverage(out_dir: Path, checklist_path: Path) -> dict:
    cw = load_crosswalk()
    checklist = yaml.safe_load(Path(checklist_path).read_text(encoding="utf-8"))
    ids = checklist_ids(checklist)
    problems = validate(cw, checklist)
    mapped = mapped_ids(cw)
    reachable = set().union(*mapped.values())
    stats = count(out_dir)
    return {
        "problems": problems,
        "sources": stats,
        "dpdp_items_with_source": sorted(i for i in ids["dpdp"] if i in reachable),
        "dpdp_items_without_source": [i for i in ids["dpdp"] if i not in reachable],
        "ccpa_items_without_source": [i for i in ids["ccpa"] if i not in reachable],
    }


def to_markdown(cov: dict) -> str:
    lines = ["# Transfer data: units per checklist item", ""]
    if cov["problems"]:
        lines += ["Crosswalk problems:", *[f"- {p}" for p in cov["problems"]], ""]
    for source, s in cov["sources"].items():
        lines += [f"## {source}", "", f"{s['units']} units from {s['documents']} documents; {s['labelled_units']} carry a source label.", "",
                  "| Item | Relation | Units | Units with 2+ votes | Generic | Documents |", "|---|---|---|---|---|---|"]
        for item, r in s["items"].items():
            votes = r.get("units_2plus_votes", 0) if r.get("voted") else "n/a"
            lines.append(f"| {item} | {r['relation']} | {r['units']} | {votes} | {r.get('generic', 0)} | {r['documents']} |")
        lines.append("")
    lines += ["## No source equivalent", "",
              "DPDP items: " + ", ".join(cov["dpdp_items_without_source"]), "",
              "California items: " + (", ".join(cov["ccpa_items_without_source"]) or "none"), ""]
    return "\n".join(lines)


def run(out_dir: Path, checklist_path: Path) -> dict:
    cov = coverage(out_dir, checklist_path)
    (out_dir / "coverage.json").write_text(json.dumps(cov, indent=2) + "\n", encoding="utf-8")
    (out_dir / "coverage.md").write_text(to_markdown(cov), encoding="utf-8")
    return cov
