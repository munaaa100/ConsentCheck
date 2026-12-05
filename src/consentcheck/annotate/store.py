"""Annotation files on disk: <gold>/<round>/<annotator>/<doc_id>.json and .../sites/<domain>.json.

The gold folder lives outside the code repository. A store is tied to one annotator; in blind mode there is no way to
reach another annotator's folder through it."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,200}$")
ANNOTATOR = re.compile(r"^[A-Z][A-Z0-9]{0,7}$")
ROUND = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")


class StoreError(ValueError):
    pass


class BlindError(StoreError):
    pass


def inside_code_repo(path: Path) -> bool:
    """True when the path is inside a checkout of this code repository, where annotation files must never go."""
    for parent in [path.resolve(), *path.resolve().parents]:
        if (parent / "src" / "consentcheck" / "annotate" / "__init__.py").is_file():
            return True
    return False


class Store:
    def __init__(self, gold: str | Path, round_: str, annotator: str, blind: bool = True) -> None:
        if not ANNOTATOR.match(annotator):
            raise StoreError(f"annotator id {annotator!r} should look like A1, A2 or ADJ")
        if not ROUND.match(round_):
            raise StoreError(f"round {round_!r} should look like pilot, calibration or gold")
        self.gold = Path(gold).resolve()
        if inside_code_repo(self.gold):
            raise StoreError("the gold folder is inside the code repository; annotation files belong in the draft repo's corpus/gold")
        self.round, self.annotator, self.blind = round_, annotator, blind

    def folder(self, annotator: str | None = None) -> Path:
        who = annotator or self.annotator
        if who != self.annotator and self.blind:
            raise BlindError("blind mode: another annotator's files cannot be opened")
        if not ANNOTATOR.match(who):
            raise StoreError(f"annotator id {who!r} is not valid")
        return self.gold / self.round / who

    def doc_path(self, doc_id: str, annotator: str | None = None) -> Path:
        if not NAME.match(doc_id) or ".." in doc_id:
            raise StoreError(f"document id {doc_id!r} is not valid")
        return self.folder(annotator) / f"{doc_id}.json"

    def site_path(self, domain: str, annotator: str | None = None) -> Path:
        if not NAME.match(domain) or ".." in domain:
            raise StoreError(f"domain {domain!r} is not valid")
        return self.folder(annotator) / "sites" / f"{domain}.json"

    def load_doc(self, doc_id: str, annotator: str | None = None) -> dict | None:
        return _read(self.doc_path(doc_id, annotator))

    def save_doc(self, doc_id: str, data: dict) -> Path:
        return _write(self.doc_path(doc_id), data)

    def load_site(self, domain: str, annotator: str | None = None) -> dict | None:
        return _read(self.site_path(domain, annotator))

    def save_site(self, domain: str, data: dict) -> Path:
        return _write(self.site_path(domain), data)

    def docs_of(self, doc_ids: list[str]) -> dict[str, dict]:
        out = {}
        for doc_id in doc_ids:
            data = self.load_doc(doc_id)
            if data:
                out[doc_id] = data
        return out


def _read(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def _write(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return path
