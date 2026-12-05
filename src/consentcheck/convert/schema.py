"""The converted-unit record and the helpers shared by the three converters."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import yaml

CROSSWALK_PATH = Path(__file__).with_name("crosswalk.yaml")
CONVERTER_VERSION = "1"


def load_crosswalk(path: Path | None = None) -> dict:
    return yaml.safe_load((path or CROSSWALK_PATH).read_text(encoding="utf-8"))


def file_sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def add_vote(items: dict, item: str, relation: str, source_label: str, voter, detail: str | None = None) -> None:
    """Record that `voter` (an annotator id, or None for consolidated data) put the unit under `item`."""
    entry = items.setdefault(item, {"relation": relation, "source_labels": set(), "voters": set(), "detail": detail})
    entry["source_labels"].add(source_label)
    if voter is not None:
        entry["voters"].add(voter)
    if detail == "generic":
        entry["detail"] = "generic"


def unit_record(source: str, doc: str, site: str, unit: str, unit_id: str, text: str, items: dict,
                unmapped: list[str], annotators: int | None, **meta) -> dict:
    out_items = {}
    for item, e in sorted(items.items()):
        out_items[item] = {
            "relation": e["relation"],
            "source_labels": sorted(e["source_labels"]),
            "votes": len(e["voters"]) if annotators else None,
            "detail": e["detail"],
        }
    return {
        "source": source, "doc": doc, "site": site, "unit": unit, "unit_id": unit_id, "text": text,
        "annotators": annotators, "items": out_items, "unmapped": sorted(set(unmapped)),
        "labelled": bool(out_items or unmapped), **meta,
    }


def write_jsonl(path: Path, records) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with path.open("w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
            n += 1
    return n


def read_jsonl(path: Path):
    with Path(path).open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def write_manifest(out_dir: Path, source: str, crosswalk: dict, counts: dict, extra: dict) -> dict:
    manifest = {
        "source": source,
        "converter_version": CONVERTER_VERSION,
        "crosswalk_sha256": file_sha256(CROSSWALK_PATH),
        "licence": crosswalk["sources"][source],
        "counts": counts,
        **extra,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"manifest-{source}.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest
