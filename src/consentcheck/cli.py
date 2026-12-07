"""Command line: `consentcheck check <url>`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from urllib.parse import urlsplit

from consentcheck import DISCLAIMER, __version__
from consentcheck.aggregate import label_document
from consentcheck.annotate.cli import add_parser as add_annotate_parser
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


def cmd_sample(args: argparse.Namespace) -> int:
    import json
    from collections import Counter

    from consentcheck import sample

    out = Path(args.output)
    if args.action == "flag":
        from consentcheck import flags

        if not args.frame:
            print("sample flag needs --frame", file=sys.stderr)
            return 2
        rows = flags.flag_rows(
            sample.read_frame(Path(args.frame)), flags.read_pages(Path(args.pages)) if args.pages else {},
            flags.read_review(Path(args.review)) if args.review else {},
        )
        sample.write_frame(out, rows)
        print(f"{len(rows)} rows written to {out}; flagged: {dict(Counter(r.flag for r in rows if r.flag))}")
        return 0
    if args.action == "build":
        rows, summary = sample.build_frame(
            Path(args.cache), args.general, args.government, args.education, args.play_per_category,
            use_play=not args.skip_play, guess_sites=not args.skip_guess,
        )
        sample.write_frame(out, rows)
        summary.update(
            by_stratum=dict(Counter(r.stratum for r in rows)), by_sector=dict(Counter(r.sector for r in rows)),
            by_sector_basis=dict(Counter(r.sector_basis for r in rows)), by_source=dict(Counter(r.sources for r in rows)),
        )
        out.with_suffix(".meta.json").write_text(json.dumps(summary, indent=1, sort_keys=True), encoding="utf-8")
        print(f"{len(rows)} candidates written to {out}")
        return 0
    quotas = {k: int(v) for k, v in (kv.split("=") for kv in args.quotas.split(","))}
    chosen = sample.pilot_sample(sample.read_frame(Path(args.frame)), quotas, args.seed)
    sample.write_frame(out, chosen)
    print(f"{len(chosen)} sites written to {out}")
    return 0


def cmd_crawl(args: argparse.Namespace) -> int:
    from consentcheck.crawl import crawl_sites
    from consentcheck.sample import read_frame

    domains = [r.domain for r in read_frame(Path(args.frame))][: args.limit]
    counts = crawl_sites(
        domains, Path(args.manifest), Path(args.data) if args.data else None, workers=args.workers,
        kinds=tuple(args.kinds.split(",")), render=args.render, resume=not args.restart,
        progress=lambda d, s: print(f"{d}: {s}", flush=True),
    )
    print(counts)
    return 0


def cmd_wayback(args: argparse.Namespace) -> int:
    from datetime import date

    from consentcheck import wayback
    from consentcheck.sample import read_frame

    frame = read_frame(Path(args.frame))
    if args.action == "coverage":
        lookup = {r.domain: (r.stratum, r.sector) for r in frame}
        print(wayback.coverage(Path(args.manifest), lookup))
        return 0
    from consentcheck.crawl import read_manifest

    if args.sites:
        domains = [r["domain"] for r in read_manifest(Path(args.sites)) if r["kind"] in ("home", "policy")]
        domains = list(dict.fromkeys(domains))
    else:
        domains = [r.domain for r in frame]
    targets = {"S0a": date.fromisoformat(args.s0a), "S0b": date.fromisoformat(args.s0b)}
    counts = wayback.run(
        domains[: args.limit], targets, Path(args.manifest), Path(args.data), Path(args.live_manifest) if args.live_manifest else None,
        hints={r.domain: r.policy_hint for r in frame},
        progress=lambda d, label, st: print(f"{d} {label}: {st}", flush=True),
        retry_errors=args.retry_errors, min_interval=args.min_interval,
    )
    print(counts)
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
    sample = sub.add_parser("sample", help="build the sampling frame, flag its rows or draw a pilot from it")
    sample.add_argument("action", choices=["build", "flag", "pilot"])
    sample.add_argument("-o", "--output", required=True, help="CSV to write")
    sample.add_argument("--cache", default="data/frame-sources", help="where downloaded lists are kept (not in git)")
    sample.add_argument("--general", type=int, default=2500, help="plain .in domains from Tranco")
    sample.add_argument("--government", type=int, default=500, help="gov.in and nic.in domains from Tranco")
    sample.add_argument("--education", type=int, default=250, help="ac.in, edu.in and res.in domains from Tranco")
    sample.add_argument("--play-per-category", type=int, default=12)
    sample.add_argument("--skip-play", action="store_true")
    sample.add_argument("--skip-guess", action="store_true", help="NIFTY-500 sites from Wikidata only")
    sample.add_argument("--frame", help="pilot, flag: the frame CSV to read")
    sample.add_argument("--quotas", default="government=25,education=10,in_general=75,nifty500=50,play_india=40", help="pilot: stratum=count,...")
    sample.add_argument("--seed", type=int, default=2026)
    sample.add_argument("--pages", help="flag: JSON lines of home page titles and descriptions")
    sample.add_argument("--review", help="flag: CSV of decisions that override the keyword rules")
    sample.set_defaults(func=cmd_sample)
    crawl = sub.add_parser("crawl", help="crawl the sites of a frame CSV and write a manifest")
    crawl.add_argument("--frame", required=True)
    crawl.add_argument("--manifest", required=True, help="manifest CSV to append to")
    crawl.add_argument("--data", default="data/snapshots", help="folder for page texts and HTML (not in git)")
    crawl.add_argument("--workers", type=int, default=6)
    crawl.add_argument("--limit", type=int, default=None)
    crawl.add_argument("--kinds", default="policy,notice,contact")
    crawl.add_argument("--render", action="store_true", help="draw script-built pages in headless Chrome (needs the render extra)")
    crawl.add_argument("--restart", action="store_true", help="crawl domains already in the manifest again")
    crawl.set_defaults(func=cmd_crawl)
    add_annotate_parser(sub)

    wb = sub.add_parser("wayback", help="find archived policies near the S0a and S0b dates, or summarise coverage")
    wb.add_argument("action", choices=["run", "coverage"])
    wb.add_argument("--frame", required=True)
    wb.add_argument("--manifest", required=True, help="Wayback manifest CSV")
    wb.add_argument("--live-manifest", help="crawl manifest whose policy URLs are tried first")
    wb.add_argument("--sites", help="run: take the sites from this crawl manifest instead of the whole frame")
    wb.add_argument("--data", default="data/wayback", help="folder for archived texts (not in git)")
    wb.add_argument("--s0a", default="2023-07-15", help="target date of S0a")
    wb.add_argument("--s0b", default="2025-10-15", help="target date of S0b")
    wb.add_argument("--retry-errors", action="store_true", help="look up again the rows where archive.org did not answer")
    wb.add_argument("--min-interval", type=float, default=1.0, help="seconds between archive.org requests (default 1; raise it if archive.org pushes back)")
    wb.add_argument("--limit", type=int, default=None)
    wb.set_defaults(func=cmd_wayback)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
