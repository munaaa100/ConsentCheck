"""Data contracts shared by every module. Offsets are character offsets into Document.text."""

from __future__ import annotations

from dataclasses import dataclass, field

DOC_KINDS = ("policy", "notice", "contact", "terms")
LABEL_VALUES = ("present", "partial", "absent", "na", "unknown")


@dataclass(slots=True)
class Site:
    domain: str
    sector: str | None = None
    frame_sources: list[str] = field(default_factory=list)
    rank: int | None = None


@dataclass(slots=True)
class Document:
    doc_id: str
    domain: str
    url: str
    kind: str
    language: str
    snapshot: str | None
    fetched_at: str
    wayback_id: str | None
    sha256: str
    text: str


@dataclass(slots=True)
class Segment:
    doc_id: str
    seg_id: str
    start: int
    end: int
    heading_path: list[str]
    text: str


@dataclass(slots=True)
class ItemLabel:
    doc_id: str
    item_id: str
    value: str
    evidence: list[str]
    source: str


@dataclass(slots=True)
class Report:
    domain: str
    documents: list[dict]
    items: dict[str, list[dict]]
    site_signals: dict
    method: str
    version: str
    generated_at: str
    disclaimer: str
