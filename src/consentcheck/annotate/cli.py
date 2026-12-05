"""`consentcheck annotate serve` and `consentcheck annotate validate`."""

from __future__ import annotations

import argparse
import sys
import webbrowser
from pathlib import Path

from consentcheck.annotate.library import DocLibrary
from consentcheck.annotate.server import App, make_server
from consentcheck.annotate.spec import SpecError, find_checklist, load_spec
from consentcheck.annotate.store import Store, StoreError
from consentcheck.annotate.validate import validate_path


def add_parser(sub: argparse._SubParsersAction) -> None:
    annotate = sub.add_parser("annotate", help="label sentences in a local page, and validate annotation files")
    actions = annotate.add_subparsers(dest="annotate_command", required=True)

    serve = actions.add_parser("serve", help="open the annotation page (127.0.0.1 only, works offline)")
    serve.add_argument("--gold", required=True, help="folder for annotation files, outside the code repository (the draft repo's corpus/gold)")
    serve.add_argument("--round", required=True, help="pilot, calibration or gold")
    serve.add_argument("--annotator", required=True, help="your id: A1, A2 ...")
    serve.add_argument("--manifest", required=True, help="CSV of the documents to label (crawl or pilot manifest)")
    serve.add_argument("--data", required=True, help="folder holding the texts the manifest points to")
    serve.add_argument("--checklist", help="checklist YAML (default: the draft repo's docs/checklist.yaml)")
    serve.add_argument("--guideline", default="v1", help="guideline version written into new files (default v1)")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--no-blind", action="store_true", help="allow read-only access to other annotators' files, for adjudication")
    serve.add_argument("--allow-edit-complete", action="store_true", help="let complete files be changed (the guideline says not to)")
    serve.add_argument("--open", action="store_true", help="open the page in the default browser")
    serve.set_defaults(func=cmd_serve)

    validate = actions.add_parser("validate", help="check annotation files against the rules in docs/annotation.md section 12.3")
    validate.add_argument("path", help="an annotation file, or a folder searched for .json files")
    validate.add_argument("--checklist", help="checklist YAML (default: the draft repo's docs/checklist.yaml)")
    validate.add_argument("--manifest", help="manifest CSV, to check the text hash and the segment offsets")
    validate.add_argument("--data", help="folder holding the texts the manifest points to")
    validate.set_defaults(func=cmd_validate)


def cmd_serve(args: argparse.Namespace) -> int:
    try:
        spec = load_spec(find_checklist(args.checklist))
        store = Store(args.gold, args.round, args.annotator, blind=not args.no_blind)
    except (SpecError, StoreError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    library = DocLibrary.open(args.manifest, args.data)
    if not library.docs:
        print("error: the manifest lists no document with a text under --data", file=sys.stderr)
        return 2
    app = App(spec, library, store, args.guideline, args.allow_edit_complete)
    server = make_server(app, args.port)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    mode = "blind" if store.blind else "not blind"
    print(f"{len(library.docs)} documents, checklist {spec.version}, annotator {args.annotator} ({mode}); files go to {store.folder()}")
    print(f"Open {url}   (Ctrl+C to stop)")
    if args.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    try:
        spec = load_spec(find_checklist(args.checklist))
    except SpecError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    if bool(args.manifest) != bool(args.data):
        print("error: give --manifest and --data together", file=sys.stderr)
        return 2
    library = DocLibrary.open(args.manifest, args.data) if args.manifest else None
    if not Path(args.path).exists():
        print(f"error: {args.path} does not exist", file=sys.stderr)
        return 2
    results = validate_path(args.path, spec, library)
    bad = warned = 0
    for path, issues in results.items():
        errs = [i for i in issues if i.level == "error"]
        bad += len(errs)
        warned += len(issues) - len(errs)
        print(f"{path}: {'ok' if not errs else f'{len(errs)} error(s)'}")
        for issue in issues:
            print(f"  {issue}")
    print(f"{len(results)} file(s), {bad} error(s), {warned} warning(s)")
    return 1 if bad or not results else 0
