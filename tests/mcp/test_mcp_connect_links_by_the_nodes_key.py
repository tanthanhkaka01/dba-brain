"""`dbabrain mcp connect` links with the node's own dbabrain key - one approval, and only the key's own account.

ORD 535 (2026-12-14): a new install was asked to approve twice on pages alike - once at `key-request` for the
key, again at `mcp connect` for the link - and the operator read the second as a key handed out again. `connect`
already refuses to start without a key, so the key is the proof: the node sends it, and dbabrain.dev answers a
node token for the account the key was signed for. The operator's bar: *a token of user1 never reaches user2's
dbabrain MCP*. So the node keeps a token only when the answer names its own key's account, and a refused key ends in
a sentence and never in a browser link asking again. Since 2.3 (the operator, 2026-12-17: no fallback) the key is the
only way: a service without the route links nothing and says so - the 0.38 device sign-in is gone. The plan and the
Worker's half: audits/20261214_plan_mcp_connect_by_the_nodes_key.md.

2.3 (the operator, 2026-12-17, plan 0b.15): *dbabrain.dev's address is a signed record*. The link goes to the address
the key names, signed (``srv``) - a key without one links nothing and says to get a new key - and the answer is kept
only with a server record (``dbbu1``) dbabrain.dev signed for that token and that very address; the relay then runs
at the record's address, and a node holding a token but no record (linked before 2.3) is told to relink, never
connected to an address nobody signed.
"""

from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from dbabrain.db import node_certificate
from dbabrain.lib import dbabrain_key as dk
from dbabrain.lib.frame_pass import sha256_hex
from dbabrain.mcp import relay

SERVER = "https://mcp.example"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class _Signer:
    """dbabrain.dev's signing, done here: a key for any account."""

    def __init__(self) -> None:
        self.private = Ed25519PrivateKey.generate()
        x = _b64(self.private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))
        self.skid = dk.skid_of(x)
        self.keys = {self.skid: x}

    def key(self, email: str, *, srv: str | None = SERVER) -> str:
        now = datetime.now(timezone.utc)
        payload = {"v": 1, "kid": "k-1", "sub": email, "plan": "free", "features": list(dk.FEATURES),
                   "iat": int(now.timestamp()), "exp": int((now + timedelta(days=14)).timestamp()),
                   "node": "n", "skid": self.skid, **({"srv": srv} if srv is not None else {})}
        body = f"{dk.PREFIX}.{_b64(json.dumps(payload).encode())}"
        return f"{body}.{_b64(self.private.sign(body.encode()))}"

    def record(self, token: str, *, server: str = SERVER) -> str:
        """The server record the Worker answers a link with (``dbbu1``)."""
        payload = {"v": 1, "skid": self.skid, "server": server, "node": sha256_hex(token), "issued_at": 1797494400}
        head = f"dbbu1.{_b64(json.dumps(payload).encode())}"
        return f"{head}.{_b64(self.private.sign(head.encode()))}"


class _Node:
    """A node: its secret store (the dbabrain key) and its row of the runtime store (``held``) as dicts."""

    def __init__(self, secrets: dict[str, str], **held: str) -> None:
        self._store = dict(secrets)
        self.held = dict(held)
        self.secrets_error = ""
        self._secrets = None
        self._redactor = None
        #: The settings as shipped: they state no service (``service_skid`` null).
        self.data_dir = Path(relay.__file__).resolve().parent / "catalogue"

    def secrets(self) -> dict[str, str]:
        return self._store

    def registration(self):
        return node_certificate.Held(node_id="n-1", **self.held)

    def hold(self, **changes):
        self.held.update(changes)
        return self.registration()


class _Worker:
    """dbabrain.dev as the node sees it: each POST recorded, answered from a script by path."""

    def __init__(self, **answers) -> None:
        self.answers = answers
        self.calls: list[tuple[str, dict, dict]] = []

    def __call__(self, url: str, body: dict, headers: dict | None = None):
        self.calls.append((url, body, dict(headers or {})))
        answer = self.answers[url.rsplit("/", 1)[-1]]
        return answer.pop(0) if isinstance(answer, list) else answer

    def paths(self) -> list[str]:
        return [url.removeprefix(SERVER) for url, _b, _h in self.calls]


@pytest.fixture
def signer() -> _Signer:
    return _Signer()


@pytest.fixture
def stored(monkeypatch) -> list[str]:
    kept: list[str] = []
    real = relay.store_token
    monkeypatch.setattr(relay, "store_token", lambda node, token, account, record: kept.append(token) or real(
        node, token, account, record))
    monkeypatch.setattr(relay, "machine_name", lambda: "node-one")
    return kept


def _connect(node, worker, signer, **kwargs) -> list[str]:
    ran: list[str] = []
    relay.connect_node(node, run=ran.append, post=worker, public_keys=signer.keys,
                       sleep=lambda _s: None, accounts_of=list, accounts_answered=lambda _terms: None,
                       ready=lambda: "", **kwargs)
    return ran


def _linked(signer, token: str, email: str = "user1@example.com", **more) -> tuple:
    """The Worker's answer to a link: the token, its account and the server record signed for that token."""
    return 200, {"node_token": token, "email": email, "server_record": signer.record(token), **more}


def test_a_node_with_an_active_key_links_with_it_and_no_browser(signer, stored, capsys):
    key = signer.key("user1@example.com")
    worker = _Worker(key=_linked(signer, "nt-1"))
    node = _Node({dk.KEY_REF: key})

    ran = _connect(node, worker, signer)

    assert worker.paths() == ["/node/link/key"]
    _url, body, headers = worker.calls[0]
    assert headers == {"authorization": f"Bearer {key}"} and body == {"node": "node-one"}
    assert stored == ["nt-1"] and ran == ["nt-1"]
    assert node.held == {"node_token": "nt-1", "account": "user1@example.com", "server_record": signer.record("nt-1")}
    said = capsys.readouterr().err
    assert "approve the code" not in said and "Open " not in said and "with this node's dbabrain key" in said
    assert f"at {SERVER}" in said


def test_an_answer_for_another_account_is_refused_and_nothing_is_kept(signer, stored):
    worker = _Worker(key=_linked(signer, "nt-of-user2", "user2@example.com"))

    with pytest.raises(relay.RelayError, match="not for this node's key's user1@example.com"):
        _connect(_Node({dk.KEY_REF: signer.key("user1@example.com")}), worker, signer)

    assert stored == []


def test_an_answer_with_no_token_is_refused(signer, stored):
    worker = _Worker(key=(200, {"email": "user1@example.com", "server_record": signer.record("")}))

    with pytest.raises(relay.RelayError, match="refused; nothing was stored"):
        _connect(_Node({dk.KEY_REF: signer.key("user1@example.com")}), worker, signer)

    assert stored == []


def test_a_key_the_service_refuses_names_key_request_and_never_opens_a_sign_in(signer, stored):
    worker = _Worker(key=(401, {"error": "a newer key of this account replaced it", "state": "replaced"}))

    with pytest.raises(relay.RelayError, match="dbabrain key-request"):
        _connect(_Node({dk.KEY_REF: signer.key("user1@example.com")}), worker, signer)

    assert worker.paths() == ["/node/link/key"] and stored == []


@pytest.mark.parametrize("status", [404, 405])
def test_a_service_without_the_route_links_nothing_and_never_opens_a_sign_in(signer, stored, status):
    worker = _Worker(key=(status, {}))

    with pytest.raises(relay.RelayError, match="links only with its dbabrain key; nothing was stored"):
        _connect(_Node({dk.KEY_REF: signer.key("user1@example.com")}), worker, signer)

    assert worker.paths() == ["/node/link/key"] and stored == []


def test_a_token_already_stored_is_used_and_nothing_is_asked(signer, stored):
    worker = _Worker()

    ran = _connect(_Node({dk.KEY_REF: signer.key("user1@example.com")}, node_token="kept",
                         server_record=signer.record("kept")), worker, signer)

    assert worker.calls == [] and ran == ["kept"]


def test_relink_asks_again_with_the_key_and_keeps_the_new_token(signer, stored):
    worker = _Worker(key=_linked(signer, "nt-new"))

    ran = _connect(_Node({dk.KEY_REF: signer.key("user1@example.com")}, node_token="old",
                         server_record=signer.record("old")), worker, signer, relink=True)

    assert worker.paths() == ["/node/link/key"] and stored == ["nt-new"] and ran == ["nt-new"]


def test_a_key_this_node_cannot_read_is_refused_before_anything_is_sent(signer, stored):
    worker = _Worker()
    other = _Signer().key("user1@example.com")  # signed by a key this node does not trust

    with pytest.raises(relay.RelayError, match="cannot be read"):
        _connect(_Node({dk.KEY_REF: other}), worker, signer)

    assert worker.calls == [] and stored == []


def test_a_node_without_a_key_is_told_to_ask_for_one(signer, stored):
    worker = _Worker()

    with pytest.raises(relay.RelayError, match="holds no dbabrain key"):
        _connect(_Node({}), worker, signer)

    assert worker.calls == []


def test_the_service_never_links_by_itself_even_with_a_key(signer, monkeypatch):
    node = _Node({dk.KEY_REF: signer.key("user1@example.com")}, node_token="by-hand",
                 server_record=signer.record("by-hand"))
    reads = iter(["", "by-hand"])  # not linked at first; then linked by hand, from another process
    monkeypatch.setattr(relay, "stored_token", lambda _n: next(reads))
    worker = _Worker()
    ran: list[str] = []

    relay.connect_node(node, wait_for_link=True, sleep=lambda _s: None, run=ran.append, post=worker,
                       accounts_of=list, accounts_answered=lambda _terms: None, ready=lambda: "",
                       public_keys=signer.keys)

    assert worker.calls == [] and ran == ["by-hand"]


# --------------------------------------------------------------------------- dbabrain.dev's address (2.3, plan 0b.15)
def test_the_link_goes_to_the_address_the_key_names(signer, stored):
    worker = _Worker(key=_linked(signer, "nt-1"))

    _connect(_Node({dk.KEY_REF: signer.key("user1@example.com")}), worker, signer)

    assert worker.calls[0][0] == f"{SERVER}/node/link/key"


def test_a_key_naming_no_address_links_nothing_and_says_to_get_a_new_key(signer, stored):
    worker = _Worker()

    with pytest.raises(relay.RelayError, match="dbabrain key-request"):
        _connect(_Node({dk.KEY_REF: signer.key("user1@example.com", srv=None)}), worker, signer)

    assert worker.calls == [] and stored == []


@pytest.mark.parametrize("record, why", [
    (lambda s: "", "holds no server record"),
    (lambda s: s.record("nt-other"), "another node token"),
    (lambda s: s.record("nt-1", server="https://elsewhere.example"), "names https://elsewhere.example"),
    (lambda s: _Signer().record("nt-1"), "not signed by dbabrain.dev"),
], ids=["none", "another token's", "another address", "not signed by dbabrain.dev"])
def test_a_link_whose_server_record_does_not_hold_is_refused_and_nothing_is_kept(signer, stored, record, why):
    worker = _Worker(key=_linked(signer, "nt-1", server_record=record(signer)))
    node = _Node({dk.KEY_REF: signer.key("user1@example.com")})

    with pytest.raises(relay.RelayError, match=why):
        _connect(node, worker, signer)

    assert stored == [] and node.held == {}


def test_a_node_linked_before_2_3_holds_no_record_and_is_told_to_relink(signer, stored):
    """No fallback (the operator, 2026-12-17): a token with no server record is never connected to a default
    address; the relay does not start, naming the relink."""
    ran: list[str] = []

    with pytest.raises(relay.RelayError, match="dbabrain mcp connect --relink"):
        relay.connect_node(_Node({dk.KEY_REF: signer.key("user1@example.com")}, node_token="old"), run=ran.append,
                           post=_Worker(), public_keys=signer.keys, sleep=lambda _s: None, accounts_of=list,
                           accounts_answered=lambda _terms: None, ready=lambda: "")

    assert ran == []
