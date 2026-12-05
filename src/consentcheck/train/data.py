"""Training files for the encoder: an unlabelled corpus, transfer examples and gold sentences."""

from __future__ import annotations

import hashlib
import json
import random
import re
from collections.abc import Iterable, Iterator
from pathlib import Path

from consentcheck.annotate.library import DocLibrary
from consentcheck.train import SENTENCE_ITEMS

MIN_CHARS = 400


def write_jsonl(path: Path, rows: Iterable[dict]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            n += 1
    return n


def read_jsonl(path: Path) -> Iterator[dict]:
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def _site_of(path: Path, root: Path) -> str:
    """Texts sit at <root>/<site>/policy-*.txt or <root>/<snapshot>/<site>/policy-*.txt."""
    parts = path.relative_to(root).parts
    return parts[-2]


def corpus(roots: list[Path], exclude_sites: set[str]) -> Iterator[dict]:
    """Every distinct policy text under the roots, one record per text, leaving out the excluded sites."""
    seen: set[str] = set()
    for root in roots:
        for path in sorted(root.rglob("policy-*.txt")):
            site = _site_of(path, root)
            if site in exclude_sites:
                continue
            text = path.read_text(encoding="utf-8", errors="replace").strip()
            text = re.sub(r"[ \t]+", " ", text)
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            if len(text) < MIN_CHARS or digest in seen:
                continue
            seen.add(digest)
            yield {"site": site, "source": str(path.relative_to(root).parent), "sha256": digest, "text": text}


def reachable(converted: Path) -> dict[str, set[str]]:
    """Per source, the sentence items its crosswalk can reach, read from coverage.json."""
    cov = json.loads((converted / "coverage.json").read_text(encoding="utf-8"))
    return {source: {i for i in info.get("items", {}) if i in SENTENCE_ITEMS}
            for source, info in cov["sources"].items()}


def _positive(entry: dict, annotators: int | None) -> bool:
    votes = entry.get("votes")
    if votes is None or not annotators or annotators < 2:
        return True
    return votes >= 2


def transfer(converted: Path, negatives_per_positive: float = 2.0, seed: int = 13) -> Iterator[dict]:
    """Sentence or segment examples from the converted corpora. `mask` lists the items the source can speak to;
    the loss ignores the others. Units with no reachable item are kept as negatives, sampled down."""
    rng = random.Random(seed)
    reach = reachable(converted)
    for source in sorted(reach):
        items = reach[source]
        if not items:
            continue
        pos, neg = [], []
        for rec in read_jsonl(converted / f"{source}.jsonl"):
            labels = sorted(i for i, e in rec.get("items", {}).items()
                            if i in items and _positive(e, rec.get("annotators")))
            row = {"source": source, "site": rec.get("site", ""), "text": rec["text"], "labels": labels,
                   "mask": sorted(items)}
            (pos if labels else neg).append(row)
        rng.shuffle(neg)
        keep = neg[: int(len(pos) * negatives_per_positive)]
        rows = pos + keep
        rng.shuffle(rows)
        yield from rows


def gold(annotations: Path, library: DocLibrary, split_of: dict[str, str]) -> Iterator[dict]:
    """One record per sentence of every complete annotation file, with the annotator's items."""
    for path in sorted(annotations.glob("*.json")):
        ann = json.loads(path.read_text(encoding="utf-8"))
        if ann.get("status") != "complete":
            continue
        doc_id = ann["doc"]["doc_id"]
        loaded = library.load(doc_id)
        by_id = {s.seg_id: s for s in loaded.segments}
        site = ann["doc"]["domain"]
        for seg in ann["segments"]:
            s = by_id.get(seg["seg_id"])
            if s is None:
                raise ValueError(f"{path.name}: {seg['seg_id']} is not a segment of {doc_id}")
            yield {"doc_id": doc_id, "site": site, "split": split_of.get(site, ""), "seg_id": s.seg_id,
                   "heading": " > ".join(s.heading_path), "text": s.text,
                   "labels": sorted(i for i in seg["items"] if i in SENTENCE_ITEMS)}
