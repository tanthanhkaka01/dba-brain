"""A machine dbabrain.dev does not know as the node takes its place only by the admin's yes - asked for, never assumed.

The review of 2026-12-25: a machine linked with the account's dbabrain key registered under the node's id and read its
calls. dbabrain.dev refuses that now (a registration names the token the node registered with, or it is not the node),
which leaves the node that truly lost it - a store restored from before its last registration, a relink by a dbabrain
that kept none - with no way back but a person's: ``dbabrain mcp register`` with ``"replaces_node": true`` asks
dbabrain.dev for a page, the node's admin says yes on it, and the command run again is registered.

What would go wrong without each rule here: a page asked for at every refusal teaches the admin to say yes to it; a
field that could be a word turns "no" into yes; a refusal that writes the admin leaves a node whose users belong to a
registration it does not hold. And the token from before, which is the node's proof, must be in the store only sealed,
and gone once it has proven what it was kept for.
"""

from __future__ import annotations

import json

import pytest

from dbabrain.db import mcp_requests as R
from dbabrain.db import node_certificate
from dbabrain.lib import secret_text
from dbabrain.mcp import relay as relay_module
from dbabrain.mcp import server as S
from dbabrain.mcp import users_cli as C
from tests.mcp.test_a_relayed_call_runs_as_its_user import OWNER
from tests.mcp.test_the_mcp_users_admin_commands import (  # noqa: F401 - node and relay are its fixtures
    ADMIN, NODE_ID, node, nothing_written, relay, run)

#: dbabrain.dev's refusal as the relay module raises it, and the page it answers an ask with.
HELD = ("dbabrain.dev did not register this node (409: this node_id is held by another node token, and this request does "
        "not prove it comes from that node - run `dbabrain mcp register` with \"replaces_node\": true in its request). "
        "Nothing was stored.")
PAGE = {"user_code": "ABCD-EFGH", "verification_uri": "https://connector.example/link/replace?code=ABCD-EFGH",
        "expires_in": 600}


@pytest.fixture
def held(monkeypatch, relay):  # noqa: F811 - the fixture imported above
    """dbabrain.dev knows the node_id by another token; the pages asked for are counted."""
    def refused(_node, _admin):
        raise relay_module.NodeIdHeld(HELD)

    pages: list[int] = []
    monkeypatch.setattr(C, "_register_node", refused)
    monkeypatch.setattr(C, "_ask_replacement", lambda _node: pages.append(1) or PAGE)
    return pages


@pytest.mark.parametrize("stated", [{}, {"replaces_node": False}], ids=["not stated", "stated false"])
def test_a_refused_machine_is_told_what_to_do_and_no_page_is_asked_for_unasked(node, relay, held, stated):  # noqa: F811
    """A page at every refusal would be one more thing to click through - and the yes on it changes which machine
    answers every account of the node."""
    code, answer = run(node, "register", json.dumps({**ADMIN, **stated}))

    assert (code, answer["refused"], answer["written"]) == (1, "registration_refused", False)
    assert "replaces_node" in answer["error"], "dbabrain.dev's own words, which name what to state"
    assert held == [] and relay.certificates == []
    nothing_written(node, 0)


def test_stated_the_answer_names_the_page_and_the_code_and_nothing_is_written(node, relay, held):  # noqa: F811
    code, answer = run(node, "register", json.dumps({**ADMIN, "replaces_node": True}))

    assert (code, answer["refused"], answer["written"]) == (1, "replacement_asked", False)
    assert PAGE["verification_uri"] in answer["error"] and "ABCD-EFGH" in answer["error"]
    assert "600 s" in answer["error"] and "run this command again" in answer["error"]
    assert held == [1] and relay.certificates == []
    nothing_written(node, 0)


def test_after_the_yes_the_same_command_registers_the_machine_and_asks_for_no_page(node, relay, held, monkeypatch):  # noqa: F811
    """The field only lets the command ask. What lets the registration through is the yes dbabrain.dev recorded - so the
    command the admin runs again is the very one they ran, and it must not ask a second time."""
    assert run(node, "register", json.dumps({**ADMIN, "replaces_node": True}))[1]["refused"] == "replacement_asked"
    monkeypatch.setattr(C, "_register_node", relay.register_node)

    code, answer = run(node, "register", json.dumps({**ADMIN, "replaces_node": True}))

    assert code == 0 and answer["node_id"] == NODE_ID, answer
    assert held == [1] and len(relay.certificates) == 1
    assert [user["user_id"] for user in R.users_and_roles(node.store)["users"]] == ["boss"]


@pytest.mark.parametrize("word", ["yes", "true", 1, None], ids=["a word", "true as text", "a number", "null"])
def test_replaces_node_is_true_or_false_and_nothing_else(node, relay, held, word):  # noqa: F811
    code, answer = run(node, "register", json.dumps({**ADMIN, "replaces_node": word}))

    assert (code, answer["refused"], answer["written"]) == (1, "invalid", False)
    assert held == [] and relay.registered == [], "dbabrain.dev was not asked"
    nothing_written(node, 0)


def test_any_other_refusal_asks_for_no_page(node, relay, monkeypatch):  # noqa: F811
    relay.refuse = "dbabrain.dev is down"
    monkeypatch.setattr(C, "_ask_replacement", lambda _node: pytest.fail("a page was asked for"))

    code, answer = run(node, "register", json.dumps({**ADMIN, "replaces_node": True}))

    assert (code, answer["refused"]) == (1, "registration_refused") and "is down" in answer["error"]
    nothing_written(node, 0)


def test_a_page_that_cannot_be_asked_for_is_said_as_that(node, relay, held, monkeypatch):  # noqa: F811
    def no_page(_node):
        raise relay_module.RelayError("https://connector.example has no /node/replace (404)")

    monkeypatch.setattr(C, "_ask_replacement", no_page)

    code, answer = run(node, "register", json.dumps({**ADMIN, "replaces_node": True}))

    assert (code, answer["refused"], answer["written"]) == (1, "registration_refused", False)
    assert "could not be asked for" in answer["error"] and "has no /node/replace" in answer["error"]
    nothing_written(node, 0)


def _envelope(node) -> str:  # noqa: F811
    with node.store.connect() as conn:
        row = conn.execute(f"SELECT {node_certificate.ENVELOPE_COLUMN} FROM {node_certificate.TABLE} "
                           "WHERE retired_at IS NULL").fetchone()
    return row[node_certificate.ENVELOPE_COLUMN]


def test_the_token_from_before_is_in_the_store_only_sealed_and_gone_once_a_registration_is_stored(node, monkeypatch):  # noqa: F811
    """Against the real row: the token before a relink is a secret like the one after it - whoever reads it, with the
    account's key, is the node to dbabrain.dev - so it lives in the one sealed envelope and nowhere beside it."""
    first, second = "the-first-token-of-this-node", "the-second-token-of-this-node"
    relay_module.store_token(node.node, first, OWNER, "dbbu1.first.sig")
    assert node.node.registration().previous_node_token == "", "a first link has nothing from before"

    relay_module.store_token(node.node, second, OWNER, "dbbu1.second.sig")

    kept = node.node.registration()
    assert (kept.node_token, kept.previous_node_token) == (second, first)
    sealed = _envelope(node)
    assert first not in sealed and second not in sealed
    passphrase = "the test store's passphrase"
    assert secret_text.decrypt_secret_text(json.loads(sealed), passphrase)["previous_node_token"] == first

    monkeypatch.setattr(S.Node, "keep_data_key", lambda self, certificate: "dkid")
    relay_module.store_registration(node.node, "dbbr1.cert.sig", "dbbu1.second.sig")

    after = node.node.registration()
    assert (after.node_token, after.certificate, after.previous_node_token) == (second, "dbbr1.cert.sig", "")
    assert "previous_node_token" not in secret_text.decrypt_secret_text(json.loads(_envelope(node)), passphrase)
