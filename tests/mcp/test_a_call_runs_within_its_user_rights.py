"""A relayed call runs only within its user's level and grants - and a refusal says no more than the call sent.

2.3 (item 2.3.0.1; plan ``audits/20261217_plan_mcp_users_levels_grants.md`` section 3, threats T03, T05, T07, T13, T22,
T29): the point of users is that **a user below admin does only what they are granted**. Every rule is "refused unless":
an active user, from an app they may use, whose level reaches the operation the call **runs** (not the name it was sent
under), granted that operation on **every** server the request names - read from the request by the reference's marks,
so one ungranted server refuses the whole call - and, on the node's own record, the host it runs on or its store, only
what reads. An admin runs everything ungranted. A refusal names the user, the tool, the server_ids sent and the rule,
never what else exists. This file holds the decision itself (``lib.mcp_access.decide``), on a small inventory; the
server that calls it is step A5's.
"""

from __future__ import annotations

import copy
import json
from dataclasses import replace
from pathlib import Path

import pytest

from dbabrain.lib import mcp_access as A
from dbabrain.lib import mcp_rights as R
from dbabrain.lib import mcp_tools as M
from dbabrain.lib import mcp_users as U
from dbabrain.lib import shared_objects
from dbabrain.lib.json_io import load_json_file

PACKAGE = Path(U.__file__).resolve().parents[1]
REFERENCE = shared_objects.load(PACKAGE / "common" / "catalogue")
LEVELS = R.parse_tool_levels(json.loads(R.shipped_path().read_text(encoding="utf-8")))
OPERATIONS = M.operation_commands(load_json_file(PACKAGE / "common" / "catalogue" / "emergency_operations.json"))
SETTINGS = U.RelaySettings(security_level="account", tunnel_key_seconds=1209600, invite_seconds=86400, certificate_warn_days=3, pass_clock_slack_seconds=300,
                           local_user_id=None, unsigned_tools=("run-select",), signed_call_seconds=120, notice_level="critical",
                           notice_tools=(), store_admin_only=True)
APP = "claude.ai"

INVENTORY = {
    "db_instances": [
        {"server_id": "SQL-A", "db_type": "sqlserver", "platform": "windows", "environment": "prod"},
        {"server_id": "SQL-B", "db_type": "sqlserver", "platform": "windows", "environment": "test"},
        {"server_id": "PG-A", "db_type": "postgresql", "platform": "linux", "environment": "prod"},
        {"server_id": "WIN-HOST", "db_type": "host", "platform": "windows", "environment": "prod"},
        {"server_id": "NODE-HOST", "db_type": "host", "platform": "linux", "environment": "prod"},
        {"server_id": "STORE", "db_type": "postgresql", "platform": "linux", "environment": "prod"},
    ],
    "dbabrain_node": {"server_id": "0", "store_server_id": "STORE", "host_server_id": "NODE-HOST",
                      "note": "the node of these tests"},
}


def user(user_id: str, level: int, *, roles=(), grants=(), active: bool = True, apps=(APP,)) -> dict:
    return {"user_id": user_id, "account": f"{user_id}@example.org", "active": active, "level": level,
            "roles": list(roles), "grants": list(grants), "allowed_apps": list(apps), "tunnel_key_seconds": None,
            "added_by": "boss", "note": f"{user_id} of the tests"}


def grant(tools, **servers) -> dict:
    return {"servers": servers, "tools": list(tools)}


SQL_ROLE = {"role_id": "sql_every_sqlserver", "note": "any SQL on every SQL Server; reads the store", "grants": [
    grant(["list-objects", "read-instance", "read-object", "read-query-plan", "run-select", "run-sql-write",
           "run-sql-script"], db_type=["sqlserver"]),
    grant(["read-store", "list-targets"], server_id=["0"])]}
CMD_ROLE = {"role_id": "cmd_every_os", "note": "any command on every OS; reads the store", "grants": [
    grant(["read-host", "run-cmd"], platform=["windows", "linux"]),
    grant(["read-store", "list-targets"], server_id=["0"])]}


def node_users(*extra: dict, store_admin_only: bool | None = True) -> U.McpUsers:
    return U.parse_mcp_users({"roles": [SQL_ROLE, CMD_ROLE], "users": [user("boss", 100), *extra]},
                             settings=replace(SETTINGS, store_admin_only=store_admin_only),
                             inventory_document=INVENTORY, levels=LEVELS, reference=REFERENCE,
                             operations=OPERATIONS)


USERS = node_users(
    user("ana", 50, grants=[grant(["run-select", "copy-files"], server_id=["SQL-A"]),
                            grant(["copy-files"], server_id=["PG-A"])]),
    user("sql", 50, roles=["sql_every_sqlserver"]),
    user("cmd", 80, roles=["cmd_every_os"]),
    user("plain", 50),
    user("off", 50, active=False, grants=[grant(["run-select"], server_id=["SQL-A"])]),
)


def decide(user_id: str, tool: str, operation, servers, *, inventory=None, tools=None, **kw) -> A.Verdict:
    kw.setdefault("app", APP)
    return A.decide(USERS, USERS.user_by_id(user_id), tool=tool, operation=operation, server_ids=servers,
                    inventory_document=INVENTORY if inventory is None else inventory, levels=LEVELS, tools=tools,
                    **kw)


def called(user_id: str, tool: str, operation: str, request: dict, *, tools=None) -> A.Verdict:
    """As A5 will: the operation the call resolved to, the servers its request names, the machines it states."""
    spec = (M.TOOLS if tools is None else tools)[tool]
    command = spec.operations[operation].command
    servers = A.servers_named(command, request, reference=REFERENCE, node_server_id="0")
    machines = A.machines_stated(command, request, reference=REFERENCE)
    return decide(user_id, tool, spec.operations[operation], servers, tools=tools, machines=machines)


# --------------------------------------------------------------------------- #
# UC-437
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("tool, operation, servers", [
    ("run-cmd", "", ["NODE-HOST"]), ("manage-instance", "remove", ["SQL-B"]), ("read-store", "query", ["0"]),
    ("run-sql-write", "", ["STORE"]), ("read-config-reference", "", ["0"]),
], ids=["a command on the node's host", "an inventory change", "the store", "a write on the store", "the reference"])
def test_an_admin_runs_every_tool_ungranted(tool, operation, servers):
    assert decide("boss", tool, operation, servers).verdict == A.ALLOWED
    assert decide("boss", "read-file", "content", [], machines=["host"]).allowed


def test_a_granted_tool_on_its_server_runs():
    assert called("ana", "run-select", "", {"server_id": "SQL-A", "sql_text": "select 1"}).verdict == A.ALLOWED


def test_a_granted_tool_on_another_server_is_refused():
    verdict = called("ana", "run-select", "", {"server_id": "SQL-B", "sql_text": "select 1"})

    assert verdict.verdict == A.REFUSED_GRANT and "ana" in verdict.detail and "SQL-B" in verdict.detail


def test_a_tool_not_granted_on_the_server_is_refused():
    assert called("ana", "read-object", "table", {"server_id": "SQL-A"}).verdict == A.REFUSED_GRANT


def test_a_grant_never_lifts_a_level():
    # A grant above a level refuses the set at load; one that slipped past - built by hand here - still never runs.
    lifted = U.McpUser(user_id="lifted", account="lifted@example.org", active=True, level=50, roles=(),
                       grants=(U.Grant(server_ids=frozenset({"WIN-HOST"}), fields=(),
                                       tools=frozenset({("run-cmd", None)}), origin="own grant"),),
                       allowed_apps=(APP,), tunnel_key_seconds=1, added_by="boss", note="", is_admin=False)
    verdict = A.decide(USERS, lifted, tool="run-cmd", operation="", server_ids=["WIN-HOST"],
                       inventory_document=INVENTORY, levels=LEVELS, app=APP)

    assert verdict.verdict == A.REFUSED_LEVEL and "needs level 80" in verdict.detail


@pytest.mark.parametrize("operation, request_", [
    ("relay", {"source": {"target": "SQL-A", "path": "/a"}, "destination": {"target": "SQL-B", "path": "/b"}}),
    ("relay", {"server_id": "SQL-A", "source": {"target": "PG-A"}, "destination": {"target": "SQL-B"}}),
], ids=["a copy to an ungranted server", "a third server named in one side"])
def test_one_ungranted_server_in_a_request_refuses_it(operation, request_):
    verdict = called("ana", "copy-files", operation, request_)

    assert verdict.verdict == A.REFUSED_GRANT and "no grant of this tool on SQL-B" in verdict.detail
    assert called("ana", "copy-files", "relay",
                  {"source": {"target": "SQL-A"}, "destination": {"target": "PG-A"}}).verdict == A.ALLOWED


def test_a_tool_is_checked_by_what_it_resolves_to():
    # list-objects' databases is held by list-objects: a grant of read-instance does not reach it, and the sql
    # role's list-objects does.
    held = M.TOOLS["list-objects"].operations["databases"]
    names_only = node_users(user("ri", 10, grants=[grant(["read-instance"], server_id=["SQL-A"])]))
    refused = A.decide(names_only, names_only.user_by_id("ri"), tool="list-objects", operation=held,
                       server_ids=["SQL-A"], inventory_document=INVENTORY, levels=LEVELS, app=APP)

    assert refused.verdict == A.REFUSED_GRANT
    # The same operation object reached by any name is the same decision.
    assert decide("sql", "list-objects", held, ["SQL-A"]).verdict == A.ALLOWED


def test_a_tool_naming_no_server_is_granted_on_0():
    assert called("sql", "read-store", "query", {}).verdict == A.ALLOWED
    assert called("ana", "read-store", "query", {}).verdict == A.REFUSED_GRANT


def test_read_config_reference_is_admin_only():
    by_hand = U.McpUser(user_id="reader", account="reader@example.org", active=True, level=50, roles=(),
                        grants=(U.Grant(server_ids=frozenset({"0"}), fields=(),
                                        tools=frozenset({("read-config-reference", None)}), origin="own grant"),),
                        allowed_apps=(APP,), tunnel_key_seconds=1, added_by="boss", note="", is_admin=False)
    verdict = A.decide(USERS, by_hand, tool="read-config-reference", operation="", server_ids=["0"],
                       inventory_document=INVENTORY, levels=LEVELS, app=APP)

    assert verdict.verdict == A.REFUSED_LEVEL
    held = node_users(user("reader", 50, grants=[grant(["read-config-reference"], server_id=["0"])]))
    assert "read-config-reference, which needs level 100" in held.beyond_level[0].said


def test_a_level_80_tool_on_the_nodes_own_host_is_admin_only():
    named = node_users(user("root", 80, grants=[grant(["run-cmd"], server_id=["NODE-HOST"])]))
    said = A.decide(named, named.user_by_id("root"), tool="run-cmd", operation="", server_ids=["NODE-HOST"],
                    inventory_document=INVENTORY, levels=LEVELS, app=APP)
    assert said.verdict == A.REFUSED_NODE_HOST, "a grant that names it gives nothing there"
    assert decide("cmd", "run-cmd", "", ["NODE-HOST"]).verdict == A.REFUSED_NODE_HOST


def test_below_admin_the_store_is_never_written():
    # T29: run-sql-write on the store's own database would write the users and their grants.
    assert decide("sql", "run-sql-write", "", ["STORE"]).verdict == A.REFUSED_NODE_HOST
    assert decide("sql", "run-sql-write", "", ["0"]).verdict == A.REFUSED_NODE_HOST


def test_a_refusal_on_the_nodes_own_servers_says_which_one_it_is_and_why_the_tool_is_not_let_through():
    """A trial run (2026-12-17) was told "below the admin level, on the node's own record, the host it runs on or
    its store only what only reads runs" - which of the three, and why run-select does not count as reading, was left
    to the reader."""
    on_store = decide("sql", "run-select", "", ["STORE"])
    on_host = decide("cmd", "run-cmd", "", ["NODE-HOST"])

    assert on_store.verdict == A.REFUSED_NODE_HOST
    assert on_store.detail == (
        "sql: run-select on STORE refused - it is this node's store; below the admin level only tools that only read "
        "run there, and run-select is not one (it runs with the login's rights, and those decide what it does).")
    assert on_host.detail == (
        "cmd: run-cmd on NODE-HOST refused - it is the host this node runs on; below the admin level only tools that "
        "only read run there, and run-cmd is not one.")


# --------------------------------------------------------------------------- #
# store_admin_only of mcp_tools.json (2.9): the rule above is the node's to state
# --------------------------------------------------------------------------- #
def _on_the_nodes_own(user_id: str, tool: str, servers: list[str], stated: bool | None) -> A.Verdict:
    """`opened` names the store and the host by id; `sql` and `cmd` hold the same tools by a field alone."""
    users = node_users(user("opened", 80, grants=[grant(["run-sql-write", "run-cmd"], server_id=["STORE", "NODE-HOST"])]),
                       user("low", 50, grants=[grant(["run-cmd", "run-sql-write"], server_id=["NODE-HOST", "STORE"])]),
                       user("sql", 50, roles=["sql_every_sqlserver"], grants=[grant(["run-sql-write"], db_type=["postgresql"])]),
                       user("cmd", 80, roles=["cmd_every_os"]), store_admin_only=stated)
    return A.decide(users, users.user_by_id(user_id), tool=tool, operation="", server_ids=servers,
                    inventory_document=INVENTORY, levels=LEVELS, app=APP)


@pytest.mark.parametrize("tool, server", [("run-sql-write", "STORE"), ("run-cmd", "NODE-HOST")])
def test_a_node_that_states_false_lets_a_grant_by_server_id_decide_there(tool, server):
    assert _on_the_nodes_own("opened", tool, [server], False).verdict == A.ALLOWED
    assert _on_the_nodes_own("opened", tool, [server], True).verdict == A.REFUSED_NODE_HOST


def test_false_lifts_no_level_and_lets_no_grant_by_a_field_reach_there():
    assert _on_the_nodes_own("low", "run-cmd", ["NODE-HOST"], False).verdict == A.REFUSED_LEVEL
    assert _on_the_nodes_own("low", "run-sql-write", ["STORE"], False).verdict == A.ALLOWED, "level 50 writes the store"
    assert _on_the_nodes_own("sql", "run-sql-write", ["STORE"], False).verdict == A.REFUSED_GRANT
    assert _on_the_nodes_own("cmd", "run-cmd", ["NODE-HOST"], False).verdict == A.REFUSED_GRANT


def test_a_node_that_does_not_say_refuses_what_changes_there_by_the_fields_name_and_nothing_else():
    refused = _on_the_nodes_own("opened", "run-sql-write", ["STORE"], None)

    assert refused.verdict == A.REFUSED_NODE_HOST
    assert "mcp_tools.json does not state store_admin_only, true or false" in refused.detail
    assert "stated-mcp-tools" in refused.detail, "and what writes it"
    for who, tool, server in (("sql", "run-sql-write", "SQL-A"), ("cmd", "run-cmd", "WIN-HOST"), ("boss", "run-sql-write", "STORE"),
                              ("sql", "read-store", "0")):
        users = node_users(user("sql", 50, roles=["sql_every_sqlserver"]), user("cmd", 80, roles=["cmd_every_os"]), store_admin_only=None)
        assert A.decide(users, users.user_by_id(who), tool=tool, operation="query" if tool == "read-store" else "",
                        server_ids=[server], inventory_document=INVENTORY, levels=LEVELS, app=APP).allowed, (who, tool)


@pytest.mark.parametrize("path", ["dbabrain/mcp/catalogue/mcp_tools.json", "data/mcp_tools.example.json", "data/mcp_tools.json"])
def test_every_file_of_this_tree_states_that_they_are_the_admins(path):
    file = Path(U.__file__).resolve().parents[2] / path
    if not file.is_file():
        pytest.skip("this checkout does not hold it")
    assert json.loads(file.read_text(encoding="utf-8"))["store_admin_only"] is True


def test_a_refusal_names_nothing_beyond_the_call():
    verdict = called("ana", "run-select", "", {"server_id": "SQL-B", "sql_text": "select 1"})
    others = {"SQL-A", "PG-A", "WIN-HOST", "NODE-HOST", "STORE", "boss", "sql_every_sqlserver"}

    assert verdict.detail.startswith("ana: run-select on SQL-B refused - ")
    assert not [word for word in others if word in verdict.detail]


def test_a_sqlserver_selector_reaches_every_sqlserver():
    later = copy.deepcopy(INVENTORY)
    later["db_instances"].append({"server_id": "SQL-NEW", "db_type": "sqlserver", "platform": "windows",
                                  "environment": "prod"})

    assert decide("sql", "run-sql-write", "", ["SQL-NEW"], inventory=later).verdict == A.ALLOWED
    assert decide("sql", "run-sql-write", "", ["SQL-NEW"]).verdict == A.REFUSED_GRANT, "not in the inventory yet"


def test_the_sql_role_reaches_no_other_engine_and_no_command():
    assert decide("sql", "run-sql-write", "", ["PG-A"]).verdict == A.REFUSED_GRANT
    assert decide("sql", "run-cmd", "", ["SQL-A"]).verdict == A.REFUSED_LEVEL


def test_the_cmd_role_reaches_every_os_but_the_nodes_own_host():
    assert decide("cmd", "run-cmd", "", ["WIN-HOST"]).verdict == A.ALLOWED
    assert decide("cmd", "run-cmd", "", ["PG-A"]).verdict == A.ALLOWED
    assert decide("cmd", "run-cmd", "", ["NODE-HOST"]).verdict == A.REFUSED_NODE_HOST
    assert decide("cmd", "read-host", "facts", ["NODE-HOST"]).verdict == A.REFUSED_GRANT, "by server_id only"


def test_both_kinds_read_the_store():
    assert decide("sql", "read-store", "query", ["0"]).verdict == A.ALLOWED
    assert decide("cmd", "read-store", "schema", ["0"]).verdict == A.ALLOWED


# --------------------------------------------------------------------------- #
# Who the caller is, and what the request states
# --------------------------------------------------------------------------- #
def test_a_switched_off_or_unknown_user_runs_nothing():
    assert decide("off", "run-select", "", ["SQL-A"]).verdict == A.REFUSED_INACTIVE
    unknown = A.decide(USERS, USERS.user_of("nobody@example.org"), tool="run-select", operation="",
                       server_ids=["SQL-A"], inventory_document=INVENTORY, levels=LEVELS, app=APP)
    assert unknown.verdict == A.REFUSED_UNKNOWN_ACCOUNT


def test_a_call_from_an_app_the_user_may_not_use_is_refused():
    assert decide("ana", "run-select", "", ["SQL-A"], app="Another App").verdict == A.REFUSED_APP
    assert decide("boss", "run-select", "", ["SQL-A"], app="Another App").verdict == A.REFUSED_APP
    assert decide("ana", "run-select", "", ["SQL-A"], app="").verdict == A.REFUSED_APP


def test_no_switch_leaves_the_app_unread_and_an_unknown_command_is_refused():
    # 2.3 (the operator, 2026-12-17: no exceptions): `app_carried` let a call whose pass named no app through.
    import inspect

    assert "app_carried" not in inspect.signature(A.decide).parameters
    with pytest.raises(A.McpAccessError, match="not described by the reference"):
        A.servers_named("no-such-command", {}, reference=REFERENCE, node_server_id="0")


def test_below_admin_a_server_is_named_by_its_server_id_and_never_stated():
    verdict = called("cmd", "run-cmd", "", {"server_id": "WIN-HOST", "access": {"host": "10.0.0.9"}})

    assert verdict.verdict == A.REFUSED_GRANT and "access states the machine itself" in verdict.detail
    assert called("cmd", "run-cmd", "", {"command": "hostname"}).detail.endswith("the request names no server.")


def test_a_user_lists_only_what_is_granted():
    assert A.reachable_server_ids(USERS.user_by_id("ana"), inventory_document=INVENTORY, levels=LEVELS) \
        == {"SQL-A", "PG-A"}
    assert A.tools_reachable(USERS.user_by_id("ana"), levels=LEVELS) == {"run-select", "copy-files"}
    assert "run-cmd" in A.tools_reachable(USERS.user_by_id("cmd"), levels=LEVELS)
    assert A.tools_reachable(USERS.user_by_id("boss"), levels=LEVELS) == set(M.TOOLS)
    assert A.tools_reachable(USERS.user_by_id("off"), levels=LEVELS) == set()
    assert A.reachable_server_ids(USERS.user_by_id("plain"), inventory_document=INVENTORY, levels=LEVELS) == set()
