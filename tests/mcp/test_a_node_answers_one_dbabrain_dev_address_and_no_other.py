"""A node answers one address of dbabrain.dev, by one signing key - a request of the other is refused by the node.

The operator, 2026-12-22 (ORD 577): dbabrain's MCP is to have two addresses - a private one for one node and a named
list of emails, and a public one for everybody - *with at least two different private keys; a request of one must never
stray to the other or be mixed with it, and if it does the node refuses it too, because the key and the address are
wrong*.

Until then nothing in the node could have refused one: a pass was taken from **any** signing key the release ships, and
it did not say through which address it came. With a second key in the release, the public service could have signed for
the private node - the certificate, dbabrain.dev's word on it, and every request.

Now a link binds the node: its server record names the address and is signed by one key, and whatever the node reads
after it - certificate, status, pass - is read with that key alone and, for a pass, held to that address.

- happens: a request of the node's own service, right in everything, runs;
- must not happen: the other service's pass, right in everything but the key; the node's own key naming the other
  address; the other's certificate, status, server record or link; a renewal that moves the node; an account outside the
  node's own list, whatever its level;
- fails: a node bound to nothing, a list that cannot be read.
"""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from pathlib import Path

import pytest

from dbabrain.db import node_certificate as nc
from dbabrain.lib import dbabrain_key, frame_pass, mcp_users
from dbabrain.lib import node_registration as nr
from dbabrain.mcp import relay
from tests.lib.test_a_node_certificate_opens_the_premium_features import (
    ADMIN, NODE_ID, NOW, TOKEN, CertSigner, registered_node)

OWN, OTHER = "https://own.example", "https://other.example"
REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def two(monkeypatch):
    """The two services, each with a key of its own - and a release that ships the public half of both."""
    own, other = CertSigner(), CertSigner()
    both = {**own.keys, **other.keys}
    for module in (dbabrain_key, nr, frame_pass):
        monkeypatch.setattr(module, "SIGNING_PUBLIC_KEYS", both)
    return own, other


def _held(signer: CertSigner, *, by: CertSigner | None = None, server: str = OWN, **changes) -> nc.Held:
    """What the node holds: linked at ``server`` by ``signer``, its certificate and status signed by ``by``."""
    by = by or signer
    return nc.Held(**{"node_id": NODE_ID, "node_token": TOKEN, "account": ADMIN, "server_record": signer.record(server=server),
                      "certificate": by.certificate(), "status": by.status(), **changes})


def _pass(signer: CertSigner, **override) -> dict:
    body = '{"jsonrpc":"2.0","id":7,"method":"tools/list"}'
    now = int(NOW.timestamp())
    payload = {"v": 1, "id": "f-1", "user": ADMIN, "account": ADMIN, "node": frame_pass.sha256_hex(TOKEN),
               "body": frame_pass.sha256_hex(body), "iat": now, "exp": now + 120, "skid": signer.skid, "node_id": NODE_ID,
               "request_id": "0f0f0f0f-0f0f-4f0f-8f0f-0f0f0f0f0f0f", "server": OWN, **override}
    payload = {key: value for key, value in payload.items() if value is not None}
    from tests.lib.test_a_node_certificate_opens_the_premium_features import _b64

    head = f"{frame_pass.PREFIX}.{_b64(json.dumps(payload).encode())}"
    return {"id": "f-1", "headers": {"x-dbabrain-user": ADMIN}, "body": body,
            "pass": f"{head}.{_b64(signer.private.sign(head.encode()))}"}


def _answered(held: nc.Held, frame: dict) -> dict:
    """The check as the relay makes it: the key and the address read from what the node holds."""
    return frame_pass.check_pass(frame, node_token=held.node_token, account=held.account, now=NOW.timestamp(),
                                 seen=frame_pass.SeenIds(), node_id=NODE_ID, clock_slack_seconds=0,
                                 server=nc.server_of(held), public_keys=nc.bound_keys(held))


# --------------------------------------------------------------------------- #
# a request
# --------------------------------------------------------------------------- #
def test_a_request_of_the_nodes_own_service_runs(two):
    own, _other = two
    assert _answered(_held(own), _pass(own))["user"] == ADMIN


def test_the_other_services_key_is_refused_though_the_release_ships_it(two):
    """Right in everything else: this node's token, its node_id, its account, even the address."""
    own, other = two
    with pytest.raises(frame_pass.PassRefused) as refused:
        _answered(_held(own), _pass(other))
    assert str(refused.value) == frame_pass.WRONG_KEY


def test_a_pass_that_names_the_other_address_is_refused_though_the_key_is_right(two):
    own, _other = two
    with pytest.raises(frame_pass.PassRefused) as refused:
        _answered(_held(own), _pass(own, server=OTHER))
    assert str(refused.value) == frame_pass.WRONG_ADDRESS


def test_a_pass_that_names_no_address_is_refused(two):
    own, _other = two
    with pytest.raises(frame_pass.PassRefused, match="names no address it came through"):
        _answered(_held(own), _pass(own, server=None))


def test_a_refusal_tells_neither_address(two):
    """What is said goes back to whoever sent it: one service does not tell of the other."""
    for text in (frame_pass.WRONG_KEY, frame_pass.WRONG_ADDRESS, relay.NOT_ACCEPTED):
        assert "://" not in text and "example" not in text


def test_a_key_and_a_name_that_disagree_are_refused_as_a_forgery(two):
    own, other = two
    with pytest.raises(frame_pass.PassRefused, match="not signed by dbabrain.dev"):
        _answered(_held(own), _pass(other, skid=own.skid))


# --------------------------------------------------------------------------- #
# what the node holds
# --------------------------------------------------------------------------- #
def _standing(monkeypatch, tmp_path, held) -> nr.CertificateStanding:
    from tests.lib.test_a_node_certificate_opens_the_premium_features import ACTIVE_ADMIN, ADMIN_LEVEL, DATA_KEY_IDS

    monkeypatch.setattr(nc, "store_facts", lambda *_a, **_k: {"held": held, "users": [ACTIVE_ADMIN],
                                                              "admin_level": ADMIN_LEVEL, "data_key_ids": DATA_KEY_IDS})
    return nc.node_standing(tmp_path, key="k", now=NOW)


@pytest.mark.real_key_gate
def test_the_other_services_certificate_opens_nothing_here(two, monkeypatch, tmp_path):
    own, other = two
    assert _standing(monkeypatch, tmp_path, _held(own)).state == "active"

    standing = _standing(monkeypatch, tmp_path, _held(own, certificate=other.certificate()))
    assert standing.state == "invalid" and "not signed by dbabrain.dev" in standing.reason


@pytest.mark.real_key_gate
def test_the_other_services_word_on_the_certificate_counts_for_nothing(two, monkeypatch, tmp_path):
    own, other = two
    assert _standing(monkeypatch, tmp_path, _held(own, status=other.status())).state != "active"


@pytest.mark.real_key_gate
def test_a_certificate_beside_no_server_record_is_nobodys(two, monkeypatch, tmp_path):
    own, _other = two
    standing = _standing(monkeypatch, tmp_path, _held(own, server_record=""))
    assert standing.state == "invalid" and "--relink" in standing.reason


def test_a_status_signed_by_the_other_service_is_not_kept(two, monkeypatch):
    own, other = two
    written = []
    signed = other.status(checked=NOW)

    with pytest.raises(nc.RegistrationNotKept, match="carries no status this node can keep"):
        nc.keep_status(lambda: _held(own), lambda **changes: written.append(changes), record_build=lambda *_a, **_k: None,
                       get=lambda _url, _headers: (200, {"signed": signed}))
    assert written == []


def test_a_renewal_never_moves_the_node_to_the_other_key(two):
    """`dbabrain mcp register` renews; only `connect --relink` moves."""
    own, _other = two
    assert nc.bound_keys(_held(own)) == own.keys
    with pytest.raises(nr.RegistrationInvalid, match="not signed by dbabrain.dev"):
        nr.verify_server_record(two[1].record(server=OWN), node_token=TOKEN, server=OWN, public_keys=nc.bound_keys(_held(own)))


def test_a_node_bound_to_nothing_knows_no_key_at_all(two):
    with pytest.raises(nr.RegistrationInvalid, match="holds no server record"):
        nc.bound_keys(_held(two[0], server_record=""))


# --------------------------------------------------------------------------- #
# the link
# --------------------------------------------------------------------------- #
def test_a_link_answered_by_the_other_service_is_refused_and_nothing_is_kept(two, monkeypatch, tmp_path):
    own, other = two
    mine = dbabrain_key.DbabrainKey(kid="k", email=ADMIN, plan="free", features=(), issued_at=NOW,
                                    expires_at=NOW + timedelta(days=9), node="", skid=own.skid, server=OWN)
    monkeypatch.setattr(dbabrain_key, "parse_key", lambda *_a, **_k: mine)
    node = type("N", (), {"secrets": lambda self: {dbabrain_key.KEY_REF: "dbbk1.a.b"}, "data_dir": _stating(tmp_path, None)})()

    def answered(record):
        return lambda _url, _body, _headers=None: (200, {"node_token": TOKEN, "email": ADMIN, "server_record": record})

    assert relay.link_by_key(node, post=answered(own.record(server=OWN)), name="n")["server"] == OWN
    with pytest.raises(relay.RelayError, match="not signed by dbabrain.dev.*nothing was stored"):
        relay.link_by_key(node, post=answered(other.record(server=OWN)), name="n")


# --------------------------------------------------------------------------- #
# the service the node belongs to, stated in its configuration (2.7.0.67, the review's P-03)
# --------------------------------------------------------------------------- #
def _stating(folder: Path, skid, name: str = "mcp_tools.json") -> Path:
    document = json.loads((REPO / "dbabrain" / "mcp" / "catalogue" / "mcp_tools.json").read_text(encoding="utf-8"))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(json.dumps({**document, "service_skid": skid}), encoding="utf-8")
    return folder


def _node_stating(folder: Path, held: nc.Held, skid):
    return type("N", (), {"registration": lambda self: held, "data_dir": _stating(folder, skid)})()


def test_a_store_from_before_the_move_does_not_take_the_node_back(two, tmp_path):
    """The link is a row of the store: restored from before the move it names the other service, signed by that one's
    key - and every check that reads the store agreed with it."""
    own, other = two
    restored = _held(other, server=OTHER)

    assert nc.bound_keys(restored) == other.keys, "the store alone would have it so"
    said = relay.service_why(_node_stating(tmp_path / "a", restored, own.skid))
    assert own.skid in said and other.skid in said and "service_skid" in said
    assert relay.service_why(_node_stating(tmp_path / "b", _held(own), own.skid)) == ""
    assert relay.service_why(_node_stating(tmp_path / "c", restored, None)) == "", "a node that states none is bound by its link, as shipped"


def test_no_relay_starts_and_nothing_registers_for_another_service(two, tmp_path):
    own, other = two
    node = _node_stating(tmp_path, _held(other, server=OTHER), own.skid)
    node_type = type(node)
    node_type.secrets = lambda self: {}
    with pytest.raises(relay.RelayError, match="belongs to the service"):
        relay.connect_node(node, accounts_of=list, accounts_answered=lambda _x: None, ready=lambda: "",
                           run=lambda _token: pytest.fail("the relay started"))
    with pytest.raises(relay.RelayError, match="belongs to the service.*Nothing was sent"):
        relay.register_node(node, ADMIN, post=lambda *_a, **_k: pytest.fail("it was sent"))


def test_a_key_of_another_service_links_nothing(two, monkeypatch, tmp_path):
    own, other = two
    theirs = dbabrain_key.DbabrainKey(kid="k", email=ADMIN, plan="free", features=(), issued_at=NOW,
                                      expires_at=NOW + timedelta(days=9), node="", skid=other.skid, server=OTHER)
    monkeypatch.setattr(dbabrain_key, "parse_key", lambda *_a, **_k: theirs)
    node = type("N", (), {"secrets": lambda self: {dbabrain_key.KEY_REF: "dbbk1.a.b"}, "data_dir": _stating(tmp_path, own.skid)})()
    with pytest.raises(relay.RelayError, match="belongs to the service.*Nothing was sent"):
        relay.link_by_key(node, post=lambda *_a, **_k: pytest.fail("it was sent"), name="n")


@pytest.mark.parametrize("wrong", ["", "787D82AFAA9608F3", "787d82afaa9608f", "https://own.example", 5])
def test_a_service_that_cannot_be_read_is_not_any_service(two, tmp_path, wrong):
    node = _node_stating(tmp_path, _held(two[0]), wrong)
    assert "cannot be read" in relay.service_why(node)


class _Socket:
    """One service's end of a connection: what it hands the node, and what came back."""

    def __init__(self, frames, *, quiet: float = 5.0):
        self.frames, self.sent, self.quiet, self.closed = list(frames), [], quiet, asyncio.Event()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.frames and not self.closed.is_set():
            return self.frames.pop(0)
        try:
            await asyncio.wait_for(self.closed.wait(), self.quiet)
        except TimeoutError:
            pass
        raise StopAsyncIteration

    async def send(self, text):
        self.sent.append(json.loads(text))

    async def close(self):
        self.closed.set()


@pytest.mark.parametrize("frames, why", [(1, "a request of the service it left"), (0, "with nobody asking anything")])
def test_a_running_relay_ends_with_the_link_it_runs_on(two, monkeypatch, tmp_path, frames, why):
    """Moved to the other service, the node still had a process connected to the first, whose token that service still
    takes: it answered there by the old key and the old address until somebody restarted it (2026-12-22, found while
    the worker's move was being written)."""
    own, other = two
    ran = []

    class _Local:
        def __init__(self, _node):
            pass

        def running(self):
            from contextlib import asynccontextmanager

            @asynccontextmanager
            async def nothing():
                yield
            return nothing()

        async def answer(self, frame):
            ran.append(frame["id"])
            return {"id": frame["id"], "status": 200, "headers": {}, "body": "{}"}

    monkeypatch.setattr(relay, "LocalMcp", _Local)
    monkeypatch.setattr(relay, "node_id_of", lambda _node: NODE_ID)
    monkeypatch.setattr(relay, "registration_why", lambda _node, **_k: "")
    monkeypatch.setattr(relay, "accepts", lambda _node, _account: True)
    holds = {"now": _held(own)}
    node = type("N", (), {"data_dir": tmp_path, "registration": lambda self: holds["now"]})()
    socket = _Socket([json.dumps(_pass(own)) for _ in range(frames)])

    def connect(*_a, **_k):
        # The link the process started on - and, once it is connected, `connect --relink` run by hand beside it.
        holds["now"] = _held(other, server=OTHER, node_token="the token of the new link")
        return socket

    with pytest.raises(relay.TokenRefused, match="linked again"):
        asyncio.run(relay.serve(node, server=OWN, token=TOKEN, connect=connect, once=True, accounts_of=list,
                                accounts_answered=lambda _t: None, clock_slack_seconds=0, clock=NOW.timestamp,
                                state_every=0.05))

    assert ran == [] and not [sent for sent in socket.sent if sent.get("id")], why


def test_a_store_that_cannot_be_read_is_not_a_new_link(two):
    node = type("N", (), {"registration": lambda self: (_ for _ in ()).throw(OSError("the store went away"))})()
    assert relay.linked_again(node, TOKEN) is False


# --------------------------------------------------------------------------- #
# the node's own list of accounts
# --------------------------------------------------------------------------- #
def _settings(tmp_path, accepted) -> object:
    document = json.loads((REPO / "dbabrain" / "mcp" / "catalogue" / "mcp_tools.json").read_text(encoding="utf-8"))
    (tmp_path / "mcp_tools.json").write_text(json.dumps({**document, "accepted_accounts": accepted}), encoding="utf-8")
    return type("N", (), {"data_dir": tmp_path})()


def test_an_account_outside_the_list_is_refused_whatever_it_is_here(tmp_path):
    """The operator: *refuse everybody else, even a user or an admin*. The list is asked before who they are."""
    node = _settings(tmp_path, ["one@example.com", " Two@Example.com "])

    assert relay.accepts(node, "one@example.com") and relay.accepts(node, "TWO@example.com")
    assert not relay.accepts(node, ADMIN) and not relay.accepts(node, "")


def test_a_name_taken_off_the_list_is_refused_at_its_next_request(tmp_path):
    assert relay.accepts(_settings(tmp_path, ["one@example.com"]), "one@example.com")
    assert not relay.accepts(_settings(tmp_path, ["two@example.com"]), "one@example.com")


def test_no_list_is_not_an_empty_list(tmp_path):
    assert relay.accepts(_settings(tmp_path, None), "anybody@example.com"), "as shipped: whoever is tied to a user here"
    assert not relay.accepts(_settings(tmp_path, []), "anybody@example.com"), "a list of nobody"


def test_a_list_that_cannot_be_read_accepts_nobody(tmp_path):
    node = _settings(tmp_path, ["one@example.com"])
    (tmp_path / "mcp_tools.json").write_text("{", encoding="utf-8")

    assert not relay.accepts(node, "one@example.com")


@pytest.mark.parametrize("wrong", ["*", "@example.com", "example.com", ""])
def test_the_list_names_people_never_everybody(tmp_path, wrong):
    node = _settings(tmp_path, ["one@example.com", wrong])

    with pytest.raises(mcp_users.McpUsersError, match="accepted_accounts names"):
        mcp_users.load_relay_settings(data_dir=node.data_dir)
    assert not relay.accepts(node, "one@example.com"), "a list that is wrong is no list to go by"


def test_an_account_outside_the_list_is_neither_stated_nor_invited(tmp_path):
    """No way to this node is opened for it at dbabrain.dev, and the admin is told at once - not the person who
    opens the link."""
    from dbabrain.mcp import users, users_cli

    node = _settings(tmp_path, ["one@example.com"])
    known = users.NodeUsers(node)
    known.current = lambda: type("S", (), {"routed_accounts": lambda self: [  # type: ignore[method-assign]
        {"account": "one@example.com"}, {"account": "two@example.com"}]})()
    assert [entry["account"] for entry in known.accounts_of()] == ["one@example.com"]

    known.levels = lambda: type("L", (), {"admin_level": 100})()  # type: ignore[method-assign]
    admin = {"user_id": "boss", "account": "one@example.com"}
    document = {"users": [{"user_id": "ana", "level": 50, "account": None}]}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(users_cli, "_after", lambda _users: document)
        for email in ("two@example.com", None):
            with pytest.raises(users_cli.Refused, match="is not on this node's accepted_accounts"):
                users_cli.invite(known, admin, "ana", server=OWN, email=email)


def test_the_shipped_settings_state_no_list(monkeypatch):
    """A public install answers whoever its admin invited; the list is for a node that is one organisation's own."""
    for name in ("dbabrain/mcp/catalogue/mcp_tools.json", "data/mcp_tools.example.json"):
        assert json.loads((REPO / name).read_text(encoding="utf-8"))["accepted_accounts"] is None


def test_a_registered_node_of_the_tests_is_bound_as_a_real_one_is(monkeypatch, tmp_path):
    signer = registered_node(tmp_path, monkeypatch, passphrase="p")
    assert nc.bound_keys(nc.Held(node_id=NODE_ID, **signer.held)) == signer.keys
