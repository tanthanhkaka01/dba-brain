"""Every server a request reaches is read from the request, by the reference's own marks - never only its server_id.

2.3 (item 2.3.0.1, step A4; threat T03 of ``audits/20261217_plan_mcp_users_levels_grants.md``): a user granted a tool on
X must not reach Y by writing Y somewhere other than ``server_id`` - in ``target``, in one side of a copy or a
comparison, in an item of a list - nor reach a machine with no record at all by stating its address or login. Which
fields do that is the reference's word (``names_server`` on each field of an input object), so a request field added
tomorrow is marked where it is declared, and a field nobody marked is named by the guard below rather than read past.
A request that names no server for a tool that runs on one says so; a tool that reaches no server is checked on the
node's own record.
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

from dbabrain.lib import mcp_access as A
from dbabrain.lib import mcp_tools as M
from dbabrain.lib import shared_objects

PACKAGE = Path(A.__file__).resolve().parents[1]
REFERENCE = shared_objects.load(PACKAGE / "common" / "catalogue")
NODE = "0"


def names(command: str, request: dict) -> list[str]:
    return A.servers_named(command, request, reference=REFERENCE, node_server_id=NODE)


def machines(command: str, request: dict) -> list[str]:
    return A.machines_stated(command, request, reference=REFERENCE)


def test_a_server_named_by_server_id_or_by_target_is_named_once():
    assert names("run-cmd", {"server_id": "SQL-A", "command": "hostname"}) == ["SQL-A"]
    assert names("run-cmd", {"target": "SQL-A"}) == ["SQL-A"]
    assert names("run-cmd", {"server_id": "SQL-A", "target": " SQL-A "}) == ["SQL-A"]
    assert names("run-sql-write", {"server_id": "SQL-A", "target": "SQL-B"}) == ["SQL-A", "SQL-B"]


@pytest.mark.parametrize("command, request_", [
    ("relay-file", {"source": {"target": "SQL-A", "path": "/a"}, "destination": {"target": "SQL-B", "path": "/b"}}),
    ("copy-schema", {"source": {"target": "SQL-A"}, "destination": {"target": "SQL-B"}}),
    ("compare-databases", {"source": {"target": "SQL-A"}, "destination": {"server_id": "SQL-B"}}),
], ids=["relay-file", "copy-schema", "compare-databases"])
def test_both_sides_of_a_two_server_request_are_named(command, request_):
    assert names(command, request_) == ["SQL-A", "SQL-B"]


def test_a_side_that_states_its_own_login_states_a_machine():
    request = {"source": {"target": "SQL-A", "access": {"host": "10.0.0.9", "username": "x"}},
               "destination": {"target": "SQL-B"}}

    assert names("relay-file", request) == ["SQL-A", "SQL-B"]
    assert machines("relay-file", request) == ["source.access"]


def test_each_item_of_a_list_naming_servers_is_named():
    request = {"items": [{"server_id": "SQL-A", "metric_code": "X"}, {"server_id": "PG-A", "metric_code": "Y"}]}

    assert names("metric-severity", request) == ["SQL-A", "PG-A"]


def test_a_field_marked_server_id_names_each_item_of_a_list_it_holds():
    # No input takes a list of server_ids today; the rule is the mark's, so one marked tomorrow is read whole.
    reference = copy.deepcopy(REFERENCE)
    entry = next(item for item in reference if item.get("object") == "input_run_cmd")
    next(field for field in entry["fields"] if field["field"] == "target")[A.MARKER] = A.NAMES_BY_ID

    assert A.servers_named("run-cmd", {"target": ["SQL-A", "SQL-B", "SQL-A"]}, reference=reference,
                           node_server_id=NODE) == ["SQL-A", "SQL-B"]


def test_a_metric_batch_names_its_server_and_a_connection_stated_is_a_machine():
    assert names("metric-batch", {"server_id": "SQL-A", "items": []}) == ["SQL-A"]
    assert names("metric-batch", {"target": "SQL-A", "items": []}) == ["SQL-A"]
    assert machines("metric-batch", {"target": {"host": "10.0.0.9", "port": 1433}, "items": []}) == ["target"]


@pytest.mark.parametrize("command, request_, stated", [
    ("run-cmd", {"server_id": "SQL-A", "access": {"host": "10.0.0.9"}}, ["access"]),
    ("run-sql", {"server_id": "SQL-A", "connection": {"host": "10.0.0.9"}}, ["connection"]),
    ("read-file", {"host": {"host": "10.0.0.9"}, "path": "/etc/hosts"}, ["host"]),
    ("run-sqlcmd", {"instance": "10.0.0.9", "host": {"host": "10.0.0.9"}}, ["instance", "host"]),
    ("copy-files", {"source": {"host": "a"}, "target": {"host": "b"}}, ["source", "target"]),
], ids=["a host login", "a connection", "a file's host", "a script's instance", "a copy's two hosts"])
def test_a_request_that_states_the_machine_itself_says_where(command, request_, stated):
    assert machines(command, request_) == stated


def test_a_tool_that_runs_on_a_server_and_names_none_says_so():
    assert names("run-cmd", {"command": "hostname"}) == []
    assert A.runs_on_a_server("run-cmd", reference=REFERENCE)


@pytest.mark.parametrize("command, request_", [
    ("list-targets", {}), ("store-query", {"sql": "select 1"}), ("store-schema", {}), ("guide", {}),
    ("read-file", {"path": "runtime/output/x.txt"}), ("restore-entry-plan", {"restore_id": "R1"}),
], ids=["list-targets", "read-store query", "read-store schema", "read-guide", "a file of the node",
        "a restore's plan"])
def test_a_tool_naming_no_server_is_checked_on_the_nodes_own_record(command, request_):
    assert names(command, request_) == [NODE]
    assert A.servers_named(command, request_, reference=REFERENCE, node_server_id=None) == []


def test_every_mark_of_the_reference_is_one_this_build_reads():
    marks = {str(field[A.MARKER]) for item in REFERENCE for field in item.get("fields") or [] if A.MARKER in field}
    assert marks and marks <= set(A.MARKER_VALUES)


#: Input fields named like a server and not marked, each with why: what an MCP request never uses to reach a server.
NOT_A_SERVER = {
    ("input_instance_add", "server_id"): "the record being added - not yet in the inventory; the tool is admin's",
    ("input_showcase", "source"): "the pages a showcase is built from, a folder of the node",
    ("input_example_lift", "source"): "a file of the node",
    ("input_example_lift", "destination"): "a file of the node",
    ("input_encrypt_secret", "source"): "a file of the node",
    ("input_create_db_docker", "worker_host"): "the address recorded for a lab built on the node's own machine",
    ("input_check_secret", "server_ids"): "what the node narrows the check to; no MCP request takes it",
    ("input_credentials_check", "server_ids"): "what the node narrows the check to; no MCP request takes it",
}
SERVER_WORDS = ("server_id", "server_ids", "target", "host", "source", "destination", "access", "connection", "instance",
                "source_share", "host_overrides", "worker_host")


def test_every_field_of_an_mcp_request_named_like_a_server_is_marked_or_said_why_not():
    entries = M.command_entries(REFERENCE)
    reached = {operation.command for tool in M.TOOLS.values() for operation in tool.operations.values()}
    found = []
    for command in sorted(reached):
        entry = entries.get("run-sql" if command == M.SQL_WRITE_TOOL else command)
        for field in (entry or {}).get("fields") or []:
            key = (str(entry.get("object")), str(field["field"]))
            if field["field"] in SERVER_WORDS and A.MARKER not in field and key not in NOT_A_SERVER:
                found.append(key)
    assert found == [], f"mark these with {A.MARKER} in the reference (three copies), or say here why not: {found}"
