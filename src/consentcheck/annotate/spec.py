"""What the annotation files may contain: the checklist's items, the tags, and the rules of the guideline."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

DOC_FORMAT = "consentcheck-annotation/1"
SITE_FORMAT = "consentcheck-site-annotation/1"

VALUES = ("present", "partial", "absent", "na")
SCOPES = ("all", "other_region_only")
TAGS = ("L7", "WAIVE", "PWD")
FLAGS = ("SEG",)
STATUSES = ("in_progress", "complete")
HESITATION_TYPES = (
    "unclear-rule", "missing-rule", "disagree-rule", "text-ambiguous", "segmentation", "extraction", "legal",
)
NOT_LABELLED = ("F2",)  # a measure computed from the text, never labelled
NA_RULE_ITEMS = ("D11", "D15")  # the items with an na rule of their own

# Fields recorded next to a label, whatever the label (guideline 5.4).
ALSO_RECORD = {
    "D07": ("period_days", "officer_basis", "same_route_as_D05"),
    "D11": ("age_stated",),
    "D13": ("kind",),
    "X1": ("laws_named",),
    "X2": ("regions",),
    "X3": ("date",),
}
ALSO_RECORD_CHOICES = {
    ("D07", "officer_basis"): ("it_rules_2021", "spdi_2011", "dpdp", "other", "unstated"),
    ("D07", "same_route_as_D05"): ("yes", "no"),
    ("D13", "kind"): ("dpdp_consent_manager", "account_aggregator", "other"),
}

# The checklist names the artefacts an item is labelled in; a captured page maps onto one of them.
KIND_ARTEFACT = {"policy": "policy", "notice": "notice", "contact": "site", "terms": "site"}
CHECKLIST_ENV = "CONSENTCHECK_CHECKLIST"


class SpecError(ValueError):
    pass


@dataclass(slots=True)
class ItemSpec:
    id: str
    duty: str
    artefacts: tuple[str, ...]


@dataclass(slots=True)
class Spec:
    version: str
    items: dict[str, ItemSpec] = field(default_factory=dict)

    def labelled(self) -> list[ItemSpec]:
        """Items that get a document label (everything but the measures)."""
        return [i for i in self.items.values() if i.id not in NOT_LABELLED]

    def applies(self, item_id: str, kind: str) -> bool:
        item = self.items.get(item_id)
        return bool(item) and item_id not in NOT_LABELLED and KIND_ARTEFACT.get(kind, kind) in item.artefacts

    def items_for(self, kind: str) -> list[str]:
        return [i.id for i in self.labelled() if self.applies(i.id, kind)]

    @property
    def site_items(self) -> list[str]:
        return [i.id for i in self.labelled() if "site" in i.artefacts]


def load_spec(path: str | Path) -> Spec:
    """Read item ids and the artefacts they are labelled in from a checklist YAML (the draft repo's docs/checklist.yaml)."""
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as err:
        raise SpecError(f"cannot read the checklist {path}: {err}") from err
    if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
        raise SpecError(f"{path}: no items list")
    items: dict[str, ItemSpec] = {}
    for entry in raw["items"]:
        if not isinstance(entry, dict) or not {"id", "duty", "artefact"} <= set(entry):
            raise SpecError(f"{path}: every item needs id, duty and artefact (got {entry.get('id') if isinstance(entry, dict) else entry!r})")
        items[str(entry["id"])] = ItemSpec(str(entry["id"]), str(entry["duty"]), tuple(entry["artefact"]))
    return Spec(version=str(raw.get("version", "")), items=items)


def find_checklist(explicit: str | None = None) -> Path:
    """The checklist to use: the given path, $CONSENTCHECK_CHECKLIST, or the draft repo next to this one."""
    if explicit:
        return Path(explicit)
    if os.environ.get(CHECKLIST_ENV):
        return Path(os.environ[CHECKLIST_ENV])
    here = Path.cwd().resolve()
    for base in [here, *here.parents][:5]:
        for candidate in (base / "BTP-DRAFT-REPO" / "docs" / "checklist.yaml", base / "docs" / "checklist.yaml"):
            if candidate.is_file():
                return candidate
    raise SpecError(f"no checklist found: pass --checklist or set ${CHECKLIST_ENV} (the draft repo's docs/checklist.yaml)")
