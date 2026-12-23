"""A node registers its node_id with dbabrain.dev before anyone's account is added to it (2.3 A8, UC-440).

The certificate it keeps is also the key to the node's premium features (the operator, 2026-12-17): 14 days, rotated
by registering again, no automatic renewal - expired or absent is none.

The operator, 2026-12-17: *a node must register with dbabrain.dev before anyone's MCP account is added to it*, and
*the invite names the node_id - unique, made by dbabrain, never repeated*. The node makes its id once, in its
store (never ``data/``, which a deploy copies to another machine), registers it with its node token at the address its
server record names (``dbbu1``, 2.3: never a default), and keeps the certificate dbabrain.dev signs - and the server
record it answers with - only after checking them itself: the signature, its own node_id, the account it was linked
for, the token it holds now and the address it called. Both are kept in the node's one row of the store
(``db.node_certificate``, 2.3: never the secret file). Whatever adds a person (a user tie, an invitation) asks
``registration_of`` first, so a certificate of another node, another account or another token - a relink - is
refused, with its reason. Since 2.3 (the operator, 2026-12-17: no fallback) ``registration_of`` is the whole check:
the certificate offline, then dbabrain.dev's signed status about it (``dbbs1``, kept by ``keep_status`` only when its
signature and its node token are right) within the contact window N the certificate carries - dbabrain.dev's, signed
into it (plan 0b item 16; a certificate without one is not valid). The Worker's half:
``connector/worker/src/routes.ts`` (``registerNode``, ``/node/status``) and ``node-link.ts``.

2.4.0.1 (the operator, 2026-12-18): the register states the build this process runs, with its files, and the node's
data recipient; the certificate signs the build as stated (dbabrain.dev records how it compares and refuses nothing
for it) and hands a data key wrapped to that recipient. A certificate signing another build, or whose data key is
missing, wrapped to another recipient or not the key its dkid names, is refused whole - nothing stored - so a node
never holds a certificate whose key it does not hold. The status ask states the build in two headers; dbabrain.dev's
word on it is recorded and never undoes the proof of contact.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import time
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from dbabrain.db import node_certificate
from dbabrain.lib import build_digest, dbabrain_key, node_registration, vault_file
from dbabrain.lib import frame_pass as fp
from dbabrain.mcp import relay

OWNER = "owner@example.com"
TOKEN = "node-token-1"
NODE_ID = "11111111-1111-4111-8111-111111111111"
SERVER = "https://w.example"
#: The contact window dbabrain.dev signs into the tests' certificates (N), and the marker that signs none.
CONTACT_SECONDS = 3600
_NO_CONTACT = object()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class _Signer:
    def __init__(self) -> None:
        self.private = Ed25519PrivateKey.generate()
        x = _b64(self.private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))
        self.skid = dbabrain_key.skid_of(x)
        self.keys = {self.skid: x}

    def certificate(self, *, node_id=NODE_ID, account=OWNER, token=TOKEN, prefix="dbbr1", valid_until=None,
                    contact=CONTACT_SECONDS, build=None, data_key=None) -> str:
        issued = int(time.time())
        payload = {"v": 1, "node_id": node_id, "admin_account": account, "node": fp.sha256_hex(token),
                   "registered_at": 1_800_000_000, "cert_id": "cert-1", "issued_at": issued,
                   "valid_until": issued + 1_209_600 if valid_until is None else valid_until, "skid": self.skid,
                   "build": build, "data_key": data_key}
        if contact is not _NO_CONTACT:
            payload["contact_seconds"] = contact
        head = f"{prefix}.{_b64(json.dumps(payload).encode())}"
        return f"{head}.{_b64(self.private.sign(head.encode()))}"

    def status(self, *, node_id=NODE_ID, token=TOKEN, cert_id="cert-1", state="active", checked=None) -> str:
        payload = {"v": 1, "skid": self.skid, "node_id": node_id, "node": fp.sha256_hex(token), "cert_id": cert_id,
                   "state": state, "checked_at": int(time.time()) if checked is None else checked}
        head = f"dbbs1.{_b64(json.dumps(payload).encode())}"
        return f"{head}.{_b64(self.private.sign(head.encode()))}"

    def server_record(self, *, token=TOKEN, server=SERVER) -> str:
        """dbabrain.dev's signed word on its address for one node token (``dbbu1``, 2.3)."""
        payload = {"v": 1, "skid": self.skid, "server": server, "node": fp.sha256_hex(token),
                   "issued_at": int(time.time())}
        head = f"dbbu1.{_b64(json.dumps(payload).encode())}"
        return f"{head}.{_b64(self.private.sign(head.encode()))}"


def wrap(key: bytes, recipient: str) -> str:
    """A data key wrapped with age to ``recipient``, as the Worker wraps it (base64url, no padding)."""
    pyrage, x25519 = vault_file._age()
    return _b64(pyrage.encrypt(key, [x25519.Recipient.from_str(recipient)]))


def data_key_for(recipient: str, key: bytes | None = None) -> dict:
    """``{dkid, recipient, wrapped}`` - a fresh key for ``recipient``, as ``connector/worker/src/data-key.ts`` hands it."""
    key = os.urandom(32) if key is None else key
    return {"dkid": hashlib.sha256(b"dbbd1-dkid" + key).hexdigest()[:16], "recipient": recipient,
            "wrapped": wrap(key, recipient)}


class _Node:
    """A linked node whose row of the store (``db.node_certificate.Held``) is a dict here - ``held``; its data
    identity, keyring and build records are fields too (``db.data_keys`` holds them in the store)."""

    def __init__(self, tmp_path: Path, server_record: str) -> None:
        self.held = {"node_token": TOKEN, "account": OWNER, "server_record": server_record}
        self.node_id = NODE_ID  # the shared store's one-row node_id (db.mcp_requests.node_id), here a field
        self.data_dir, self.secrets_error = tmp_path, None
        # The settings as shipped: they state no service of their own (service_skid null).
        shutil.copy(Path(relay.__file__).resolve().parent / "catalogue" / "mcp_tools.json", tmp_path)
        self._secrets = self._redactor = None
        self.identity, self.recipient = vault_file.new_identity()
        self.keyring: dict[str, str] = {}
        self.builds: list = []

    def secrets(self):
        return {}

    def registration(self):
        return node_certificate.Held(node_id=self.node_id, **self.held)

    def hold(self, **changes):
        self.held.update(changes)
        return self.registration()

    def data_recipient(self):
        return self.recipient

    def data_identity(self):
        return self.identity, self.recipient

    def keep_data_key(self, certificate):
        dkid = node_registration.signed_payload(certificate, public_keys=self.public_keys)["data_key"]["dkid"]
        self.keyring[dkid] = certificate
        return dkid

    def record_build(self, answer, *, cert_id):
        self.builds.append((answer, cert_id))
        return True


@pytest.fixture
def signer() -> _Signer:
    return _Signer()


@pytest.fixture
def node(tmp_path, monkeypatch, signer) -> _Node:
    made = _Node(tmp_path, signer.server_record())
    made.public_keys = signer.keys

    def node_id_of(n):
        if not n.node_id:
            raise relay.RelayError("this node's store holds no node_id - nothing was sent.")
        return n.node_id

    monkeypatch.setattr(relay, "node_id_of", node_id_of)
    return made


def _contact(node, signer, **status):
    """dbabrain.dev's signed status kept - the contact the whole registration needs, within the certificate's N."""
    node.held["status"] = signer.status(**status)


def _worker(signer, asked, status=200, record=None, **certificate):
    """dbabrain.dev's ``POST /node/register`` - the certificate signs the build the body states and hands a fresh data
    key wrapped to its recipient, unless a test gives ``build`` / ``data_key`` (None: none) itself."""
    def post(url, body, headers=None):
        asked.append((url, body, headers))
        if status != 200:
            return status, {"error": "this node_id is registered to another node"}
        stated = {"digest": body["build"]["digest"], "version": body["build"]["version"]}
        made = {"build": stated, "data_key": data_key_for(body["data_recipient"]), **certificate}
        return 200, {"certificate": signer.certificate(node_id=body["node_id"], **made),
                     "server_record": signer.server_record() if record is None else record}
    return post


def _register(node, signer, post=None, admin=OWNER):
    return relay.register_node(node, admin, post=post or _worker(signer, []), public_keys=signer.keys)


def _keep(node, payload):
    relay.store_registration(node, payload["certificate"], payload["server_record"])


def test_the_admin_registers_the_node_and_the_node_keeps_the_checked_certificate(node, signer):
    asked: list = []

    payload = _register(node, signer, _worker(signer, asked))

    node_id = NODE_ID
    running = build_digest.running()
    assert payload["node_id"] == node_id and payload["admin_account"] == OWNER
    assert asked == [("https://w.example/node/register", {
        "node_id": node_id, "admin_account": OWNER, "build": running.as_dict(with_files=True),
        "data_recipient": node.recipient}, {"authorization": f"Bearer {TOKEN}"})]
    assert payload["build"] == {"digest": running.digest, "version": running.version}
    assert "certificate" not in node.held and node.keyring == {}, "register_node writes nothing; the caller stores it"
    _keep(node, payload)
    assert node.keyring == {payload["data_key"]["dkid"]: payload["certificate"]}
    assert node.held["server_record"] == payload["server_record"]
    assert relay.certificate_of(node, public_keys=signer.keys)["node_id"] == node_id
    with pytest.raises(node_registration.RegistrationInvalid, match="no signed answer"):
        relay.registration_of(node, public_keys=signer.keys)
    _contact(node, signer)
    assert relay.registration_of(node, public_keys=signer.keys)["node_id"] == node_id


def test_an_admin_other_than_the_linked_account_is_refused_before_anything_is_sent(node, signer):
    asked: list = []

    with pytest.raises(relay.RelayError, match="a node's admin is the account it was linked for"):
        _register(node, signer, _worker(signer, asked), admin="someone@example.com")

    assert asked == []


def test_the_node_id_is_the_shared_stores_one_for_the_master_and_the_worker(monkeypatch):
    """The operator, 2026-12-17: *the node_id is shared by the master and the worker* - read from the store both use.
    A store that cannot be read, or holds none, is a refusal - never a node that goes on with no node_id."""
    from dbabrain.db import mcp_requests
    from dbabrain.db.store import DbaBrainStore

    stores: list = []
    monkeypatch.setattr(DbaBrainStore, "from_config", classmethod(lambda cls, config: stores.append(config) or "store"))
    monkeypatch.setattr(mcp_requests, "node_id", lambda store: NODE_ID if store == "store" else "")
    shared = type("N", (), {"config": lambda self: {"store": "shared"}})()

    assert relay.node_id_of(shared) == NODE_ID and stores == [{"store": "shared"}]

    monkeypatch.setattr(mcp_requests, "node_id", lambda store: 1 / 0)
    with pytest.raises(relay.RelayError, match="node_id cannot be read from its store"):
        relay.node_id_of(shared)
    monkeypatch.setattr(mcp_requests, "node_id", lambda store: "")
    with pytest.raises(relay.RelayError, match="holds no node_id"):
        relay.node_id_of(shared)


@pytest.mark.parametrize("certificate, reason", [
    ({"account": "someone@example.com"}, "registration's admin is someone@example.com"),
    ({"token": "another-token"}, "another node token"),
    ({"prefix": "dbbf1"}, "no registration certificate"),
])
def test_a_certificate_that_does_not_hold_for_this_node_is_refused_and_nothing_is_stored(node, signer, certificate, reason):
    with pytest.raises(relay.RelayError, match=reason):
        _register(node, signer, _worker(signer, [], **certificate))

    assert "certificate" not in node.held
    with pytest.raises(node_registration.RegistrationInvalid, match="no registration certificate"):
        relay.registration_of(node, public_keys=signer.keys)


# --- the build and the data key (2.4.0.1) -----------------------------------------------------------------------------
def test_a_changed_build_registers_as_any_other_and_gets_its_data_key(node, signer, monkeypatch):
    """The operator, 2026-12-18: *record the build only* - whatever digest the node measures, the register goes on."""
    changed = build_digest.BuildDigest(digest="e" * 64, version="2.90.02", files=(("dbabrain/x.py", 1, "f" * 64),))
    monkeypatch.setattr(build_digest, "_RUNNING", changed)
    asked: list = []

    payload = _register(node, signer, _worker(signer, asked))

    assert asked[0][1]["build"] == {"digest": "e" * 64, "version": "2.90.02", "file_count": 1,
                                    "files": [["dbabrain/x.py", 1, "f" * 64]]}
    assert payload["build"] == {"digest": "e" * 64, "version": "2.90.02"} and payload["data_key"]["dkid"]


def test_a_build_that_cannot_be_measured_sends_nothing(node, signer, monkeypatch):
    def unmeasurable():
        raise build_digest.BuildDigestError("dbabrain/lib/link.py is a symbolic link")
    monkeypatch.setattr(build_digest, "running", unmeasurable)
    asked: list = []

    with pytest.raises(relay.RelayError, match="cannot be measured .*symbolic link.*nothing was sent"):
        _register(node, signer, _worker(signer, asked))

    assert asked == []


def _another_recipient() -> str:
    return vault_file.new_identity()[1]


@pytest.mark.parametrize("certificate, why", [
    ({"build": {"digest": "0" * 64, "version": "2.1.0"}}, "signs build .* not the one this node stated"),
    ({"build": None}, "signs build null"),
    ({"data_key": None}, "carries no data key"),
    ({"data_key": "another recipient"}, "wrapped to age1.*not this node's"),
    ({"data_key": "a dkid not its key's"}, "is not the key its dkid"),
    ({"data_key": "16 bytes"}, "is 16 bytes, not 32"),
    ({"data_key": "not age"}, "does not open with this node's identity"),
], ids=["another build", "no build", "no data key", "another recipient", "another dkid", "a short key", "not age"])
def test_a_certificate_whose_build_or_data_key_does_not_hold_is_refused_and_nothing_is_stored(node, signer,
                                                                                            certificate, why):
    made = {"another recipient": lambda: data_key_for(_another_recipient()),
            "a dkid not its key's": lambda: {**data_key_for(node.recipient), "dkid": "0123456789abcdef"},
            "16 bytes": lambda: {**data_key_for(node.recipient), "dkid": hashlib.sha256(b"dbbd1-dkid" + b"k" * 16)
                                 .hexdigest()[:16], "wrapped": wrap(b"k" * 16, node.recipient)},
            "not age": lambda: {**data_key_for(node.recipient), "wrapped": _b64(b"not an age file")}}
    value = certificate.get("data_key")
    if isinstance(value, str):
        certificate = {"data_key": made[value]()}

    with pytest.raises(relay.RelayError, match=why):
        _register(node, signer, _worker(signer, [], **certificate))

    assert "certificate" not in node.held and node.keyring == {}


def test_a_status_ask_states_the_build_and_records_dbabrain_devs_word_on_it(node, signer):
    running = build_digest.running()
    word = {"digest": running.digest, "version": running.version, "state": "changed", "why": "2 files differ",
            "differing": ["dbabrain/a.py", "dbabrain/b.py"], "differing_count": 2}
    seen: list = []

    def get(url, headers):
        seen.append(headers)
        return 200, {"cert_id": "cert-1", "state": "active", "signed": signer.status(), "build": word}

    payload = relay.keep_status(node, get=get, public_keys=signer.keys)

    assert seen == [{"authorization": f"Bearer {TOKEN}", "x-dbabrain-build": running.digest,
                     "x-dbabrain-version": running.version}]
    assert payload["state"] == "active" and payload["build"]["recorded"] is True
    assert node.builds == [(word, "cert-1")]


@pytest.mark.parametrize("word, why", [
    (None, "says nothing of the build"),
    ({"digest": "0" * 64, "version": "2.1.0", "state": "release"}, "not this one"),
], ids=["a Worker before 2.4.0.1", "another build's word"])
def test_a_build_word_that_is_not_about_this_build_is_not_recorded_and_the_contact_still_holds(node, signer, word, why):
    def get(url, headers):
        return 200, {"signed": signer.status(), **({"build": word} if word else {})}

    payload = relay.keep_status(node, get=get, public_keys=signer.keys)

    assert node.held["status"] and payload["build"]["recorded"] is False and why in payload["build"]["why"]
    assert node.builds == []


def test_a_certificate_signed_by_a_key_dbabrain_does_not_ship_is_refused(node, signer):
    forger = _Signer()

    with pytest.raises(relay.RelayError, match="not signed by dbabrain.dev"):
        _register(node, signer, _worker(forger, []))


def test_a_certificate_for_another_node_id_counts_as_none(node, signer):
    node.held["certificate"] = signer.certificate(node_id="22222222-2222-4222-8222-222222222222")
    _contact(node, signer)

    assert "another node_id" in relay.registration_why(node, public_keys=signer.keys)
    with pytest.raises(node_registration.RegistrationInvalid, match="another node_id"):
        node_registration.check_certificate(node.held["certificate"], node_id=NODE_ID, account=OWNER,
                                            node_token=TOKEN, now=time.time(), public_keys=signer.keys)


def test_a_relink_makes_the_registration_another_tokens_until_the_node_registers_again(node, signer):
    _keep(node, _register(node, signer))
    _contact(node, signer)
    assert relay.registration_of(node, public_keys=signer.keys)
    node.held["node_token"] = "node-token-2"

    assert "another node token" in relay.registration_why(node, public_keys=signer.keys)


def test_dbabrain_dev_refusing_the_registration_stores_nothing(node, signer):
    with pytest.raises(relay.RelayError, match="did not register this node .409"):
        _register(node, signer, _worker(signer, [], status=409))

    assert "certificate" not in node.held


def test_a_node_not_linked_or_not_knowing_its_account_registers_nothing(node, signer):
    asked: list = []
    node.held.pop("account")
    with pytest.raises(relay.RelayError, match="does not know the account"):
        relay.register_node(node, OWNER, post=_worker(signer, asked), public_keys=signer.keys)
    node.held.pop("node_token")
    with pytest.raises(relay.RelayError, match="not linked"):
        relay.register_node(node, OWNER, post=_worker(signer, asked), public_keys=signer.keys)
    node.held["node_token"], node.held["account"] = TOKEN, OWNER
    node.node_id = ""
    with pytest.raises(relay.RelayError, match="holds no node_id"):
        relay.register_node(node, OWNER, post=_worker(signer, asked), public_keys=signer.keys)

    assert asked == []


# --- the certificate as the node's key: verify_certificate, its term, its status -----------------------------------
def _verify(signer, text, *, node_id=NODE_ID, token=TOKEN, now=None):
    return node_registration.verify_certificate(text, node_id=node_id, token_sha256=fp.sha256_hex(token),
                                                now=time.time() if now is None else now, public_keys=signer.keys)


def test_a_certificate_of_this_node_and_token_within_its_term_is_verified_with_its_valid_until(signer):
    payload = _verify(signer, signer.certificate(valid_until=2_000_000_000), now=1_999_999_999)

    assert (payload["node_id"], payload["admin_account"], payload["valid_until"]) == (NODE_ID, OWNER, 2_000_000_000)


@pytest.mark.parametrize("make, kwargs, reason", [
    (lambda s: _Signer().certificate(), {}, "not signed by dbabrain.dev"),
    (lambda s: s.certificate(node_id="22222222-2222-4222-8222-222222222222"), {}, "another node_id"),
    (lambda s: s.certificate(token="another-token"), {}, "another node token"),
    (lambda s: s.certificate(valid_until=2_000_000_000), {"now": 2_000_000_000}, "has expired"),
    (lambda s: s.certificate(contact=_NO_CONTACT), {}, "no contact window.*dbabrain mcp register"),
    (lambda s: s.certificate(contact=0), {}, "not a whole number of seconds"),
    (lambda s: "dbbr1.e30.AAAA", {}, "not signed"),
    (lambda s: "", {}, "no registration certificate"),
])
def test_verify_certificate_refuses_with_the_reason(signer, make, kwargs, reason):
    with pytest.raises(node_registration.RegistrationInvalid, match=reason):
        _verify(signer, make(signer), **kwargs)


def test_registration_of_answers_the_verified_certificate_and_why_once_it_expired(node, signer):
    node.held["certificate"] = signer.certificate(valid_until=2_000_000_000)
    _contact(node, signer, checked=1_999_999_000)

    assert relay.registration_of(node, now=1_999_999_000, public_keys=signer.keys)["valid_until"] == 2_000_000_000
    with pytest.raises(node_registration.RegistrationInvalid, match="expired"):
        relay.registration_of(node, now=2_000_000_000, public_keys=signer.keys)
    assert "expired" in relay.registration_why(node, now=2_000_000_000, public_keys=signer.keys)
    assert relay.registration_why(node, now=1_999_999_000, public_keys=signer.keys) == ""


@pytest.mark.parametrize("change, why", [
    (lambda node, signer: node.held.update(certificate=signer.certificate(contact=_NO_CONTACT)), "no contact window"),
    (lambda node, signer: node.held.pop("status"), "no signed answer"),
    (lambda node, signer: _contact(node, signer, state="revoked"), "was revoked"),
    (lambda node, signer: _contact(node, signer, cert_id="cert-2"), "superseded"),
    (lambda node, signer: _contact(node, signer, checked=int(time.time()) - CONTACT_SECONDS - 1), "last confirmed"),
], ids=["no contact window in the certificate", "no signed status", "revoked", "superseded", "out of the window"])
def test_a_registration_whose_contact_does_not_hold_is_refused_with_why(node, signer, change, why):
    _keep(node, _register(node, signer))
    _contact(node, signer)
    change(node, signer)

    with pytest.raises(node_registration.RegistrationInvalid, match=why):
        relay.registration_of(node, public_keys=signer.keys)


def test_registering_again_rotates_and_may_ask_a_term(node, signer):
    asked: list = []

    relay.register_node(node, OWNER, post=_worker(signer, asked), public_keys=signer.keys, cert_seconds=86_400)

    assert asked[0][1]["cert_seconds"] == 86_400


def test_the_node_keeps_dbabrain_devs_signed_status_as_it_was_signed(node, signer):
    seen: list = []
    signed = signer.status()

    def get(url, headers):
        seen.append((url, headers))
        return 200, {"cert_id": "cert-1", "state": "active", "signed": signed}

    payload = relay.keep_status(node, get=get, public_keys=signer.keys)

    running = build_digest.running()
    assert payload["state"] == "active" and node.held["status"] == signed
    assert seen == [("https://w.example/node/status", {"authorization": f"Bearer {TOKEN}", "x-dbabrain-build":
                                                       running.digest, "x-dbabrain-version": running.version})]


@pytest.mark.parametrize("answer, why", [
    ((503, {"error": "the registry is unavailable"}), "did not say"),
    ((200, {"cert_id": "cert-1", "state": "active"}), "carries no status"),
    ("another key", "carries no status"),
    ("another token", "another node token"),
], ids=["503 with no signed answer", "an answer not signed", "another key's", "another token's"])
def test_an_answer_that_is_not_a_signed_status_about_this_node_is_not_kept(node, signer, answer, why):
    """A 503 is "no new proof" (connector/README.md): nothing is kept, and the status kept before ages out at N."""
    if answer == "another key":
        answer = (200, {"signed": _Signer().status()})
    elif answer == "another token":
        answer = (200, {"signed": signer.status(token="node-token-2")})

    with pytest.raises(relay.RelayError, match=why):
        relay.keep_status(node, get=lambda *_: answer, public_keys=signer.keys)

    assert "status" not in node.held


# --- dbabrain.dev's address: the server record (2.3, plan 0b.15) ---------------------------------------------------
@pytest.mark.parametrize("record, why", [
    ("", "holds no server record"),
    ("another token", "another node token"),
    ("another address", "names https://elsewhere.example, and this node called https://w.example"),
], ids=["none", "another token's", "another address"])
def test_a_registration_whose_server_record_does_not_hold_is_refused_and_nothing_is_stored(node, signer, record, why):
    record = {"another token": signer.server_record(token="node-token-2"),
              "another address": signer.server_record(server="https://elsewhere.example")}.get(record, record)

    with pytest.raises(relay.RelayError, match=why):
        _register(node, signer, _worker(signer, [], record=record))

    assert "certificate" not in node.held


def test_a_node_whose_server_record_does_not_hold_asks_nothing_and_names_the_relink(node, signer):
    """No record (a node linked before 2.3), or a forged one: never a default address - nothing is sent anywhere."""
    asked: list = []
    for record in ("", _Signer().server_record(), signer.server_record(token="node-token-2")):
        node.held["server_record"] = record
        with pytest.raises(relay.RelayError, match="dbabrain mcp connect --relink"):
            _register(node, signer, _worker(signer, asked))
        with pytest.raises(relay.RelayError, match="dbabrain mcp connect --relink"):
            relay.keep_status(node, get=lambda *a: asked.append(a), public_keys=signer.keys)

    assert asked == []


def test_registering_asks_at_the_address_the_server_record_names(node, signer):
    asked: list = []
    node.held["server_record"] = signer.server_record(server="https://DBB.example:8443")

    relay.register_node(node, OWNER, post=_worker(signer, asked, record=signer.server_record(
        server="https://dbb.example:8443")), public_keys=signer.keys)

    assert asked[0][0] == "https://dbb.example:8443/node/register"
