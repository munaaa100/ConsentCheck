"""Shared fixtures for the annotation tests: a small invented checklist, an invented policy and a valid annotation."""

from __future__ import annotations

import copy
import csv
import hashlib
import json
from pathlib import Path

import pytest

from consentcheck.annotate import model
from consentcheck.annotate.library import DocLibrary
from consentcheck.annotate.spec import load_spec
from consentcheck.annotate.validate import validate_document

CHECKLIST = """\
version: v1
items:
  - {id: D01, duty: Personal data, artefact: [notice, policy]}
  - {id: D02, duty: Purposes, artefact: [notice, policy]}
  - {id: D03, duty: Uses enabled, artefact: [notice, policy]}
  - {id: D04, duty: Withdraw consent, artefact: [notice, policy]}
  - {id: D05, duty: Rights and how to ask, artefact: [notice, policy, site]}
  - {id: D06, duty: Nomination, artefact: [notice, policy, site]}
  - {id: D07, duty: Grievance, artefact: [notice, policy, site]}
  - {id: D08, duty: Board complaint, artefact: [notice, policy]}
  - {id: D09, duty: Contact, artefact: [notice, policy, site]}
  - {id: D10, duty: Language option, artefact: [notice]}
  - {id: D11, duty: Children, artefact: [policy, notice]}
  - {id: D12, duty: Retention, artefact: [policy, notice]}
  - {id: D13, duty: Consent Manager, artefact: [notice, policy]}
  - {id: D14, duty: Existing users, artefact: [notice]}
  - {id: D15, duty: Children tracking, artefact: [policy, notice]}
  - {id: D16, duty: Identifying particulars, artefact: [policy, site]}
  - {id: F1, duty: Notice stands alone, artefact: [notice]}
  - {id: F2, duty: Plain language, artefact: [notice, policy]}
  - {id: X1, duty: Names a law, artefact: [policy]}
  - {id: X2, duty: Region section, artefact: [policy]}
  - {id: X3, duty: Last updated, artefact: [policy]}
"""

PAGE = [
    ("Privacy Policy", 1),
    ("What we collect", 2),
    ("We collect your name and email address. We use them to send order updates.", None),
    ("Your rights", 2),
    ("You can ask us to correct or delete your data.", None),
    ("Contact us", 2),
    ("Write to grievance@acme.example. We reply within 30 days.", None),
    ("Last updated 1 December 2026.", None),
]
CONTACT_PAGE = [
    ("Contact", 1),
    ("Grievance Officer: write to officer@acme.example.", None),
]


def build_text(page) -> tuple[str, list[list[int]]]:
    text, headings = "", []
    for line, level in page:
        if text:
            text += "\n"
        start = len(text)
        text += line
        if level:
            headings.append([start, len(text), level])
    return text, headings


def write_library(root: Path, docs: dict[str, tuple[str, list]]) -> Path:
    """docs: doc_id -> (kind, page). Writes a pilot-style manifest and data folders; returns the manifest."""
    rows = []
    for n, (doc_id, (kind, page)) in enumerate(docs.items(), start=1):
        text, headings = build_text(page)
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        folder = root / "data" / f"P{n:02d}"
        folder.mkdir(parents=True)
        (folder / "text.txt").write_text(text, encoding="utf-8")
        (folder / "segments.json").write_text(json.dumps({"doc_id": doc_id, "text_sha256": digest, "headings": headings}), encoding="utf-8")
        rows.append({"pilot_id": f"P{n:02d}", "doc_id": doc_id, "site": "acme.example", "url": f"https://acme.example/{kind}",
                     "kind": kind, "language": "en", "fetched_at": "2026-12-04T13:00:00Z", "wayback_id": "",
                     "text_sha256": digest, "segmenter": "x"})
    manifest = root / "manifest.csv"
    with manifest.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return manifest


def make_spec(root: Path):
    path = root / "checklist.yaml"
    path.write_text(CHECKLIST, encoding="utf-8")
    return load_spec(path)


def seg_by_start(annotation: dict, library: DocLibrary, prefix: str) -> dict:
    loaded = library.load(annotation["doc"]["doc_id"])
    return next(s for s, g in zip(annotation["segments"], loaded.segments) if g.text.startswith(prefix))


def valid_document(library: DocLibrary, spec, doc_id: str = "acme.example-policy-0000000001") -> dict:
    """A complete policy annotation that passes every rule."""
    a = model.new_document(library.load(doc_id), spec, "pilot", "A1", "v1")
    tag = {"We collect": ["D01", "D02"], "You can ask": ["D05"], "Write to": ["D07", "D09"], "We reply": ["D07"], "Last updated": ["X3"]}
    for prefix, ids in tag.items():
        seg_by_start(a, library, prefix)["items"] = ids
    ev = lambda *prefixes: [seg_by_start(a, library, p)["seg_id"] for p in prefixes]
    values = {"D01": ("present", ev("We collect")), "D02": ("partial", ev("We collect")), "D05": ("present", ev("You can ask")),
              "D07": ("present", ev("Write to", "We reply")), "D09": ("partial", ev("Write to")), "X3": ("present", ev("Last updated")),
              "D11": ("na", []), "D15": ("na", [])}
    for entry in a["items"]:
        if entry["value"] == "":
            entry["value"], entry["evidence"] = values.get(entry["item_id"], ("absent", []))
    a["status"], a["started_at"], a["finished_at"], a["minutes"] = "complete", "2026-12-06T04:30:00Z", "2026-12-06T05:25:00Z", 48
    # the first segment of the policy is in the text before the tags above
    assert not [i for i in validate_document(a, spec, library) if i.level == "error"], validate_document(a, spec, library)
    return a


def item(a: dict, item_id: str) -> dict:
    return next(e for e in a["items"] if e["item_id"] == item_id)


def clone(a: dict) -> dict:
    return copy.deepcopy(a)


POLICY_ID = "acme.example-policy-0000000001"
CONTACT_ID = "acme.example-contact-0000000002"


class Env:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.spec = make_spec(root)
        manifest = write_library(root, {POLICY_ID: ("policy", PAGE), CONTACT_ID: ("contact", CONTACT_PAGE)})
        self.manifest, self.data = manifest, root / "data"
        self.library = DocLibrary.open(manifest, self.data)
        self.gold = root / "gold"


@pytest.fixture()
def env(tmp_path):
    return Env(tmp_path)
