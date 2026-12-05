"""The documents a person can annotate: manifest rows, their texts, and their segmentation.

Two manifest layouts are read: the crawler's (domain, url, kind, status, sha256, ...), whose texts sit under
<data>/<domain>/<kind>-<sha256[:10]>.txt, and the pilot's (doc_id, site, text_sha256, ...), whose texts sit under
<data>/<pilot_id>/text.txt next to a segments.json that holds the headings."""

from __future__ import annotations

import csv
import gzip
import hashlib
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

from consentcheck import __version__
from consentcheck.segment import infer_headings, segment
from consentcheck.types import DOC_KINDS, Segment

Heading = tuple[int, int, int]


@dataclass(slots=True)
class DocMeta:
    doc_id: str
    domain: str
    url: str
    kind: str
    language: str
    snapshot: str | None
    fetched_at: str
    wayback_id: str | None
    sha256: str
    text_path: Path
    headings_from: Path | None = None  # a segments.json (pilot) or a stored page (crawl)


@dataclass(slots=True)
class Loaded:
    meta: DocMeta
    text: str
    segments: list[Segment]
    headings_known: bool  # False when headings were guessed, so segment offsets may differ from the original


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def segmenter_id() -> str:
    root = Path(__file__).resolve().parents[3]
    try:
        out = subprocess.run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=5)
        if out.returncode == 0 and out.stdout.strip():
            return f"ConsentCheck@{out.stdout.strip()}"
    except (OSError, subprocess.SubprocessError):
        pass
    return f"ConsentCheck@{__version__}"


class DocLibrary:
    def __init__(self, docs: list[DocMeta]) -> None:
        self.docs = {d.doc_id: d for d in docs}
        self._cache: dict[str, Loaded] = {}

    @classmethod
    def open(cls, manifest: str | Path, data: str | Path) -> "DocLibrary":
        data = Path(data)
        with Path(manifest).open(newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            rows = list(reader)
            columns = set(reader.fieldnames or [])
        docs: list[DocMeta] = []
        seen: set[str] = set()
        for row in rows:
            doc = _pilot_row(row, data) if "doc_id" in columns else _crawl_row(row, data)
            if doc and doc.doc_id not in seen:
                seen.add(doc.doc_id)
                docs.append(doc)
        return cls(docs)

    def list(self) -> list[DocMeta]:
        return list(self.docs.values())

    def domains(self) -> list[str]:
        return sorted({d.domain for d in self.docs.values()})

    def of_domain(self, domain: str) -> list[DocMeta]:
        return [d for d in self.docs.values() if d.domain == domain]

    def load(self, doc_id: str) -> Loaded:
        if doc_id in self._cache:
            return self._cache[doc_id]
        meta = self.docs.get(doc_id)
        if meta is None:
            raise KeyError(doc_id)
        text = meta.text_path.read_text(encoding="utf-8")
        headings, known = _headings(meta, text)
        loaded = Loaded(meta, text, segment(doc_id, text, headings), known)
        self._cache[doc_id] = loaded
        return loaded


def _pilot_row(row: dict, data: Path) -> DocMeta | None:
    kind = row.get("kind", "")
    folder = data / row.get("pilot_id", "")
    if kind not in DOC_KINDS or not (folder / "text.txt").is_file():
        return None
    return DocMeta(
        row["doc_id"], row.get("site", ""), row.get("url", ""), kind, row.get("language", ""), None,
        row.get("fetched_at", ""), row.get("wayback_id") or None, row.get("text_sha256", ""),
        folder / "text.txt", folder / "segments.json",
    )


def _crawl_row(row: dict, data: Path) -> DocMeta | None:
    kind, digest = row.get("kind", ""), row.get("sha256", "")
    if row.get("status") != "ok" or kind not in DOC_KINDS or not digest:
        return None
    folder = data / row["domain"]
    stem = f"{kind}-{digest[:10]}"
    if not (folder / f"{stem}.txt").is_file():
        return None
    stored = next((p for p in (folder / f"{stem}.html.gz", folder / f"{stem}.pdf") if p.is_file()), None)
    return DocMeta(
        f"{row['domain']}-{stem}", row["domain"], row.get("final_url") or row.get("url", ""), kind, row.get("language", ""),
        None, row.get("fetched_at", ""), None, digest, folder / f"{stem}.txt", stored,
    )


def _headings(meta: DocMeta, text: str) -> tuple[list[Heading], bool]:
    """Headings that were used when the text was extracted. They decide which lines are not sentences."""
    src = meta.headings_from
    if src is not None and src.suffix == ".json":
        saved = json.loads(src.read_text(encoding="utf-8"))
        if saved.get("text_sha256", meta.sha256) == sha256_text(text):
            return [tuple(h) for h in saved["headings"]], True
    elif src is not None and src.suffix == ".pdf":
        return [], True  # a PDF carries no reliable headings
    elif src is not None and src.name.endswith(".html.gz"):
        from consentcheck.extract import extract_html

        with gzip.open(src, "rt", encoding="utf-8") as fh:
            extracted = extract_html(fh.read())
        if extracted.text == text:
            return extracted.headings, True
    return infer_headings(text), False
