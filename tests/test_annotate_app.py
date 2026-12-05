import json
import socket
import threading
import urllib.error
import urllib.request

import pytest

from annotate_support import CONTACT_ID, POLICY_ID, env, item, seg_by_start, valid_document  # noqa: F401
from consentcheck.annotate import model
from consentcheck.annotate.library import DocLibrary
from consentcheck.annotate.server import App, make_server
from consentcheck.annotate.store import BlindError, Store, StoreError
from consentcheck.annotate.validate import validate_path
from consentcheck.cli import main


class Client:
    def __init__(self, app: App) -> None:
        self.app = app
        self.server = make_server(app)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def call(self, method, path, body=None, token=True, host=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, method=method)
        req.add_header("Host", host or f"127.0.0.1:{self.port}")
        if token:
            req.add_header("X-Token", self.app.token)
        try:
            with urllib.request.urlopen(req) as res:
                raw = res.read()
                return res.status, (json.loads(raw) if res.headers["Content-Type"].startswith("application/json") else raw.decode())
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read())

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def client(env):
    c = Client(App(env.spec, env.library, Store(env.gold, "pilot", "A1")))
    yield c
    c.close()


def labelled_payload(env, client):
    """What the page would send after the annotator has typed the labels of the valid fixture."""
    _, doc = client.call("GET", f"/api/doc?doc={POLICY_ID}")
    done = valid_document(env.library, env.spec)
    return doc, {"segments": done["segments"], "items": done["items"], "doc_flags": done["doc_flags"],
                 "hesitations": [{"ref": "D02", "type": "unclear-rule", "text": "purpose vs use"}], "minutes": 48}


def test_serves_only_on_loopback(client):
    assert client.server.server_address[0] == "127.0.0.1"


def test_page_loads_and_has_no_external_references(client):
    status, html = client.call("GET", "/")
    assert status == 200 and client.app.token in html
    assert "http://" not in html and "https://" not in html
    assert "<script src" not in html and "<link" not in html and "@import" not in html


def test_state_lists_documents_and_items_for_each_kind(client):
    _, state = client.call("GET", "/api/state")
    assert [d["status"] for d in state["docs"]] == ["not_started", "not_started"]
    policy_items = {i["id"] for i in state["items"] if "policy" in i["kinds"]}
    assert "D10" not in policy_items and "F1" not in policy_items and "F2" not in {i["id"] for i in state["items"]}
    assert {i["id"] for i in state["items"] if "contact" in i["kinds"]} == {"D05", "D06", "D07", "D09", "D16"}


def test_a_new_document_has_no_labels_but_the_fixed_na(client):
    status, doc = client.call("GET", f"/api/doc?doc={POLICY_ID}")
    assert status == 200 and doc["existed"] is False
    a = doc["annotation"]
    assert all(not s["items"] and not s["tags"] for s in a["segments"])
    fixed = {e["item_id"]: e["value"] for e in a["items"] if e["value"]}
    assert fixed == {"D10": "na", "D14": "na", "F1": "na"}
    assert doc["segments"][0]["text"] == "We collect your name and email address."
    assert doc["segments"][0]["heading_path"] == ["Privacy Policy", "What we collect"]


def test_save_and_reload_round_trip(env, client):
    _, payload = labelled_payload(env, client)
    status, saved = client.call("PUT", f"/api/doc?doc={POLICY_ID}", payload)
    assert status == 200 and saved["status"] == "in_progress"
    path = env.gold / "pilot" / "A1" / f"{POLICY_ID}.json"
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    status, again = client.call("GET", f"/api/doc?doc={POLICY_ID}")
    assert again["existed"] is True and again["annotation"] == on_disk
    assert again["annotation"]["segments"] == payload["segments"]
    assert again["annotation"]["items"] == payload["items"]
    assert again["annotation"]["hesitations"] == payload["hesitations"]
    assert again["annotation"]["minutes"] == 48 and again["annotation"]["started_at"]
    # a second save changes nothing but what was sent
    assert client.call("PUT", f"/api/doc?doc={POLICY_ID}", payload)[0] == 200
    assert json.loads(path.read_text(encoding="utf-8"))["segments"] == payload["segments"]


def test_complete_runs_the_validator_and_then_locks_the_file(env, client):
    doc, payload = labelled_payload(env, client)
    broken = next(e for e in payload["items"] if e["item_id"] == "D01")
    broken["evidence"] = []
    status, res = client.call("PUT", f"/api/doc?doc={POLICY_ID}&complete=1", payload)
    assert status == 200 and res["status"] == "in_progress" and any("rule 6" in b for b in res["blocking"])
    broken["evidence"] = [s["seg_id"] for s in payload["segments"] if "D01" in s["items"]]
    status, res = client.call("PUT", f"/api/doc?doc={POLICY_ID}&complete=1", payload)
    assert res["status"] == "complete" and res["blocking"] == []
    on_disk = json.loads((env.gold / "pilot" / "A1" / f"{POLICY_ID}.json").read_text(encoding="utf-8"))
    assert on_disk["status"] == "complete" and on_disk["finished_at"]
    assert not [i for i in validate_path(env.gold, env.spec, env.library)[str(env.gold / "pilot" / "A1" / f"{POLICY_ID}.json")] if i.level == "error"]
    status, locked = client.call("PUT", f"/api/doc?doc={POLICY_ID}", payload)
    assert status == 409
    assert client.call("GET", f"/api/doc?doc={POLICY_ID}")[1]["readonly"] is True


def test_the_page_cannot_change_offsets_or_the_sentences(env, client):
    doc, payload = labelled_payload(env, client)
    payload["segments"] = payload["segments"][:-1]
    assert client.call("PUT", f"/api/doc?doc={POLICY_ID}", payload)[0] == 400
    doc, payload = labelled_payload(env, client)
    true_start = payload["segments"][0]["start"]
    payload["segments"][0]["start"] += 1
    assert client.call("PUT", f"/api/doc?doc={POLICY_ID}", payload)[0] == 200
    saved = json.loads((env.gold / "pilot" / "A1" / f"{POLICY_ID}.json").read_text(encoding="utf-8"))
    assert saved["segments"][0]["start"] == true_start  # the offset in the request was ignored


def test_malformed_requests_are_refused_and_nothing_is_written(env, client):
    doc, payload = labelled_payload(env, client)
    payload["items"] = "oops"
    status, res = client.call("PUT", f"/api/doc?doc={POLICY_ID}", payload)
    assert status == 400 and res["issues"]
    assert not (env.gold / "pilot" / "A1" / f"{POLICY_ID}.json").exists()


def test_writes_need_the_token_and_the_right_host(client):
    assert client.call("PUT", f"/api/doc?doc={POLICY_ID}", {}, token=False)[0] == 403
    assert client.call("GET", "/api/state", host="evil.example:80")[0] == 403
    assert client.call("GET", "/api/state", host=f"localhost:{client.port}")[0] == 200


def test_unknown_document_and_unsafe_ids(client):
    assert client.call("GET", "/api/doc?doc=nope")[0] == 404
    assert client.call("GET", "/api/doc?doc=../../etc/passwd")[0] == 404
    assert client.call("GET", "/nothing")[0] == 404


def test_check_reports_problems_without_saving(env, client):
    doc, payload = labelled_payload(env, client)
    for e in payload["items"]:
        if e["item_id"] == "D05":
            e["value"], e["evidence"] = "absent", []
    status, res = client.call("POST", f"/api/check?doc={POLICY_ID}", payload)
    assert any("rule 9" in i for i in res["issues"])
    assert not (env.gold / "pilot" / "A1" / f"{POLICY_ID}.json").exists()


def test_prefill_uses_only_the_annotators_own_labels(env, client):
    done = valid_document(env.library, env.spec)
    _, doc = client.call("GET", f"/api/doc?doc={POLICY_ID}")
    items = doc["annotation"]["items"]  # only the fixed na filled in
    payload = {"segments": done["segments"], "items": items, "doc_flags": done["doc_flags"], "hesitations": [], "minutes": 1}
    _, res = client.call("POST", f"/api/prefill?doc={POLICY_ID}", payload)
    filled = {e["item_id"]: e for e in res["annotation"]["items"]}
    tagged = {i for s in done["segments"] for i in s["items"]}
    for iid, e in filled.items():
        if iid in tagged:
            assert e["value"] == "" and e["evidence"], iid  # evidence only; present or partial is the annotator's call
        elif iid in ("D11", "D15"):
            assert e["value"] == ""
        else:
            assert e["value"] in ("absent", "na") and e["evidence"] == []
    assert filled["D07"]["evidence"] == [s["seg_id"] for s in done["segments"] if "D07" in s["items"]]


def test_prefill_keeps_typed_values(env):
    done = valid_document(env.library, env.spec)
    item(done, "D02")["evidence"] = []
    typed = model.prefill_document(done, env.spec)
    assert item(typed, "D01")["value"] == "present" and item(typed, "D02")["value"] == "partial"
    assert item(typed, "D02")["evidence"] == [seg_by_start(done, env.library, "We collect")["seg_id"]]


def test_site_labels_round_trip(env, client):
    store = Store(env.gold, "pilot", "A1")
    store.save_doc(POLICY_ID, valid_document(env.library, env.spec))
    contact = model.new_document(env.library.load(CONTACT_ID), env.spec, "pilot", "A1", "v1")
    contact["segments"][0]["items"] = ["D07", "D09"]
    for e in contact["items"]:
        if e["value"] == "":
            tagged = e["item_id"] in ("D07", "D09")
            e["value"], e["evidence"] = ("partial", ["s0000"]) if tagged else ("absent", [])
    contact["status"], contact["started_at"], contact["finished_at"], contact["minutes"] = \
        "complete", "2026-12-06T04:30:00Z", "2026-12-06T04:40:00Z", 9
    store.save_doc(CONTACT_ID, contact)
    status, view = client.call("GET", "/api/site?domain=acme.example")
    assert status == 200 and set(view["site"]["doc_ids"]) == {POLICY_ID, CONTACT_ID}
    assert [e["item_id"] for e in view["site"]["items"]] == ["D05", "D06", "D07", "D09", "D16"]
    _, pre = client.call("POST", "/api/site/prefill?domain=acme.example", {"items": view["site"]["items"]})
    d07 = next(e for e in pre["site"]["items"] if e["item_id"] == "D07")
    assert d07["value"] == "" and {p["doc_id"] for p in d07["evidence"]} == {POLICY_ID, CONTACT_ID}
    d06 = next(e for e in pre["site"]["items"] if e["item_id"] == "D06")
    assert d06["value"] == "absent"
    for e in pre["site"]["items"]:
        if e["value"] == "":
            e["value"] = "present"
    status, saved = client.call("PUT", "/api/site?domain=acme.example", {"items": pre["site"]["items"]})
    assert status == 200 and saved["issues"] == []
    path = env.gold / "pilot" / "A1" / "sites" / "acme.example.json"
    assert not [i for i in validate_path(path, env.spec)[str(path)] if i.level == "error"]
    assert client.call("GET", "/api/site?domain=acme.example")[1]["site"]["items"] == pre["site"]["items"]


# blind mode
def test_blind_mode_keeps_one_annotators_files_from_the_other(env):
    a1 = Store(env.gold, "pilot", "A1")
    a1.save_doc(POLICY_ID, valid_document(env.library, env.spec))
    blind = Store(env.gold, "pilot", "A2")
    assert blind.load_doc(POLICY_ID) is None
    with pytest.raises(BlindError):
        blind.load_doc(POLICY_ID, annotator="A1")
    with pytest.raises(BlindError):
        blind.folder("A1")
    c = Client(App(env.spec, env.library, blind))
    try:
        assert c.call("GET", f"/api/doc?doc={POLICY_ID}&annotator=A1")[0] == 403
        _, doc = c.call("GET", f"/api/doc?doc={POLICY_ID}")
        assert doc["existed"] is False and doc["annotation"]["annotator"] == "A2"
        _, state = c.call("GET", "/api/state")
        assert state["blind"] is True and [d["status"] for d in state["docs"]] == ["not_started", "not_started"]
    finally:
        c.close()


def test_without_blind_mode_other_files_can_be_read_but_not_changed(env):
    Store(env.gold, "pilot", "A1").save_doc(POLICY_ID, valid_document(env.library, env.spec))
    c = Client(App(env.spec, env.library, Store(env.gold, "pilot", "ADJ", blind=False)))
    try:
        status, doc = c.call("GET", f"/api/doc?doc={POLICY_ID}&annotator=A1")
        assert status == 200 and doc["readonly"] is True and doc["annotation"]["annotator"] == "A1"
        assert c.call("GET", f"/api/doc?doc={POLICY_ID}")[1]["annotation"]["annotator"] == "ADJ"
    finally:
        c.close()


def test_store_refuses_bad_names(env):
    with pytest.raises(StoreError):
        Store(env.gold, "pilot", "../A1")
    with pytest.raises(StoreError):
        Store(env.gold, "../pilot", "A1")
    store = Store(env.gold, "pilot", "A1")
    for bad in ("../x", "a/b", "", ".hidden", "x..y"):
        with pytest.raises(StoreError):
            store.doc_path(bad)


def test_gold_folder_inside_the_code_repository_is_refused():
    import consentcheck.annotate as pkg
    from pathlib import Path

    repo = Path(pkg.__file__).resolve().parents[3]
    with pytest.raises(StoreError):
        Store(repo / "corpus" / "gold", "pilot", "A1")


# offline
def test_a_full_session_makes_no_connection_beyond_loopback(env, monkeypatch):
    attempts = []
    real = socket.socket.connect

    def guarded(self, address):
        host = address[0] if isinstance(address, tuple) else address
        attempts.append(host)
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise OSError("network is off")
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)
    c = Client(App(env.spec, env.library, Store(env.gold, "pilot", "A1")))
    try:
        doc, payload = labelled_payload(env, c)
        assert c.call("PUT", f"/api/doc?doc={POLICY_ID}&complete=1", payload)[1]["status"] == "complete"
        assert c.call("GET", "/api/site?domain=acme.example")[0] == 200
    finally:
        c.close()
    assert set(attempts) == {"127.0.0.1"}


# command line
def run_cli(*args):
    return main(["annotate", *args])


def test_cli_validate_exit_codes_and_output(env, capsys):
    good = valid_document(env.library, env.spec)
    folder = env.gold / "pilot" / "A1"
    Store(env.gold, "pilot", "A1").save_doc(POLICY_ID, good)
    flags = ["--checklist", str(env.root / "checklist.yaml"), "--manifest", str(env.manifest), "--data", str(env.data)]
    assert run_cli("validate", str(folder), *flags) == 0
    assert "0 error(s)" in capsys.readouterr().out
    bad = json.loads((folder / f"{POLICY_ID}.json").read_text(encoding="utf-8"))
    item(bad, "D05")["value"], item(bad, "D05")["evidence"] = "absent", []
    (folder / f"{POLICY_ID}.json").write_text(json.dumps(bad), encoding="utf-8")
    assert run_cli("validate", str(folder / f"{POLICY_ID}.json"), *flags) == 1
    out = capsys.readouterr().out
    assert "rule 9" in out and "1 error(s)" in out
    assert run_cli("validate", str(folder / "missing.json"), *flags) == 2
    assert run_cli("validate", str(folder), "--checklist", str(env.root / "checklist.yaml"), "--manifest", str(env.manifest)) == 2


def test_cli_serve_refuses_a_gold_folder_inside_the_code_repo(env, capsys):
    from pathlib import Path
    import consentcheck.annotate as pkg

    repo = Path(pkg.__file__).resolve().parents[3]
    code = run_cli("serve", "--gold", str(repo / "gold"), "--round", "pilot", "--annotator", "A1", "--manifest", str(env.manifest),
                   "--data", str(env.data), "--checklist", str(env.root / "checklist.yaml"))
    assert code == 2 and "code repository" in capsys.readouterr().err


def test_checklist_is_read_from_a_parameter_so_a_new_version_works(env, tmp_path):
    from consentcheck.annotate.spec import load_spec

    text = (env.root / "checklist.yaml").read_text(encoding="utf-8").replace("version: v1", "version: v2")
    text = text.replace("  - {id: X3, duty: Last updated, artefact: [policy]}\n", "  - {id: X3, duty: Last updated, artefact: [policy]}\n  - {id: X4, duty: New item, artefact: [policy]}\n")
    other = tmp_path / "v2.yaml"
    other.write_text(text, encoding="utf-8")
    spec = load_spec(other)
    a = model.new_document(env.library.load(POLICY_ID), spec, "pilot", "A1", "v1")
    assert a["checklist_version"] == "v2" and "X4" in [e["item_id"] for e in a["items"]]
