"""C3PA: annotated spans become sentences carrying the checklist items their label maps to.

Input is a checkout of the C3PA repository (Annotations/DB, Annotations/WS and, for negatives, Htmls/).
A span's sentences inherit the span's labels. With `html`, sentences of the policy page that no annotator
covered are added as unlabelled units; they are weak negatives, because annotators marked only the 12 mandates.
"""

from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from pathlib import Path

from consentcheck.convert.schema import (
    add_vote, load_crosswalk, normalise, unit_record, write_jsonl, write_manifest,
)
from consentcheck.segment import split_sentences

SHINGLE = 4
COVERED_SHARE = 0.5
MIN_UNIT_TOKENS = 3


def tokens(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def shingles(toks: list[str], k: int = SHINGLE) -> set[tuple[str, ...]]:
    return {tuple(toks[i:i + k]) for i in range(len(toks) - k + 1)}


def sentences_of(text: str) -> list[str]:
    return [text[s:e] for s, e in split_sentences(text)]


def read_annotations(path: Path) -> list[dict]:
    seen, rows = set(), []
    with path.open(encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            text = normalise(r["Text"])
            key = (r["RANumb"], text, r["Label"])
            if text and key not in seen:
                seen.add(key)
                rows.append({"ra": r["RANumb"], "text": text, "label": r["Label"]})
    return rows


def convert_doc(doc: str, rows: list[dict], labels: dict, html_text: str | None = None):
    """Returns (units, stats) for one policy. `doc` is like 'DB/12'."""
    annotators = len({r["ra"] for r in rows})
    by_sentence: dict[str, dict] = {}
    order: list[str] = []
    label_counts = Counter()
    for r in rows:
        label_counts[r["label"]] += 1
        for sent in sentences_of(r["text"]):
            if len(tokens(sent)) < MIN_UNIT_TOKENS:
                continue
            if sent not in by_sentence:
                by_sentence[sent] = {"items": {}, "unmapped": []}
                order.append(sent)
            slot = by_sentence[sent]
            spec = labels.get(r["label"])
            if spec is None:
                slot["unmapped"].append(r["label"])
                continue
            add_vote(slot["items"], spec["ccpa"], "equivalent", spec["label"], r["ra"])
            if spec["relation"] != "none":
                for d in spec["dpdp"]:
                    add_vote(slot["items"], d, spec["relation"], spec["label"], r["ra"])
    site = doc
    units = [
        unit_record("c3pa", doc, site, "sentence", f"{doc}#p{i}", sent, by_sentence[sent]["items"],
                    by_sentence[sent]["unmapped"], annotators)
        for i, sent in enumerate(order)
    ]
    stats = {"label_counts": label_counts, "annotators": annotators, "span_sentences": len(order)}
    if html_text is not None:
        neg, matched = weak_negatives(doc, site, order, html_text, annotators)
        units.extend(neg)
        stats["span_sentences_found_in_page"] = matched
        stats["negatives"] = len(neg)
    return units, stats


def weak_negatives(doc: str, site: str, span_sentences: list[str], html_text: str, annotators: int):
    covered = set()
    span_text = " ".join(span_sentences).lower()
    for s in span_sentences:
        covered |= shingles(tokens(s))
    page_shingles = shingles(tokens(html_text))
    matched = 0
    for s in span_sentences:
        sh = shingles(tokens(s))
        if sh and len(sh & page_shingles) / len(sh) >= COVERED_SHARE:
            matched += 1
    out = []
    for i, sent in enumerate(sentences_of(html_text)):
        sent = normalise(sent)
        toks = tokens(sent)
        if len(toks) < MIN_UNIT_TOKENS:
            continue
        sh = shingles(toks)
        if sh:
            if len(sh & covered) / len(sh) >= COVERED_SHARE:
                continue
        elif " ".join(toks) in span_text:
            continue
        out.append(unit_record("c3pa", doc, site, "sentence", f"{doc}#n{i}", sent, {}, [], annotators))
    return out, matched


def convert(repo: Path, out_dir: Path, with_html: bool = False, crosswalk_path: Path | None = None) -> dict:
    from consentcheck.extract import extract_html

    cw = load_crosswalk(crosswalk_path)
    labels = cw["c3pa"]["labels"]
    unknown = Counter()
    totals = defaultdict(int)
    label_counts = Counter()
    page_hit = page_total = 0
    units_all, docs = [], 0
    for sub in ("DB", "WS"):
        for f in sorted((repo / "Annotations" / sub).glob("*.csv"), key=lambda p: int(p.stem)):
            rows = read_annotations(f)
            for r in rows:
                if r["label"] not in labels and r["label"] not in cw["c3pa"]["unmapped"]:
                    unknown[r["label"]] += 1
            html_text = None
            if with_html:
                page = repo / "Htmls" / sub / f"{f.stem}.html"
                if page.exists():
                    html_text = extract_html(page.read_text(encoding="utf-8", errors="replace")).text
            units, st = convert_doc(f"{sub}/{f.stem}", rows, labels, html_text)
            units_all.extend(units)
            docs += 1
            label_counts.update(st["label_counts"])
            totals["span_sentences"] += st["span_sentences"]
            totals["negatives"] += st.get("negatives", 0)
            page_hit += st.get("span_sentences_found_in_page", 0)
            page_total += st["span_sentences"] if html_text is not None else 0
    if unknown:
        raise ValueError(f"labels missing from the crosswalk: {dict(unknown)}")
    n = write_jsonl(out_dir / "c3pa.jsonl", units_all)
    counts = {"documents": docs, "units": n, **totals, "source_label_counts": dict(label_counts)}
    extra = {"with_html_negatives": with_html, "annotator_note": "one record per sentence; votes count annotators within the document"}
    if with_html and page_total:
        extra["span_sentences_found_in_page_share"] = round(page_hit / page_total, 3)
    return write_manifest(out_dir, "c3pa", cw, counts, extra)
