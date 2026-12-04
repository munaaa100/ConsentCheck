"""Checklist files: loading, schema check and JSON export for the extension."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

import yaml

ARTEFACTS = {"notice", "policy", "site"}
KINDS = {"phrases", "language"}
ITEM_ID = re.compile(r"^[A-Z]\d{2}$")


class ChecklistError(ValueError):
    """The checklist file does not match the schema; the message lists every problem."""


@dataclass(slots=True)
class Group:
    en: list[str]
    hi: list[str] = field(default_factory=list)

    @property
    def phrases(self) -> list[str]:
        return [*self.en, *self.hi]


@dataclass(slots=True)
class Item:
    id: str
    law: str
    duty: str
    source: str
    commencement: str | None
    artefact: list[str]
    crosswalk: dict[str, str | None]
    kind: str
    groups: list[Group] = field(default_factory=list)
    window: int | None = None
    languages: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Checklist:
    version: str
    status: str
    law: str
    items: list[Item]


def _check(raw: object) -> list[str]:
    problems: list[str] = []
    if not isinstance(raw, dict):
        return ["top level must be a mapping"]
    for key in ("version", "status", "law", "items"):
        if key not in raw:
            problems.append(f"missing top-level key '{key}'")
    items = raw.get("items")
    if not isinstance(items, list) or not items:
        problems.append("'items' must be a non-empty list")
        return problems
    seen: set[str] = set()
    for n, item in enumerate(items):
        where = f"items[{n}]"
        if not isinstance(item, dict):
            problems.append(f"{where}: must be a mapping")
            continue
        iid = item.get("id")
        if not isinstance(iid, str) or not ITEM_ID.match(iid):
            problems.append(f"{where}: bad id {iid!r}")
        elif iid in seen:
            problems.append(f"{where}: duplicate id {iid}")
        else:
            seen.add(iid)
            where = iid
        for key in ("law", "duty", "source"):
            if not isinstance(item.get(key), str) or not item[key].strip():
                problems.append(f"{where}: '{key}' must be a non-empty string")
        if "commencement" not in item or not (
            item["commencement"] is None or isinstance(item["commencement"], str)
        ):
            problems.append(f"{where}: 'commencement' must be a date string or null")
        art = item.get("artefact")
        if not isinstance(art, list) or not art or not set(art) <= ARTEFACTS:
            problems.append(f"{where}: 'artefact' must be a non-empty subset of {sorted(ARTEFACTS)}")
        cw = item.get("crosswalk")
        if not isinstance(cw, dict) or set(cw) != {"gdpr", "ccpa"}:
            problems.append(f"{where}: 'crosswalk' needs exactly the keys gdpr and ccpa")
        kind = item.get("kind")
        if kind not in KINDS:
            problems.append(f"{where}: 'kind' must be one of {sorted(KINDS)}")
        elif kind == "phrases":
            groups = item.get("groups")
            if not isinstance(groups, list) or not groups:
                problems.append(f"{where}: 'groups' must be a non-empty list")
            else:
                for g, group in enumerate(groups):
                    en = group.get("en") if isinstance(group, dict) else None
                    hi = group.get("hi", []) if isinstance(group, dict) else None
                    if not isinstance(en, list) or not en or not all(isinstance(p, str) and p for p in en):
                        problems.append(f"{where}: groups[{g}].en must be a non-empty list of strings")
                    if not isinstance(hi, list) or not all(isinstance(p, str) and p for p in hi):
                        problems.append(f"{where}: groups[{g}].hi must be a list of strings")
                    for p in (en or []) + (hi or []):
                        if isinstance(p, str) and p.startswith("re:"):
                            try:
                                re.compile(p[3:])
                            except re.error as err:
                                problems.append(f"{where}: bad regex {p!r}: {err}")
            window = item.get("window")
            if window is not None and (not isinstance(window, int) or window < 0):
                problems.append(f"{where}: 'window' must be a non-negative integer or absent")
        elif kind == "language":
            langs = item.get("languages")
            if not isinstance(langs, list) or not langs or not all(isinstance(x, str) for x in langs):
                problems.append(f"{where}: 'languages' must be a non-empty list of codes")
    return problems


def parse_checklist(raw: object) -> Checklist:
    problems = _check(raw)
    if problems:
        raise ChecklistError("checklist schema errors:\n  " + "\n  ".join(problems))
    assert isinstance(raw, dict)
    items = []
    for it in raw["items"]:
        items.append(
            Item(
                id=it["id"],
                law=it["law"],
                duty=it["duty"],
                source=it["source"],
                commencement=it["commencement"],
                artefact=list(it["artefact"]),
                crosswalk=dict(it["crosswalk"]),
                kind=it["kind"],
                groups=[Group(en=list(g["en"]), hi=list(g.get("hi", []))) for g in it.get("groups", [])],
                window=it.get("window"),
                languages=list(it.get("languages", [])),
            )
        )
    return Checklist(version=raw["version"], status=raw["status"], law=raw["law"], items=items)


def load_checklist(path: str | Path | None = None) -> Checklist:
    if path is None:
        text = resources.files(__package__).joinpath("dpdp.yaml").read_text(encoding="utf-8")
    else:
        text = Path(path).read_text(encoding="utf-8")
    return parse_checklist(yaml.safe_load(text))


def export_json(checklist: Checklist) -> str:
    """The same checklist as JSON, for the extension's rules engine."""
    data = {
        "version": checklist.version,
        "status": checklist.status,
        "law": checklist.law,
        "items": [
            {
                "id": i.id,
                "law": i.law,
                "duty": i.duty,
                "source": i.source,
                "commencement": i.commencement,
                "artefact": i.artefact,
                "crosswalk": i.crosswalk,
                "kind": i.kind,
                "window": i.window,
                "languages": i.languages,
                "groups": [{"en": g.en, "hi": g.hi} for g in i.groups],
            }
            for i in checklist.items
        ],
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"
