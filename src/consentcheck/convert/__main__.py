"""python -m consentcheck.convert {c3pa,opp115,mapp,report} ..."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from consentcheck.convert import c3pa, mapp, opp115, report


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m consentcheck.convert", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, hint in (("c3pa", "the C3PA repository checkout"), ("opp115", "the folder holding OPP-115/"), ("mapp", "the folder holding MAPP_Corpus/")):
        s = sub.add_parser(name, help=f"convert {name}")
        s.add_argument("--raw", type=Path, required=True, help=hint)
        s.add_argument("--out", type=Path, required=True, help="output folder (keep it out of git)")
        if name == "c3pa":
            s.add_argument("--html", action="store_true", help="add uncovered sentences of the policy pages as weak negatives")
    r = sub.add_parser("report", help="count units per item and list items with no source")
    r.add_argument("--out", type=Path, required=True, help="folder holding the converted files")
    r.add_argument("--checklist", type=Path, required=True, help="checklist.yaml")
    args = p.parse_args(argv)
    if args.cmd == "c3pa":
        m = c3pa.convert(args.raw, args.out, with_html=args.html)
    elif args.cmd == "opp115":
        m = opp115.convert(args.raw, args.out)
    elif args.cmd == "mapp":
        m = mapp.convert(args.raw, args.out)
    else:
        cov = report.run(args.out, args.checklist)
        for problem in cov["problems"]:
            print("PROBLEM:", problem, file=sys.stderr)
        print((args.out / "coverage.md").read_text(encoding="utf-8"))
        return 1 if cov["problems"] else 0
    print(m["counts"]["units"], "units,", m["counts"]["documents"], "documents")
    return 0


if __name__ == "__main__":
    sys.exit(main())
