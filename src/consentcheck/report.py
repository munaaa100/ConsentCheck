"""Report JSON, a terminal table and a schema check. Every output carries the disclaimer."""

from __future__ import annotations

import json
import textwrap
from dataclasses import asdict
from datetime import datetime, timezone

from consentcheck import DISCLAIMER, __version__
from consentcheck.aggregate import combine
from consentcheck.checklist import Checklist
from consentcheck.rules import METHOD_ID
from consentcheck.types import Document, ItemLabel, Report, Segment

VALUES = {"present", "partial", "absent", "na", "unknown"}
SYMBOL = {"present": "present", "partial": "partial", "absent": "absent", "na": "n/a", "unknown": "unknown"}


def build_report(
    domain: str,
    checklist: Checklist,
    docs: list[Document],
    segments_by_doc: dict[str, list[Segment]],
    labels_by_doc: dict[str, list[ItemLabel]],
    site_signals: dict,
    now: datetime | None = None,
) -> Report:
    best = combine(labels_by_doc)
    seg_lookup = {doc_id: {s.seg_id: s for s in segs} for doc_id, segs in segments_by_doc.items()}
    items: list[dict] = []
    for item in checklist.items:
        lab = best.get(item.id)
        evidence = []
        if lab:
            for seg_id in lab.evidence:
                seg = seg_lookup[lab.doc_id][seg_id]
                evidence.append(
                    {"doc_id": lab.doc_id, "seg_id": seg_id, "heading_path": seg.heading_path, "text": seg.text}
                )
        items.append(
            {
                "item_id": item.id,
                "duty": item.duty,
                "duty_type": item.duty_type,
                "commencement": item.commencement,
                "source": item.source,
                "value": lab.value if lab else "absent",
                "evidence": evidence,
                "crosswalk": item.crosswalk,
                "label_source": lab.source if lab else METHOD_ID,
            }
        )
    return Report(
        domain=domain,
        documents=[
            {k: v for k, v in asdict(d).items() if k != "text"} | {"characters": len(d.text)} for d in docs
        ],
        items={checklist.law: items},
        site_signals=site_signals,
        method=METHOD_ID,
        version=f"consentcheck {__version__}; checklist {checklist.version} ({checklist.status})",
        generated_at=(now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        disclaimer=DISCLAIMER,
    )


def to_dict(report: Report) -> dict:
    return asdict(report)


def to_json(report: Report) -> str:
    return json.dumps(to_dict(report), ensure_ascii=False, indent=2) + "\n"


def validate_report(data: dict) -> list[str]:
    """Problems with a report dict; an empty list means it matches the schema."""
    problems: list[str] = []
    expected = {"domain": str, "documents": list, "items": dict, "site_signals": dict, "method": str,
                "version": str, "generated_at": str, "disclaimer": str}
    for key, typ in expected.items():
        if key not in data:
            problems.append(f"missing '{key}'")
        elif not isinstance(data[key], typ):
            problems.append(f"'{key}' must be {typ.__name__}")
    if any(not isinstance(data.get(k), t) for k, t in expected.items()):
        return problems
    if data["disclaimer"] != DISCLAIMER:
        problems.append("disclaimer text changed")
    try:
        datetime.strptime(data["generated_at"], "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        problems.append("generated_at must be UTC ISO 8601 (YYYY-MM-DDTHH:MM:SSZ)")
    for doc in data["documents"]:
        for key in ("doc_id", "domain", "url", "kind", "language", "fetched_at", "sha256"):
            if key not in doc:
                problems.append(f"document missing '{key}'")
        if "text" in doc:
            problems.append("documents must not carry the policy text")
    for law, items in data["items"].items():
        for it in items:
            for key in ("item_id", "duty", "source", "value", "evidence", "crosswalk"):
                if key not in it:
                    problems.append(f"{law} item missing '{key}'")
            if it.get("value") not in VALUES:
                problems.append(f"{law} {it.get('item_id')}: bad value {it.get('value')!r}")
            for ev in it.get("evidence", []):
                for key in ("doc_id", "seg_id", "heading_path", "text"):
                    if key not in ev:
                        problems.append(f"{law} {it.get('item_id')}: evidence missing '{key}'")
    return problems


def render_table(report: Report, evidence_per_item: int = 1, width: int = 100) -> str:
    lines = [f"ConsentCheck report for {report.domain}  ({report.generated_at})", ""]
    for doc in report.documents:
        lines.append(f"  {doc['kind']:8} {doc['url']}  [{doc['language']}, {doc['characters']} characters]")
    lines.append("")
    for law, items in report.items.items():
        lines.append(f"{law}")
        for it in items:
            lines.append(f"  {it['item_id']}  {SYMBOL[it['value']]:8}  {it['duty']}" + (f"  ({it['source']})" if it["source"] else ""))
            for ev in it["evidence"][:evidence_per_item]:
                quote = textwrap.shorten(ev["text"], width=width - 12, placeholder=" ...")
                lines.append(f"        \"{quote}\"")
        lines.append("")
    sig = report.site_signals
    lines.append("Site signals")
    lines.append(f"  policy link:          {sig.get('policy_link') or 'not found'}")
    lines.append(f"  grievance link:       {sig.get('grievance_link') or 'not found'}")
    langs = sig.get("indian_language_hreflang", []) + sig.get("indian_language_switchers", [])
    lines.append(f"  Indian-language option: {', '.join(langs) if langs else 'none seen'}")
    lines.append(f"  Do Not Sell/Share link: {sig.get('do_not_sell_link') or 'none seen'}")
    lines.append("")
    lines.append(f"Method {report.method}, {report.version}")
    lines.append(report.disclaimer)
    return "\n".join(lines)
