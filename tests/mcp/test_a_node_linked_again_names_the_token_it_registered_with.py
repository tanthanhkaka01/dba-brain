"""A node linked again names the token it registered with - that is what keeps its node_id its own.

The review of 2026-12-25: a node is linked with its account's dbabrain key, so whoever holds that key - or gets one
approval of a code - links another machine. dbabrain.dev then gave that machine the node's id for the asking, and with
the id every call of the node's accounts: a user who is not in the node, running on it. Now dbabrain.dev moves a node_id
to a new token only for a registration that names the token it knows the node by (``connector/worker/src/registry.ts``,
``nodeRegistered``). This is the node's half:

- happens: a relink keeps the token from before, sealed, in the same write as the new one; the next registration names
  it; the registration stored, it is held no longer;
- must not happen: the token under any name dbabrain.dev's request log writes as it comes, in an address or a message; a
  refusal taken for anything but what it is; a page for the admin's yes at an address that is not dbabrain.dev's;
- fails: a machine that cannot name it is refused, and the node whose place was taken is told on its own chat.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from dbabrain.db import node_certificate
from dbabrain.mcp import relay, told
from tests.mcp.test_a_node_registers_before_anyone_is_added import (  # noqa: F401 - node and signer are its fixtures
    NODE_ID, OWNER, SERVER, TOKEN, _keep, _register, _worker, node, signer)

#: The token the node held when it last registered, and the one a relink gave it.
BEFORE = "node-token-0"
NEW = "node-token-2"
APPROVED = int(datetime(2026, 12, 25, 8, tzinfo=timezone.utc).timestamp())
HELD_WORDS = ("this node_id is held by another node token, and this request does not prove it comes from that node - "
              "run `dbabrain mcp register` with \"replaces_node\": true in its request")


@pytest.fixture
def said(monkeypatch) -> list[str]:
    """What the node's chat was told."""
    heard: list[str] = []
    monkeypatch.setattr(told, "_queued", lambda _node, text, kind: heard.append(f"{kind}: {text}") or "")
    return heard


class _Reads:
    """A node's row of the store as a sequence of reads; the last one stays."""

    def __init__(self, reads: list[dict]) -> None:
        self.reads = list(reads)

    def registration(self):
        read = self.reads.pop(0) if len(self.reads) > 1 else self.reads[0]
        return node_certificate.Held(node_id=NODE_ID, **read)


# --------------------------------------------------------------------------- #
# the relink keeps it
# --------------------------------------------------------------------------- #
def test_a_node_linked_again_keeps_the_token_it_held_before_in_the_same_write(node, signer):  # noqa: F811
    """Two writes would leave a moment - and a crash - in which the node holds the new token and nothing dbabrain.dev
    knows it by: its own registration refused, and only its admin's yes to bring it back."""
    writes: list[dict] = []
    real = node.hold
    node.hold = lambda **changes: writes.append(changes) or real(**changes)
    record = signer.server_record(token=NEW)

    relay.store_token(node, NEW, OWNER, record)

    assert writes == [{"node_token": NEW, "account": OWNER, "server_record": record, "previous_node_token": TOKEN}]
    assert node.registration().previous_node_token == TOKEN and node.registration().node_token == NEW


def test_a_first_link_keeps_no_token_from_before(node, signer):  # noqa: F811
    node.held = {}
    record = signer.server_record()

    relay.store_token(node, TOKEN, OWNER, record)

    assert node.held == {"node_token": TOKEN, "account": OWNER, "server_record": record}


def test_linked_twice_before_it_registers_the_node_keeps_the_token_dbabrain_dev_knows_it_by(node, signer):  # noqa: F811
    """A registration that failed, a link made again to be sure: the token in between registered nothing, so naming it
    would prove nothing - and the node would have locked itself out by an ordinary second try."""
    relay.store_token(node, NEW, OWNER, signer.server_record(token=NEW))
    relay.store_token(node, "node-token-3", OWNER, signer.server_record(token="node-token-3"))

    assert node.registration().previous_node_token == TOKEN and node.registration().node_token == "node-token-3"


# --------------------------------------------------------------------------- #
# the registration names it
# --------------------------------------------------------------------------- #
def test_the_registration_after_a_relink_names_that_token_once_and_under_the_name_the_request_log_hashes(node, signer):  # noqa: F811
    """dbabrain.dev's request log keeps a field named ``node_token`` as its SHA-256, at any depth, and has since before
    this field: under another name a relay not yet upgraded would have written the token down as it came."""
    node.held["previous_node_token"] = BEFORE
    asked: list = []

    _register(node, signer, _worker(signer, asked))

    url, body, headers = asked[0]
    assert body["previous"] == {"node_token": BEFORE}
    assert json.dumps([url, body, headers]).count(BEFORE) == 1, "in the body once - never the address or a header"
    assert headers == {"authorization": f"Bearer {TOKEN}"}
    assert node.held["previous_node_token"] == BEFORE, "register_node writes nothing: a try that failed can be made again"


@pytest.mark.parametrize("kept", [{}, {"previous_node_token": ""}, {"previous_node_token": TOKEN}],
                         ids=["never linked again", "none held", "the token it holds now"])
def test_a_node_that_was_not_linked_again_names_no_token(node, signer, kept):  # noqa: F811
    node.held.update(kept)
    asked: list = []

    _register(node, signer, _worker(signer, asked))

    assert "previous" not in asked[0][1]


def test_a_stored_registration_ends_the_token_from_before(node, signer):  # noqa: F811
    """dbabrain.dev knows the node by its present token from then on. Kept longer, the old one would be sent again with
    every renewal - a secret that proves nothing, on the wire every fortnight."""
    node.held["previous_node_token"] = BEFORE
    _keep(node, _register(node, signer))

    assert node.registration().previous_node_token == "" and node.registration().certificate
    asked: list = []
    _register(node, signer, _worker(signer, asked))
    assert "previous" not in asked[0][1]


def test_a_refusal_for_want_of_that_token_is_known_as_that_and_takes_nothing_from_the_node(node, signer):  # noqa: F811
    """The admin's command asks for the admin's yes only on this refusal - any other 409 read as it would send a person
    to a page that changes which machine is the node."""
    node.held["previous_node_token"] = BEFORE

    with pytest.raises(relay.NodeIdHeld, match="replaces_node.*Nothing was stored"):
        _register(node, signer, lambda _url, _body, _headers=None: (409, {"error": HELD_WORDS, "state": "held"}))
    with pytest.raises(relay.RelayError, match="registered to another node") as other:
        _register(node, signer, _worker(signer, [], status=409))

    assert not isinstance(other.value, relay.NodeIdHeld)
    assert "certificate" not in node.held and node.held["previous_node_token"] == BEFORE


# --------------------------------------------------------------------------- #
# a machine that cannot name it asks for its admin's yes
# --------------------------------------------------------------------------- #
def _page(code: str = "ABCD-EFGH", server: str = SERVER) -> tuple[int, dict]:
    return 200, {"user_code": code, "verification_uri": f"{server}/link/replace?code={code}", "expires_in": 600}


def test_a_machine_asks_for_its_admins_page_with_its_own_token_and_nothing_is_changed(node, signer):  # noqa: F811
    asked: list = []
    before = dict(node.held)

    def post(url, body, headers=None):
        asked.append((url, body, headers))
        return _page()

    answer = relay.ask_replacement(node, post=post, public_keys=signer.keys, name="restored-pc")

    assert asked == [(f"{SERVER}/node/replace", {"node_id": NODE_ID, "node": "restored-pc"},
                      {"authorization": f"Bearer {TOKEN}"})]
    assert answer == {"user_code": "ABCD-EFGH", "verification_uri": f"{SERVER}/link/replace?code=ABCD-EFGH",
                      "expires_in": 600}
    assert node.held == before


@pytest.mark.parametrize("answer, why", [
    (_page(server="https://elsewhere.example"), "names no page of its own"),
    ((200, {"verification_uri": f"{SERVER}/link/replace?code=", "expires_in": 600}), "names no page of its own"),
    ((200, {"user_code": "ABCD-EFGH", "verification_uri": f"{SERVER}/link?code=ABCD-EFGH"}), "names no page of its own"),
    ((409, {"error": "this node token is registered for this node_id already - there is nothing to replace"}),
     "nothing to replace"),
    ((404, {}), "has no /node/replace"),
], ids=["another address", "no code", "the page of a key's approval", "refused by dbabrain.dev", "a relay without it"])
def test_an_answer_that_is_not_dbabrain_devs_own_replacement_page_is_refused(node, signer, answer, why):  # noqa: F811
    """The admin signs in on that page and says which machine is their node: sent to another address, or to the page
    where a key is approved, they would say yes to something else."""
    with pytest.raises(relay.RelayError, match=why):
        relay.ask_replacement(node, post=lambda _url, _body, _headers=None: answer, public_keys=signer.keys)


def test_a_node_that_is_not_linked_asks_nobody(node, signer):  # noqa: F811
    node.held.pop("node_token")

    with pytest.raises(relay.RelayError, match="is not linked"):
        relay.ask_replacement(node, post=lambda *_a, **_k: pytest.fail("it was sent"), public_keys=signer.keys)


# --------------------------------------------------------------------------- #
# the node whose place was taken is told
# --------------------------------------------------------------------------- #
def _replaced() -> tuple[int, dict]:
    return 401, {"state": "replaced", "node_id": NODE_ID, "approved_at": APPROVED, "replaced_at": APPROVED + 300,
                 "error": f"this node's id {NODE_ID} went to another machine"}


def test_a_node_whose_place_was_taken_says_so_on_its_chat_when_dbabrain_dev_answers_it(node, signer, said):  # noqa: F811
    """A yes the admin did not mean is all a stolen key and a stolen sign-in are for. The machine that was the node is
    the one place whoever did it does not write."""
    asked: list = []

    def get(url, headers):
        asked.append((url, headers))
        return _replaced()

    assert relay.replaced_told(node, node.registration(), get=get, public_keys=signer.keys) is True

    assert asked == [(f"{SERVER}/node/status", {"authorization": f"Bearer {TOKEN}"})]
    (text,) = said
    assert text.startswith("failed: ERROR|") and NODE_ID in text
    assert "2026-12-25T08:00:00Z" in text and "2026-12-25T08:05:00Z" in text
    assert "key-request" in text and "--relink" in text and "replaces_node" in text
    assert TOKEN not in text, "names and moments only"


@pytest.mark.parametrize("answer", [
    (401, {"error": "unknown node token", "state": "invalid"}), (401, {}), (200, {"state": "replaced"}), (503, {}),
], ids=["a token that merely ended", "no state", "not a refusal", "dbabrain.dev cannot answer"])
def test_an_answer_that_is_not_that_one_says_nothing_on_the_chat(node, signer, said, answer):  # noqa: F811
    """An ended token is said already, when it ends (``told.link_ended``); 'replaced' said of anything else would send the
    admin after a theft that did not happen."""
    assert relay.replaced_told(node, node.registration(), get=lambda _url, _headers: answer,
                               public_keys=signer.keys) is False
    assert said == []


def test_dbabrain_dev_out_of_reach_is_said_in_the_nodes_log_and_never_stops_the_wait(node, signer, said, capsys):  # noqa: F811
    def get(_url, _headers):
        raise OSError("no route to host")

    assert relay.replaced_told(node, node.registration(), get=get, public_keys=signer.keys) is False

    assert said == [] and "was not asked" in capsys.readouterr().err


def test_a_token_whose_server_record_does_not_hold_is_sent_nowhere(node, signer, said, capsys):  # noqa: F811
    """The ask carries the node token: it goes to the address dbabrain.dev signed for that token, or it does not go."""
    record = node_certificate.Held(node_id=NODE_ID, node_token=TOKEN, server_record=signer.server_record(token=NEW))

    assert relay.replaced_told(node, record, get=lambda *_a: pytest.fail("it was sent"), public_keys=signer.keys) is False
    assert said == [] and "was not asked" in capsys.readouterr().err


def test_while_it_waits_on_a_refused_token_the_node_asks_at_once_and_then_once_an_hour():
    """Each ask is a request on dbabrain.dev, and a node may wait for weeks: the store is read every turn, dbabrain.dev
    once in :data:`relay.REPLACED_ASK_SECONDS`."""
    node = _Reads([{"node_token": TOKEN}] * 4 + [{"node_token": NEW}])
    slept: list[int] = []
    asked_after: list[int] = []

    token = relay.wait_for_token(node, refused=TOKEN, sleep=slept.append, wait=relay.REPLACED_ASK_SECONDS // 2,
                                 replaced=lambda: asked_after.append(sum(slept)) or False)

    assert token == NEW and asked_after == [0, relay.REPLACED_ASK_SECONDS]


def test_once_it_is_said_the_node_asks_no_more():
    node = _Reads([{"node_token": TOKEN}] * 4 + [{"node_token": NEW}])
    asks: list[int] = []

    relay.wait_for_token(node, refused=TOKEN, sleep=lambda _s: None, wait=relay.REPLACED_ASK_SECONDS // 2,
                         replaced=lambda: asks.append(1) or True)

    assert asks == [1]


def test_the_service_asks_with_the_token_it_was_refused_and_goes_on_with_the_link_made_after(signer, said, monkeypatch):  # noqa: F811
    """As the daemon runs it: refused, it says the token ended; it asks dbabrain.dev whether it was replaced, says that
    too, and connects again once a relink by hand has put another token in the store."""
    monkeypatch.setattr(relay, "server_why", lambda _node, **_k: "")
    monkeypatch.setattr(relay, "service_why", lambda _node, **_k: "")
    old = {"node_token": TOKEN, "server_record": signer.server_record()}
    node = _Reads([old] * 4 + [{"node_token": NEW, "server_record": signer.server_record(token=NEW)}])
    asked: list = []
    tried: list[str] = []

    def get(url, headers):
        asked.append((url, headers))
        return _replaced()

    def run(token: str) -> None:
        tried.append(token)
        if token == TOKEN:
            raise relay.TokenRefused("dbabrain.dev refused this node's token (401)")

    relay.connect_node(node, accounts_of=list, accounts_answered=lambda _terms: None, ready=lambda: "",
                       wait_for_link=True, sleep=lambda _s: None, run=run, get=get, public_keys=signer.keys)

    assert tried == [TOKEN, NEW]
    assert asked == [(f"{SERVER}/node/status", {"authorization": f"Bearer {TOKEN}"})]
    assert len(said) == 2 and "no longer takes this node's token" in said[0]
    assert "another machine is this node now" in said[1]
