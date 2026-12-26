"""``request-key`` over MCP asks a linked node's own dbabrain.dev, and nobody else.

The command sends an HTTPS request to the address its caller states, with a name of the caller's in it: a way for a text to
leave the network that no other rule looks at (ORD 572, DBB-06). A node that is linked holds dbabrain.dev's address signed, so
over MCP that is the one it asks; moving a node elsewhere is done at its own shell.
"""

import mcp_tool_case as H
import pytest

from dbabrain.mcp import relay

HOME = "https://dbabrain.example"


@pytest.fixture
def node(tmp_path):
    return H.make_node(tmp_path / "data")


@pytest.fixture
def commands(monkeypatch):
    return H.record_commands(monkeypatch)


def _linked(monkeypatch, *, server=HOME, token="t"):
    monkeypatch.setattr(relay, "stored_token", lambda _node: token)

    def server_of(_node, **_k):
        if isinstance(server, Exception):
            raise server
        return server

    monkeypatch.setattr(relay, "server_of", server_of)


def _ask(node, address):
    return H.call(node, "request-key", {"server": address})


@pytest.mark.parametrize("stated", [HOME, HOME + "/", "https://DBABRAIN.example"])
def test_a_linked_node_asks_its_own_address(node, commands, monkeypatch, stated):
    _linked(monkeypatch)

    assert _ask(node, stated)["success"] is True
    assert [command for command, _request in commands] == ["key-request"]


def test_a_linked_node_asks_no_other_address_and_nothing_starts(node, commands, monkeypatch):
    _linked(monkeypatch)

    answer = _ask(node, "https://203.0.113.9")

    assert answer["success"] is False and commands == []
    assert HOME in answer["error"] and "https://203.0.113.9" in answer["error"] and "dbabrain key-request" in answer["error"]


def test_a_linked_node_whose_record_of_the_address_does_not_hold_asks_nobody(node, commands, monkeypatch):
    _linked(monkeypatch, server=relay.RelayError("the server record is not signed by dbabrain.dev"))

    answer = _ask(node, HOME)

    assert answer["success"] is False and commands == [] and "does not hold" in answer["error"]


def test_a_node_linked_to_nothing_asks_the_address_it_is_given(node, commands, monkeypatch):
    _linked(monkeypatch, token="")

    assert _ask(node, "https://another.example")["success"] is True
    assert len(commands) == 1
