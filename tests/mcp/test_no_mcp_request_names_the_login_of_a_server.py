"""Over MCP a server is reached by its own default login, and no caller names another (2.7.0.76, ORD 572, N-06).

A grant gives a person tools on servers. Until 2.7.0.76 the request could also name the login: any the node stores for that
server, so what a level-50 user really held was the strongest login there, not the one the operator meant for them. The
operator, 2026-12-23: *restrict this, use the default account*. Nobody is an exception, an admin neither - a second login
is used from the console or the command line.

- happens: a call with no login named runs with the server's ``default_credential_name``;
- must not happen: a request, at any depth, that takes a login's name - now, or in a tool added later;
- fails: one sent anyway is refused by name, before anything runs.
"""

from __future__ import annotations

import mcp_tool_case as H
import pytest

from dbabrain.lib import mcp_requests, model_rules, models
from dbabrain.lib.data_sources import request_fill

#: What registers a login, or says which one a record of the configuration uses: naming one is what they are for, and
#: only the admin level runs them.
REGISTERS = {"manage-credential add-host-login", "manage-credential remove", "manage-instance add",
             "manage-sql-task add-command", "manage-sql-task add-target"}
SAID = "credential_name"


def _names_a_login(object_name: str, path: str = "", above: tuple[str, ...] = ()) -> list[str]:
    """Where a request built of ``object_name`` takes a login's name, at every depth."""
    if object_name in above:
        return []
    found = [f"{path}{name}" for name in (field.alias or key for key, field in
                                          model_rules.model_of(object_name).model_fields.items()) if name == SAID]
    for child in models._FACTORIES[object_name][2]:
        found += _names_a_login(child, f"{path}{child}.", (*above, object_name))
    return found


def test_only_what_registers_a_login_takes_the_name_of_one():
    takes = {key for key, object_name in models.MCP_REQUESTS.items() if _names_a_login(object_name)}
    assert takes == REGISTERS


@pytest.mark.parametrize("key, request_", [
    ("run-select", {"server_id": "SRV", "sql_text": "SELECT 1", SAID: "the_strongest"}),
    ("read-instance waits", {"server_id": "SRV", SAID: "the_strongest"}),
    ("read-object table", {"server_id": "SRV", "object": "dbo.t", SAID: "the_strongest"}),
    ("list-objects databases", {"server_id": "SRV", SAID: "the_strongest"}),
    ("copy-schema", {"source": {"server_id": "SRV", SAID: "the_strongest"}, "destination": {"server_id": "SRV"}}),
    ("check-instance compare-databases", {"source": {"server_id": "SRV"}, "destination": {"server_id": "SRV", SAID: "x"}}),
])
def test_a_login_sent_anyway_is_refused_by_name(key, request_):
    findings = mcp_requests.findings_of(key, request_)
    assert [finding["field"].rpartition(".")[2] for finding in findings if SAID in finding["field"]] == [SAID]
    with pytest.raises(mcp_requests.McpRequestRefused, match=SAID) as refused:
        mcp_requests.checked(key, request_)
    assert "Nothing ran" in str(refused.value)


@pytest.fixture
def node(tmp_path):
    return H.make_node(H.write_estate(tmp_path / "data"))


def test_a_call_runs_with_the_servers_default_login(node, monkeypatch):
    asked = []
    connection = request_fill.sql_connection
    monkeypatch.setattr(request_fill, "sql_connection", lambda target, *, credential_name="", **k: (
        asked.append((target, credential_name)) or connection(target, credential_name=credential_name, **k)))
    ran = H.record_commands(monkeypatch)

    H.call(node, "run-select", {"server_id": H.SERVER, "sql_text": "SELECT 1 AS a"})

    assert asked and {name for _target, name in asked} == {""}, "the node chooses: the server's default_credential_name"
    assert ran[-1][1]["connection"]["username"] == "dba"


def test_a_call_that_names_one_never_reaches_the_server(node, monkeypatch):
    ran = H.record_commands(monkeypatch)
    answer = H.call(node, "run-select", {"server_id": H.SERVER, "sql_text": "SELECT 1 AS a", SAID: "lab_dba"})
    assert answer["success"] is False and SAID in str(answer)
    assert list(ran) == []
