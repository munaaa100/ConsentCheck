"""Checklist files: loading, schema check and JSON export for the extension.

dpdp.yaml, gdpr.yaml, ccpa.yaml and crosswalk.yaml are generated from the project's checklist source
and are not edited here. m0_rules.yaml holds the hand-written phrase rules, keyed by DPDP item id."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

import yaml

ARTEFACTS = {"notice", "policy", "site"}
DUTY_TYPES = {"disclosure", "conduct", "indicator", "form", "measure"}
KINDS = {"phrases", "language", "manual"}
ITEM_ID = re.compile(r"^[A-Z]\d{1,2}$")
RELATIONS = {"equivalent", "partial", "related", "none"}
DPDP_FILE, RULES_FILE, CROSSWALK_FILE = "dpdp.yaml", "m0_rules.yaml", "crosswalk.yaml"
OTHER_LAWS = {"gdpr": ("gdpr.yaml", "GDPR"), "ccpa": ("ccpa.yaml", "CCPA")}


class ChecklistError(ValueError):
    """A checklist file does not match the schema; the message lists every problem."""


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
    duty_type: str
    source: str
    commencement: str | None
    legal_home: list[str]
    artefact: list[str]
    crosswalk: dict[str, list[str]]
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


@dataclass(slots=True)
class LawItem:
    """An item of the GDPR or CCPA column. `dpdp` lists the DPDP items it relates to."""

    id: str
    law: str
    duty: str
    source: str
    dpdp: list[str]
    c3pa: str | None = None


@dataclass(slots=True)
class LawItems:
    version: str
    law: str
    items: list[LawItem]


def _read(name: str, path: str | Path | None = None) -> object:
    text = (Path(path).read_text(encoding="utf-8") if path else resources.files(__package__).joinpath(name).read_text(encoding="utf-8"))
    return yaml.safe_load(text)


def _str_list(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(x, str) for x in value)


def _check_rule(where: str, rule: object) -> list[str]:
    problems: list[str] = []
    if not isinstance(rule, dict):
        return [f"{where}: rule must be a mapping"]
    kind = rule.get("kind")
    if kind not in KINDS:
        problems.append(f"{where}: 'kind' must be one of {sorted(KINDS)}")
    elif kind == "phrases":
        groups = rule.get("groups")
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
        window = rule.get("window")
        if window is not None and (not isinstance(window, int) or window < 0):
            problems.append(f"{where}: 'window' must be a non-negative integer or absent")
    elif kind == "language":
        langs = rule.get("languages")
        if not isinstance(langs, list) or not langs or not all(isinstance(x, str) for x in langs):
            problems.append(f"{where}: 'languages' must be a non-empty list of codes")
    return problems


def _check(raw: object, rules: object) -> list[str]:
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
    rule_map = rules.get("rules") if isinstance(rules, dict) else None
    if not isinstance(rule_map, dict):
        problems.append("rules file needs a 'rules' mapping")
        rule_map = {}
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
            if iid not in rule_map:
                problems.append(f"{where}: no M0 rule")
            else:
                problems.extend(_check_rule(f"{where} rule", rule_map[iid]))
        for key in ("law", "duty"):
            if not isinstance(item.get(key), str) or not item[key].strip():
                problems.append(f"{where}: '{key}' must be a non-empty string")
        if not isinstance(item.get("source"), str):
            problems.append(f"{where}: 'source' must be a string (empty for indicators with no legal source)")
        if item.get("duty_type") not in DUTY_TYPES:
            problems.append(f"{where}: 'duty_type' must be one of {sorted(DUTY_TYPES)}")
        if "commencement" not in item or not (item["commencement"] is None or isinstance(item["commencement"], str)):
            problems.append(f"{where}: 'commencement' must be a date string or null")
        art = item.get("artefact")
        if not isinstance(art, list) or not art or not set(art) <= ARTEFACTS:
            problems.append(f"{where}: 'artefact' must be a non-empty subset of {sorted(ARTEFACTS)}")
        home = item.get("legal_home")
        if not isinstance(home, list) or not set(home) <= ARTEFACTS:
            problems.append(f"{where}: 'legal_home' must be a subset of {sorted(ARTEFACTS)}")
        cw = item.get("crosswalk")
        if not isinstance(cw, dict) or set(cw) != {"gdpr", "ccpa"} or not all(_str_list(v) for v in cw.values()):
            problems.append(f"{where}: 'crosswalk' needs the keys gdpr and ccpa, each a list of item ids")
    for extra in sorted(set(rule_map) - seen):
        problems.append(f"M0 rule for unknown item {extra}")
    return problems


def parse_checklist(raw: object, rules: object) -> Checklist:
    problems = _check(raw, rules)
    if problems:
        raise ChecklistError("checklist schema errors:\n  " + "\n  ".join(problems))
    assert isinstance(raw, dict) and isinstance(rules, dict)
    items = []
    for it in raw["items"]:
        rule = rules["rules"][it["id"]]
        items.append(
            Item(
                id=it["id"],
                law=it["law"],
                duty=it["duty"],
                duty_type=it["duty_type"],
                source=it["source"],
                commencement=it["commencement"],
                legal_home=list(it["legal_home"]),
                artefact=list(it["artefact"]),
                crosswalk={k: list(v) for k, v in it["crosswalk"].items()},
                kind=rule["kind"],
                groups=[Group(en=list(g["en"]), hi=list(g.get("hi", []))) for g in rule.get("groups", [])],
                window=rule.get("window"),
                languages=list(rule.get("languages", [])),
            )
        )
    return Checklist(version=raw["version"], status=raw["status"], law=raw["law"], items=items)


def load_checklist(path: str | Path | None = None, rules_path: str | Path | None = None) -> Checklist:
    """The DPDP checklist. With no arguments, the files shipped in this package."""
    if path is not None and rules_path is None:
        rules_path = Path(path).with_name(RULES_FILE)
    return parse_checklist(_read(DPDP_FILE, path), _read(RULES_FILE, rules_path))


def _parse_law_items(raw: object, law: str) -> LawItems:
    problems: list[str] = []
    if not isinstance(raw, dict) or not isinstance(raw.get("items"), list) or not raw["items"]:
        raise ChecklistError(f"{law} file needs a non-empty 'items' list")
    items, seen = [], set()
    for n, it in enumerate(raw["items"]):
        iid = it.get("id") if isinstance(it, dict) else None
        if not isinstance(iid, str) or not ITEM_ID.match(iid) or iid in seen:
            problems.append(f"items[{n}]: bad or duplicate id {iid!r}")
            continue
        seen.add(iid)
        if not all(isinstance(it.get(k), str) and it[k] for k in ("duty", "source")) or not _str_list(it.get("dpdp")):
            problems.append(f"{iid}: needs duty, source and a dpdp list")
            continue
        items.append(LawItem(id=iid, law=law, duty=it["duty"], source=it["source"], dpdp=list(it["dpdp"]), c3pa=it.get("c3pa")))
    if problems:
        raise ChecklistError(f"{law} schema errors:\n  " + "\n  ".join(problems))
    return LawItems(version=raw["version"], law=law, items=items)


def load_law_items(law: str, path: str | Path | None = None) -> LawItems:
    """The GDPR or CCPA column; `law` is "gdpr" or "ccpa"."""
    name, label = OTHER_LAWS[law]
    return _parse_law_items(_read(name, path), label)


def load_crosswalk(path: str | Path | None = None) -> dict:
    """crosswalk.yaml, checked so that every id it names exists in the three item files."""
    raw = _read(CROSSWALK_FILE, path)
    ids = {
        "dpdp": {i.id for i in load_checklist().items},
        "gdpr": {i.id for i in load_law_items("gdpr").items},
        "ccpa": {i.id for i in load_law_items("ccpa").items},
    }
    problems: list[str] = []
    if not isinstance(raw, dict):
        raise ChecklistError("crosswalk top level must be a mapping")

    def need(where: str, found: object, column: str) -> None:
        for x in found if isinstance(found, list) else []:
            if x not in ids[column]:
                problems.append(f"{where}: unknown {column} item {x!r}")

    if set(raw.get("dpdp", {})) != ids["dpdp"]:
        problems.append("crosswalk 'dpdp' must have exactly the DPDP item ids")
    for did, row in raw.get("dpdp", {}).items():
        for col in ("gdpr", "ccpa"):
            cell = row.get(col, {})
            need(f"dpdp {did} {col}", cell.get("items"), col)
            if cell.get("relation") not in RELATIONS:
                problems.append(f"dpdp {did} {col}: bad relation {cell.get('relation')!r}")
    for col in ("gdpr", "ccpa"):
        if set(raw.get(col, {})) != ids[col]:
            problems.append(f"crosswalk '{col}' must have exactly the {col.upper()} item ids")
        for oid, dp in raw.get(col, {}).items():
            need(f"{col} {oid}", dp, "dpdp")
            # Both directions must agree.
            for did in dp:
                if did in raw.get("dpdp", {}) and oid not in raw["dpdp"][did][col]["items"]:
                    problems.append(f"{col} {oid} names {did}, which does not name it back")
    for lab in raw.get("c3pa", []):
        need(f"c3pa {lab.get('label')}", lab.get("dpdp"), "dpdp")
        if lab.get("ccpa") not in ids["ccpa"]:
            problems.append(f"c3pa {lab.get('label')}: unknown ccpa item {lab.get('ccpa')!r}")
    if problems:
        raise ChecklistError("crosswalk errors:\n  " + "\n  ".join(problems))
    return raw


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
                "duty_type": i.duty_type,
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
