"""On a node with no registration certificate, a tool marked destructive is refused for the certificate - before its
request is held to its operation's own model (2.7.0.27, ORD 566).

Every operation now holds its request to its own model (``lib.mcp_calls.hold``), and a request that breaks it is
refused naming the field. On a node that may not run the operation at all, that answer would send an agent to fix a
field and call again - only to be refused a second time for what it should have been told first: this node needs
``dbabrain mcp register``. So the node's own refusal comes first (``mcp.server._run``: the certificate's door, then
the model), and the request is not read past what choosing its operation needs. Nothing runs either way.
"""

from __future__ import annotations

import mcp_tool_case as H
import pytest

from dbabrain.lib import mcp_tools as M

#: Destructive operations, each with a request its own model does not hold: a field it does not declare, a value of
#: the wrong type, a field it requires left out (delete-files stray-file ``requires`` dry_run; the CLI has a default).
BROKEN = [
    ("run-sql-write", "", {"server_id": H.SERVER, "sql_text": "UPDATE dbo.t SET a = 1", "no_such_field": 1}),
    ("run-sql-write", "", {"server_id": H.SERVER, "sql_text": 7}),
    ("delete-files", "stray-file", {"must_be_under": "x", "dry_run": True, "timeout_seconds": 30, "no_such_field": 1}),
    ("delete-files", "stray-file", {"must_be_under": "x", "timeout_seconds": 30}),
]


def _with_its_operation(tool: str, value: str, request: dict) -> dict:
    field = M.TOOLS[tool].field
    return {field: value, **request} if field else dict(request)


@pytest.fixture
def node(tmp_path):
    return H.make_node(tmp_path / "data")


@pytest.fixture
def commands(monkeypatch):
    return H.record_commands(monkeypatch)


@pytest.mark.real_key_gate
@pytest.mark.parametrize("tool, value, request_", BROKEN)
def test_a_request_its_model_refuses_is_answered_with_the_certificate_first(node, commands, tool, value, request_):
    answer = H.call(node, tool, _with_its_operation(tool, value, request_))

    error = str(answer.get("error"))
    assert answer.get("success") is False, answer
    assert "registration certificate" in error and "dbabrain mcp register" in error, answer
    # The model's refusal is not what is said: the field it would name is not named.
    assert "no_such_field" not in error and "sql_text" not in error and "dry_run" not in error, answer
    assert commands == [] and commands.workflows == []


@pytest.mark.parametrize("tool, value, request_", BROKEN)
def test_the_same_request_on_a_registered_node_is_refused_by_its_model(node, commands, tool, value, request_):
    """The other half: with a certificate, the request is refused for what breaks its model - so it was that request
    the certificate's refusal was said in front of."""
    answer = H.call(node, tool, _with_its_operation(tool, value, request_))

    error = str(answer.get("error"))
    assert answer.get("success") is False and "registration certificate" not in error, answer
    named = "no_such_field" if "no_such_field" in request_ else "sql_text" if tool == "run-sql-write" else "dry_run"
    assert named in error, answer
    assert commands == [] and commands.workflows == []
