"""The local annotation page: a small HTTP server on 127.0.0.1 that serves one page and a JSON interface.

It makes no outgoing connections and the page loads nothing from the network. Writes need a per-run token, and the
Host header must name this machine, so another web page in the browser cannot talk to it."""

from __future__ import annotations

import json
import secrets
import threading
from dataclasses import asdict
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from urllib.parse import parse_qs, urlsplit

from consentcheck.annotate import model
from consentcheck.annotate.library import DocLibrary
from consentcheck.annotate.spec import (
    ALSO_RECORD, ALSO_RECORD_CHOICES, FLAGS, HESITATION_TYPES, KIND_ARTEFACT, NA_RULE_ITEMS, SCOPES, TAGS, VALUES, Spec,
)
from consentcheck.annotate.store import BlindError, Store, StoreError
from consentcheck.annotate.validate import Issue, errors, validate_document, validate_site

MAX_BODY = 8_000_000


class ApiError(Exception):
    def __init__(self, status: int, message: str, issues: list[Issue] | None = None) -> None:
        super().__init__(message)
        self.status, self.message, self.issues = status, message, issues or []


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class App:
    def __init__(self, spec: Spec, library: DocLibrary, store: Store, guideline: str = "v1",
                 allow_edit_complete: bool = False) -> None:
        self.spec, self.library, self.store = spec, library, store
        self.guideline = guideline
        self.allow_edit_complete = allow_edit_complete
        self.token = secrets.token_urlsafe(24)
        self.lock = threading.Lock()

    # -- reading ---------------------------------------------------------------------------------------------

    def state(self) -> dict:
        docs = []
        for m in self.library.list():
            saved = self.store.load_doc(m.doc_id)
            docs.append({
                "doc_id": m.doc_id, "domain": m.domain, "kind": m.kind, "url": m.url,
                "status": saved["status"] if saved else "not_started",
                "minutes": saved.get("minutes") if saved else None,
                "segments": len(saved["segments"]) if saved else None,
                "tagged": sum(1 for s in saved["segments"] if s["items"] or s["tags"]) if saved else None,
            })
        items = [{"id": i.id, "duty": i.duty, "kinds": [k for k in KIND_ARTEFACT if self.spec.applies(i.id, k)],
                  "na_rule": i.id in NA_RULE_ITEMS, "site": "site" in i.artefacts,
                  "also": list(ALSO_RECORD.get(i.id, ())),
                  "choices": {k: list(v) for (iid, k), v in ALSO_RECORD_CHOICES.items() if iid == i.id}}
                 for i in self.spec.labelled()]
        return {"annotator": self.store.annotator, "round": self.store.round, "blind": self.store.blind,
                "guideline": self.guideline, "checklist": self.spec.version, "items": items, "tags": list(TAGS),
                "flags": list(FLAGS), "values": list(VALUES), "scopes": list(SCOPES),
                "hesitation_types": list(HESITATION_TYPES), "docs": docs, "domains": self.library.domains(),
                "sites": {d: self.store.load_site(d) is not None for d in self.library.domains()}}

    def _base(self, doc_id: str, annotator: str | None = None) -> tuple[dict, bool]:
        loaded = self.library.load(doc_id)
        saved = self.store.load_doc(doc_id, annotator)
        if saved is not None:
            return saved, True
        return model.new_document(loaded, self.spec, self.store.round, self.store.annotator, self.guideline), False

    def get_document(self, doc_id: str, annotator: str | None = None) -> dict:
        if doc_id not in self.library.docs:
            raise ApiError(404, "no such document")
        loaded = self.library.load(doc_id)
        annotation, existed = self._base(doc_id, annotator)
        headings = {(s.start, s.end): s.heading_path for s in loaded.segments}
        segments = [{"seg_id": s["seg_id"], "start": s["start"], "end": s["end"], "text": loaded.text[s["start"]:s["end"]],
                     "heading_path": headings.get((s["start"], s["end"]), [])} for s in annotation["segments"]]
        drift = [(s["seg_id"], s["start"], s["end"]) for s in annotation["segments"]] != \
                [(g.seg_id, g.start, g.end) for g in loaded.segments]
        readonly = bool(annotator and annotator != self.store.annotator) or \
            (annotation["status"] == "complete" and not self.allow_edit_complete)
        return {"meta": asdict(loaded.meta) | {"text_path": None, "headings_from": None}, "segments": segments,
                "annotation": annotation, "readonly": readonly, "existed": existed, "drift": drift,
                "issues": [str(i) for i in validate_document(annotation, self.spec, self.library)]}

    # -- writing ---------------------------------------------------------------------------------------------

    def _merge(self, doc_id: str, payload: dict) -> dict:
        base, _ = self._base(doc_id)
        if base["status"] == "complete" and not self.allow_edit_complete:
            raise ApiError(409, "this document is complete and cannot be changed; write a hesitation instead")
        client_segments = payload.get("segments")
        if not isinstance(client_segments, list) or [s.get("seg_id") for s in client_segments if isinstance(s, dict)] \
                != [s["seg_id"] for s in base["segments"]]:
            raise ApiError(400, "the sentences in the request are not the sentences of this document")
        data = json.loads(json.dumps(base))
        for mine, theirs in zip(data["segments"], client_segments):
            for key in ("items", "tags", "flags", "note"):
                if key in theirs:
                    mine[key] = theirs[key]
        for key in ("items", "doc_flags", "hesitations", "minutes"):
            if key in payload:
                data[key] = payload[key]
        if isinstance(payload.get("minutes"), (int, float)) and not isinstance(payload.get("minutes"), bool):
            data["minutes"] = round(max(float(payload["minutes"]), 0), 2)
        if data["started_at"] is None:
            data["started_at"] = now_utc()
        return data

    def save_document(self, doc_id: str, payload: dict, complete: bool = False) -> dict:
        if doc_id not in self.library.docs:
            raise ApiError(404, "no such document")
        with self.lock:
            data = self._merge(doc_id, payload)
            if complete:
                data["status"] = "complete"
                data["finished_at"] = now_utc()
            issues = validate_document(data, self.spec, self.library)
            shape = [i for i in issues if i.rule == 1 and i.level == "error"]
            if shape:
                raise ApiError(400, "the request is malformed", shape)
            if complete and errors(issues):
                data["status"], data["finished_at"] = "in_progress", None
            self.store.save_doc(doc_id, data)
        return {"saved": True, "status": data["status"], "issues": [str(i) for i in issues],
                "blocking": [str(i) for i in errors(issues)]}

    def check_document(self, doc_id: str, payload: dict) -> dict:
        with self.lock:
            data = self._merge(doc_id, payload)
            data["status"], data["finished_at"] = "complete", now_utc()
            return {"issues": [str(i) for i in validate_document(data, self.spec, self.library)]}

    def prefill_document(self, doc_id: str, payload: dict) -> dict:
        with self.lock:
            data = self._merge(doc_id, payload)
        return {"annotation": model.prefill_document(data, self.spec)}

    # -- sites -----------------------------------------------------------------------------------------------

    def _site_context(self, domain: str) -> tuple[list[str], dict[str, dict]]:
        metas = self.library.of_domain(domain)
        if not metas:
            raise ApiError(404, "no such site")
        docs = {m.doc_id: d for m in metas if (d := self.store.load_doc(m.doc_id)) and d["status"] == "complete"}
        return [m.doc_id for m in metas if m.doc_id in docs], docs

    def get_site(self, domain: str) -> dict:
        ids, docs = self._site_context(domain)
        saved = self.store.load_site(domain)
        if saved is None:
            metas = [m for m in self.library.of_domain(domain) if m.doc_id in docs]
            snaps = {m.snapshot for m in metas}
            saved = model.new_site(domain, snaps.pop() if len(snaps) == 1 else None, ids, self.spec,
                                   self.store.round, self.store.annotator, self.guideline)
        candidates: dict[str, list[dict]] = {i: [] for i in self.spec.site_items}
        for doc_id in saved["doc_ids"]:
            doc = docs.get(doc_id) or self.store.load_doc(doc_id)
            if not doc:
                continue
            text = self.library.load(doc_id).text
            for s in doc["segments"]:
                for iid in s["items"]:
                    if iid in candidates:
                        candidates[iid].append({"doc_id": doc_id, "seg_id": s["seg_id"], "text": text[s["start"]:s["end"]]})
        missing = [m.doc_id for m in self.library.of_domain(domain) if m.doc_id not in ids]
        return {"site": saved, "candidates": candidates, "not_complete": missing,
                "kinds": {m.doc_id: m.kind for m in self.library.of_domain(domain)},
                "issues": [str(i) for i in validate_site(saved, self.spec, self.store.docs_of(saved["doc_ids"]))]}

    def save_site(self, domain: str, payload: dict) -> dict:
        ids, docs = self._site_context(domain)
        with self.lock:
            saved = self.store.load_site(domain)
            base = saved or model.new_site(domain, payload.get("snapshot"), ids, self.spec, self.store.round,
                                           self.store.annotator, self.guideline)
            data = json.loads(json.dumps(base))
            if "items" in payload:
                data["items"] = payload["items"]
            doc_ids = payload.get("doc_ids", data["doc_ids"])
            if not isinstance(doc_ids, list) or any(d not in {m.doc_id for m in self.library.of_domain(domain)} for d in doc_ids):
                raise ApiError(400, "doc_ids must be documents of this site")
            data["doc_ids"] = doc_ids
            issues = validate_site(data, self.spec, self.store.docs_of(doc_ids))
            shape = [i for i in issues if i.rule == 1]
            if shape:
                raise ApiError(400, "the request is malformed", shape)
            self.store.save_site(domain, data)
        return {"saved": True, "issues": [str(i) for i in issues]}

    def prefill_site(self, domain: str, payload: dict) -> dict:
        ids, docs = self._site_context(domain)
        saved = self.store.load_site(domain)
        site = json.loads(json.dumps(saved or model.new_site(domain, None, ids, self.spec, self.store.round,
                                                           self.store.annotator, self.guideline)))
        if "items" in payload:
            site["items"] = payload["items"]
        return {"site": model.prefill_site(site, self.store.docs_of(site["doc_ids"]))}

    # -- page ------------------------------------------------------------------------------------------------

    def page(self) -> bytes:
        html = resources.files("consentcheck.annotate").joinpath("page.html").read_text(encoding="utf-8")
        return html.replace("__TOKEN__", self.token).encode("utf-8")


def make_handler(app: App, port_holder: list[int]):
    class Handler(BaseHTTPRequestHandler):
        server_version = "annotate"

        def log_message(self, *args) -> None:
            pass

        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, payload: dict) -> None:
            self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _host_ok(self) -> bool:
            host = self.headers.get("Host", "")
            return host in {f"127.0.0.1:{port_holder[0]}", f"localhost:{port_holder[0]}"}

        def _handle(self, method: str) -> None:
            try:
                if not self._host_ok():
                    raise ApiError(403, "unexpected Host header")
                url = urlsplit(self.path)
                query = {k: v[0] for k, v in parse_qs(url.query).items()}
                if method == "GET" and url.path == "/":
                    return self._send(200, app.page(), "text/html; charset=utf-8")
                if not url.path.startswith("/api/"):
                    raise ApiError(404, "not found")
                body: dict = {}
                if method in ("PUT", "POST"):
                    if self.headers.get("X-Token") != app.token:
                        raise ApiError(403, "missing or wrong token")
                    length = int(self.headers.get("Content-Length") or 0)
                    if length > MAX_BODY:
                        raise ApiError(413, "request too large")
                    try:
                        body = json.loads(self.rfile.read(length) or b"{}")
                    except json.JSONDecodeError as err:
                        raise ApiError(400, f"bad JSON: {err}") from err
                    if not isinstance(body, dict):
                        raise ApiError(400, "the body must be an object")
                self._json(200, self._route(method, url.path, query, body))
            except ApiError as err:
                self._json(err.status, {"error": err.message, "issues": [str(i) for i in err.issues]})
            except BlindError as err:
                self._json(403, {"error": str(err)})
            except StoreError as err:
                self._json(400, {"error": str(err)})
            except KeyError:
                self._json(404, {"error": "not found"})

        def _route(self, method: str, path: str, q: dict, body: dict) -> dict:
            doc, domain = q.get("doc", ""), q.get("domain", "")
            if method == "GET":
                if path == "/api/state":
                    return app.state()
                if path == "/api/doc":
                    return app.get_document(doc, q.get("annotator"))
                if path == "/api/site":
                    return app.get_site(domain)
            elif method == "PUT":
                if path == "/api/doc":
                    return app.save_document(doc, body, complete=bool(q.get("complete")))
                if path == "/api/site":
                    return app.save_site(domain, body)
            elif method == "POST":
                if path == "/api/check":
                    return app.check_document(doc, body)
                if path == "/api/prefill":
                    return app.prefill_document(doc, body)
                if path == "/api/site/prefill":
                    return app.prefill_site(domain, body)
            raise ApiError(404, "not found")

        def do_GET(self) -> None:
            self._handle("GET")

        def do_PUT(self) -> None:
            self._handle("PUT")

        def do_POST(self) -> None:
            self._handle("POST")

    return Handler


def make_server(app: App, port: int = 0) -> ThreadingHTTPServer:
    """Bind to 127.0.0.1 only. Port 0 picks a free port."""
    holder = [port]
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app, holder))
    holder[0] = server.server_address[1]
    server.daemon_threads = True
    return server
