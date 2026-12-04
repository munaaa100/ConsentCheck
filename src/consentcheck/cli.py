"""Command line: `consentcheck check <url>`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from urllib.parse import urlsplit

from consentcheck import DISCLAIMER, __version__
from consentcheck.aggregate import label_document
from consentcheck.checklist import export_json, load_checklist
from consentcheck.discover import common_policy_urls, discover
from consentcheck.extract import extract_html, make_document
from consentcheck.fetch import Fetcher
from consentcheck.report import build_report, render_table, to_json
from consentcheck.segment import segment
from consentcheck.types import Document, ItemLabel, Segment


# Below these sizes the page is almost certainly a JavaScript shell or a stub, not the document.
MIN_CHARS = {"policy": 1000, "contact": 200}


def normalise_url(raw: str) -> str:
    return raw if "://" in raw else "https://" + raw


def run_check(url: str, fetcher: Fetcher, policy_url: str | None = None):
    """Returns (report or None, messages). Never raises on fetch problems."""
    checklist = load_checklist()
    url = normalise_url(url)
    domain = urlsplit(url).netloc.lower().removeprefix("www.")
    notes: list[str] = []
    signals: dict = {}
    targets: list[tuple[str, str]] = []  # (kind, url)

    if policy_url:
        targets.append(("policy", policy_url))
    else:
        home = fetcher.fetch(url)
        if not home.ok:
            return None, [f"home page {home.outcome}: {home.reason}"]
        found = discover(home.html, home.final_url)
        signals = found.site_signals
        if found.best("policy"):
            targets.append(("policy", found.best("policy").url))
        else:
            for guess in common_policy_urls(home.final_url):
                probe = fetcher.fetch(guess)
                if probe.ok:
                    targets.append(("policy", guess))
                    notes.append(f"no policy link on the home page; used {guess}")
                    break
        contact = next(
            (l for l in found.links["contact"] if "grievance" in (l.text + l.url).lower() and "same site" in l.reasons),
            None,
        )
        if contact and all(contact.url != t[1] for t in targets):
            targets.append(("contact", contact.url))
    if not any(kind == "policy" for kind, _ in targets):
        return None, notes + ["no privacy policy page found"]

    docs: list[Document] = []
    segs: dict[str, list[Segment]] = {}
    labels: dict[str, list[ItemLabel]] = {}
    for kind, target in targets:
        res = fetcher.fetch(target)
        if not res.ok:
            notes.append(f"{kind} page {res.outcome}: {res.reason} ({target})")
            continue
        ext = extract_html(res.html)
        if len(ext.text) < MIN_CHARS[kind]:
            notes.append(f"{kind} page gave only {len(ext.text)} characters, too little to check; it may need JavaScript ({target})")
            continue
        doc = make_document(domain, res.final_url, kind, ext)
        docs.append(doc)
        segs[doc.doc_id] = segment(doc.doc_id, doc.text, ext.headings)
        labels[doc.doc_id] = label_document(checklist, doc, segs[doc.doc_id])
    if not any(d.kind == "policy" for d in docs):
        return None, notes + ["the policy page could not be read"]
    return build_report(domain, checklist, docs, segs, labels, signals), notes


def cmd_check(args: argparse.Namespace) -> int:
    print(DISCLAIMER, file=sys.stderr)
    with Fetcher(min_interval=args.min_interval) as fetcher:
        report, notes = run_check(args.url, fetcher, args.policy_url)
    for note in notes:
        print(f"note: {note}", file=sys.stderr)
    if report is None:
        print(f"No report for {args.url}.", file=sys.stderr)
        print(DISCLAIMER)
        return 2
    print(render_table(report, evidence_per_item=args.evidence))
    out = Path(args.output) if args.output else Path("out") / f"{report.domain}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(to_json(report), encoding="utf-8")
    print(f"\nJSON written to {out}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    Path(args.output).write_text(export_json(load_checklist()), encoding="utf-8")
    print(f"checklist exported to {args.output}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="consentcheck", description=f"{DISCLAIMER} Checks a site's privacy policy against the DPDP checklist.")
    parser.add_argument("--version", action="version", version=f"consentcheck {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="find, fetch and check a site's privacy policy", description=DISCLAIMER)
    check.add_argument("url", help="site address, for example example.in")
    check.add_argument("--policy-url", help="skip discovery and check this page")
    check.add_argument("-o", "--output", help="where to write the JSON report (default out/<domain>.json)")
    check.add_argument("--evidence", type=int, default=1, help="evidence sentences shown per item (default 1)")
    check.add_argument("--min-interval", type=float, default=1.0, help="seconds between requests to one site (default 1, do not go lower for real sites)")
    check.set_defaults(func=cmd_check)
    export = sub.add_parser("export-checklist", help="write the checklist as JSON for the extension")
    export.add_argument("-o", "--output", default="extension/lib/dpdp.json")
    export.set_defaults(func=cmd_export)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
