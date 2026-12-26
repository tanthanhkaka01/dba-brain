"""The users of a node are held whole or refused whole - who may run what through the relay is never half-read.

2.3 (item 2.3.0.1, step A3; plan ``audits/20261217_plan_mcp_users_levels_grants.md`` 2.7): a relayed MCP call runs as
the user its email is tied to, with that user's level and grants. Users and roles live in the node's store, and the
node holds them as one set - at every load, and before a change is written. A rule that is broken and read past grants
something nobody wrote - an email tied to two users matches the wrong one, a typo in a server grants a record added
later under that name, a whole-tool grant quietly carries operations above the user's level, a grant on the node's own
machine or its store makes its holder admin in effect. So every rule refuses the **whole** set, naming the record and
the rule. An admin is always tied to its account, and the node's linked account is the first admin, so nobody makes
their own email admin by changing the users or answering an invite. How a user is proved (the security level, the
tunnel key's and an invite's lifetimes, the local user) is the node's ``mcp_tools.json``, stated there in full.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from dbabrain.lib import mcp_access as A
from dbabrain.lib import mcp_rights as R
from dbabrain.lib import mcp_tools as M
from dbabrain.lib import mcp_users as U
from dbabrain.lib import shared_objects
from dbabrain.lib.json_io import load_json_file

PACKAGE = Path(U.__file__).resolve().parents[1]
REPO = PACKAGE.parent
REFERENCE = shared_objects.load(PACKAGE / "common" / "catalogue")
LEVELS = R.parse_tool_levels(json.loads(R.shipped_path().read_text(encoding="utf-8")))
OPERATIONS = M.operation_commands(load_json_file(PACKAGE / "common" / "catalogue" / "emergency_operations.json"))

SETTINGS = U.RelaySettings(security_level="account", tunnel_key_seconds=1209600, invite_seconds=86400, certificate_warn_days=3, pass_clock_slack_seconds=300,
                           local_user_id=None, unsigned_tools=("run-select",), signed_call_seconds=120, notice_level="critical",
                           notice_tools=(), store_admin_only=True)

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


def user(user_id: str, level: int, *, account: str | None = "", roles=(), grants=(), added_by: str = "boss",
         apps=("claude.ai",), active: bool = True, tunnel_key_seconds: int | None = None) -> dict:
    return {"user_id": user_id, "account": f"{user_id}@example.org" if account == "" else account,
            "active": active, "level": level, "roles": list(roles), "grants": list(grants),
            "allowed_apps": list(apps), "tunnel_key_seconds": tunnel_key_seconds, "added_by": added_by,
            "note": f"{user_id} of the tests"}


def grant(tools, **servers) -> dict:
    return {"servers": servers, "tools": list(tools)}


ADMIN = user("boss", 100, account="Boss@Example.org")
SQL_ROLE = {"role_id": "sql_every_sqlserver", "note": "any SQL on every SQL Server; reads the store", "grants": [
    grant(["list-objects", "read-instance", "read-object", "read-query-plan", "run-select", "run-sql-write",
           "run-sql-script"], db_type=["sqlserver"]),
    grant(["read-store", "list-targets"], server_id=["0"])]}
CMD_ROLE = {"role_id": "cmd_every_os", "note": "any command on every OS; reads the store", "grants": [
    grant(["read-host", "run-cmd"], platform=["windows", "linux"]),
    grant(["read-store", "list-targets"], server_id=["0"])]}


def users_file(users=(ADMIN,), roles=(), **settings) -> dict:
    """The set as the node assembles it from its store; ``settings`` change the relay's settings it is held to."""
    return {"roles": list(roles), "users": list(users), "_settings": settings}


def parse(document: dict, inventory: dict | None = None) -> U.McpUsers:
    document = dict(document)
    settings = U.RelaySettings(**{**SETTINGS.__dict__, **document.pop("_settings", {})})
    return U.parse_mcp_users(document, settings=settings,
                             inventory_document=INVENTORY if inventory is None else inventory,
                             levels=LEVELS, reference=REFERENCE, operations=OPERATIONS)


def refused(document: dict, *said: str) -> str:
    with pytest.raises(U.McpUsersError) as caught:
        parse(document)
    for words in said:
        assert words in str(caught.value), str(caught.value)
    return str(caught.value)


# --------------------------------------------------------------------------- #
# Accounts (T01, T02)
# --------------------------------------------------------------------------- #
def test_each_account_resolves_to_its_one_user():
    users = parse(users_file([ADMIN, user("ana", 50, roles=["sql_every_sqlserver"])], roles=[SQL_ROLE]))

    assert users.user_of("boss@example.org").user_id == "boss"
    assert users.user_of("  BOSS@example.ORG ").user_id == "boss"
    assert users.user_of("ana@example.org").user_id == "ana"
    assert users.user_of("nobody@example.org") is None
    assert users.user_of("not an email") is None
    assert users.user_of("boss@example.org").is_admin and not users.user_of("ana@example.org").is_admin


def test_one_account_in_two_records_refuses_the_file():
    refused(users_file([ADMIN, user("ana", 50, account=" BOSS@example.org")]), "users[1] (ana)", "boss's")


@pytest.mark.parametrize("account", ["ana", "ana@@example.org", "ana @example.org", "@example.org", "ana@"])
def test_an_account_that_is_no_email_is_refused(account):
    refused(users_file([ADMIN, user("ana", 50, account=account)]), "users[1] (ana)", "not an email address")


def test_a_user_not_tied_yet_is_found_by_its_id_and_is_not_routed():
    users = parse(users_file([ADMIN, user("ana", 10, account=None)]))

    ana = users.user_by_id("ana")
    assert ana is not None and ana.account is None and users.invite_seconds == 86400
    # Nobody can call as a user tied to no email: the Worker is not even told of them.
    assert users.routed_accounts() == [{"account": "boss@example.org", "tunnel_key_seconds": 1209600,
                                        "allowed_apps": ["claude.ai"]}]


def test_nobody_becomes_admin_by_an_invite():
    refused(users_file([user("boss", 100, account=None)]), "an admin is tied to its account")


def test_a_switched_off_user_is_not_routed():
    users = parse(users_file([ADMIN, user("ana", 10, active=False)]))

    assert [route["account"] for route in users.routed_accounts()] == ["boss@example.org"]


# --------------------------------------------------------------------------- #
# The model and the level (T15, T18)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("change, said", [
    ({"level": "50"}, "level"), ({"level": -1}, "level"), ({"level": 101}, "above the admin level 100"),
    ({"colour": "red"}, "colour"), ({"active": "true"}, "active"),
], ids=["level as text", "negative level", "above the ladder", "undeclared key", "active as text"])
def test_a_malformed_user_is_refused(change, said):
    record = {**user("ana", 50), **change}
    refused(users_file([ADMIN, record]), said)


def _mcp_tools(**change) -> dict:
    document = json.loads((PACKAGE / "mcp" / "catalogue" / M.FILE_NAME).read_text(encoding="utf-8"))
    document.update(change)
    return document


def test_the_security_level_is_stated_and_is_one_this_build_runs():
    document = _mcp_tools()
    del document["security_level"]
    with pytest.raises(U.McpUsersError, match="security_level"):
        U.parse_relay_settings(document)
    assert U.parse_relay_settings(_mcp_tools()).security_level == "account", "as shipped"
    assert U.parse_relay_settings(_mcp_tools(security_level="signed")).security_level == U.SIGNED
    with pytest.raises(U.McpUsersError, match="security_level"):
        U.parse_relay_settings(_mcp_tools(security_level="open"))


def test_which_tools_need_no_signature_and_how_far_off_a_deadline_may_be_are_stated():
    """2.7.0.31: a tool misspelt in unsigned_tools would stay signed while its admin believed it open, and a missing
    field would be answered by a guess of the code - so both are refused where the file is read."""
    shipped = U.parse_relay_settings(_mcp_tools())
    assert (shipped.unsigned_tools, shipped.signed_call_seconds) == (("run-select",), 120)
    assert U.parse_relay_settings(_mcp_tools(unsigned_tools=[])).unsigned_tools == ()
    for field in ("unsigned_tools", "signed_call_seconds"):
        document = _mcp_tools()
        del document[field]
        with pytest.raises(U.McpUsersError, match=field):
            U.parse_relay_settings(document)
    # run-sql is the command run-select runs, never a tool's name.
    for wrong in ("run-everything", "run-sql", ""):
        with pytest.raises(U.McpUsersError, match=f"unsigned_tools names '{wrong}'"):
            U.parse_relay_settings(_mcp_tools(unsigned_tools=["run-select", wrong]))
    with pytest.raises(U.McpUsersError, match="unsigned_tools names one tool twice"):
        U.parse_relay_settings(_mcp_tools(unsigned_tools=["run-cmd", "run-cmd"]))
    for wrong in (0, 3601, "120", True, None):
        with pytest.raises(U.McpUsersError, match="signed_call_seconds"):
            U.parse_relay_settings(_mcp_tools(signed_call_seconds=wrong))


def test_ids_of_users_and_roles_are_each_used_once():
    refused(users_file([ADMIN, user("ana", 10), user("ana", 10, account="ana2@example.org")]), "used twice")
    refused(users_file(roles=[SQL_ROLE, SQL_ROLE]), "role_id", "used twice")
    refused(users_file([ADMIN, user("ana", 50, roles=["no_such_role"])]), "'no_such_role' is no role_id")


# --------------------------------------------------------------------------- #
# Grants: what they name exists (T14)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("grants, said", [
    ([grant(["run-select"], server_id=["SQL-Z"])], "'SQL-Z' is no record"),
    ([grant(["run-everything"], server_id=["SQL-A"])], "'run-everything' is no tool"),
    ([grant(["read-instance:gossip"], server_id=["SQL-A"])], "'gossip' is no operation of read-instance"),
    ([grant(["run-select", "run-select"], server_id=["SQL-A"])], "twice"),
    ([grant(["read-instance", "read-instance:status"], server_id=["SQL-A"])], "read-instance is named twice"),
    ([grant(["run-select"], server_id=["SQL-A"]), grant(["read-object"], server_id=["SQL-A"])], "in two grants"),
    ([grant([], server_id=["SQL-A"])], "tools is empty"),
], ids=["unknown server", "unknown tool", "unknown operation", "a tool twice", "a tool and its operation",
        "two grants of one server", "no tool"])
def test_a_grant_naming_what_does_not_exist_is_refused(grants, said):
    # Named by its place: users[1] (ana) where the set's rules refuse it, users.1 where its model does.
    message = refused(users_file([ADMIN, user("ana", 50, grants=grants)]), said)
    assert "users[1] (ana)" in message or "users.1.grants" in message


@pytest.mark.parametrize("servers, said", [
    ({}, "states no field"),
    ({"db_type": []}, "servers.db_type is empty"),
    ({"environment": ["staging"]}, "'staging' is not a value some record has"),
    ({"db_type": ["sybase"]}, "'sybase' is not a value the reference declares"),
    ({"site": ["hanoi"]}, "site"),
], ids=["no field", "an empty list", "a value no record has", "an undeclared db_type", "an undeclared field"])
def test_a_selector_names_only_what_the_inventory_and_the_reference_have(servers, said):
    refused(users_file([ADMIN, user("ana", 50, grants=[{"servers": servers, "tools": ["run-select"]}])]), said)


def test_a_selector_compares_without_case():
    users = parse(users_file([ADMIN, user("ana", 50, grants=[grant(["run-select"], db_type=["SQLServer"])])]))

    assert A.reachable_server_ids(users.user_by_id("ana"), inventory_document=INVENTORY, levels=LEVELS) \
        == {"SQL-A", "SQL-B"}


# --------------------------------------------------------------------------- #
# Grants and the level (T23)
# --------------------------------------------------------------------------- #
def test_a_tool_above_its_users_level_gives_them_nothing_and_stops_nobody_else():
    """A version raised the level of one tool, and a user of level 50 held it by a role. The set was refused whole: no
    call of anybody's was answered, the admin's neither."""
    users = parse(users_file([ADMIN, user("ana", 50, roles=["cmd_every_os"]),
                              user("cam", 80, roles=["cmd_every_os"])], roles=[CMD_ROLE]))

    said = {who: A.decide(users, users.user_by_id(who), tool="run-cmd", operation="", server_ids=["WIN-HOST"],
                          inventory_document=INVENTORY, levels=LEVELS, app="claude.ai").verdict for who in ("ana", "cam", "boss")}
    assert said["ana"] == A.REFUSED_LEVEL and said["cam"] == said["boss"] == A.ALLOWED
    assert "run-cmd" not in A.tools_reachable(users.user_by_id("ana"), levels=LEVELS)
    named = [(item.user_id, item.origin, item.tool) for item in users.beyond_level]
    assert ("ana", "role cmd_every_os", "run-cmd") in named and all(who == "ana" for who, _origin, _tool in named)
    assert "role cmd_every_os names run-cmd, which needs level 80; the user's level is 50" in " ".join(
        item.said for item in users.beyond_level)


def test_a_grant_of_nothing_within_the_level_opens_no_server_by_name_neither():
    users = parse(users_file([ADMIN, user("ana", 50, grants=[grant(["run-cmd"], server_id=["WIN-HOST"]),
                                                             grant(["run-select"], server_id=["SQL-A"])])]))

    assert A.reachable_server_ids(users.user_by_id("ana"), inventory_document=INVENTORY, levels=LEVELS) == {"SQL-A"}


def test_a_whole_tool_grant_needs_the_level_of_its_lowest_operation():
    users = parse(users_file([ADMIN, user("ana", 1, grants=[grant(["read-instance"], server_id=["SQL-A"])])]))

    assert "own grant names read-instance, which needs level 10" in users.beyond_level[0].said


def test_a_level_10_user_may_hold_read_instance_whole_and_reaches_its_level_only():
    users = parse(users_file([ADMIN, user("ana", 10, grants=[grant(["read-instance"], server_id=["SQL-A"])])]))
    ana = users.user_by_id("ana")

    def run(value: str) -> A.Verdict:
        return A.decide(users, ana, tool="read-instance", operation=value, server_ids=["SQL-A"],
                        inventory_document=INVENTORY, levels=LEVELS, app="claude.ai")

    assert run("status").allowed
    assert run("transactions").verdict == A.REFUSED_LEVEL


# --------------------------------------------------------------------------- #
# Admins (T21)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("change", [{"roles": ["sql_every_sqlserver"]},
                                    {"grants": [grant(["run-select"], server_id=["SQL-A"])]}],
                         ids=["a role", "a grant"])
def test_an_admin_takes_no_role_and_no_grant(change):
    refused(users_file([{**ADMIN, **change}], roles=[SQL_ROLE]), "an admin takes no role and no grant")


@pytest.mark.parametrize("added_by", ["stranger", "ana"], ids=["no user", "a user below admin"])
def test_every_user_is_added_by_an_admin_of_the_file(added_by):
    refused(users_file([ADMIN, user("ana", 50), user("bob", 10, added_by=added_by)]),
            "users[2] (bob)", f"added_by {added_by!r} is no admin user")


def test_the_nodes_linked_account_is_an_admin_and_gives_every_other_admin():
    second = user("deputy", 100, added_by="boss")
    users = parse(users_file([ADMIN, second, user("ana", 50, added_by="deputy")]))

    U.check_admins(users, " boss@EXAMPLE.org")
    with pytest.raises(U.McpUsersError, match="no admin user of this node's MCP users is tied to the node's linked"):
        U.check_admins(users, "someone@example.org")
    with pytest.raises(U.McpUsersError, match="is added_by 'boss', not by ana"):
        U.check_admins(parse(users_file([ADMIN, second, user("ana", 100, added_by="ana")])), "ana@example.org")


def test_no_email_makes_itself_admin():
    # Someone who can change the users makes their own email an admin: the node's link is to the operator's account,
    # and an admin the operator's admin did not give is refused - as is a set where no admin is the linked one.
    intruder = user("intruder", 100, added_by="intruder")
    with pytest.raises(U.McpUsersError, match="admin intruder is added_by 'intruder', not by boss"):
        U.check_admins(parse(users_file([ADMIN, intruder])), "boss@example.org")
    with pytest.raises(U.McpUsersError, match="is tied to the node's linked account"):
        U.check_admins(parse(users_file([intruder])), "boss@example.org")


def test_the_local_user_is_an_admin_of_the_file():
    assert parse(users_file(local_user_id="boss")).local_user_id == "boss"
    refused(users_file([ADMIN, user("ana", 50)], local_user_id="ana"), "local_user_id 'ana' is no admin user")
    refused(users_file(local_user_id="nobody"), "local_user_id 'nobody'")


# --------------------------------------------------------------------------- #
# The node's own record and its host (T07, 2.7.5)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("tool", ["run-cmd", "build-showcase", "copy-files", "read-host"])
@pytest.mark.parametrize("server", ["0", "NODE-HOST", "STORE"])
def test_a_grant_of_what_does_not_only_read_there_is_named_and_gives_nothing(tool, server):
    """Named, not a broken set: a node that stated store_admin_only false, gave such a grant and states true again would
    answer nobody, its admin neither. The change that adds one is refused (test_the_mcp_users_admin_commands.py)."""
    level = 80 if tool == "run-cmd" else 50
    users = parse(users_file([ADMIN, user("ana", level, grants=[grant([tool], server_id=[server])])]))
    if tool == "read-host":
        # read-host's ports (probe-host) and facts only read: it is granted there.
        assert users.beyond_level == ()
        return
    (named,) = users.beyond_level
    assert (named.user_id, named.origin, named.tool.split(":")[0]) == ("ana", "own grant", tool)
    assert "does not only read" in named.said and "the host it runs on or its store" in named.said
    assert "store_admin_only of mcp_tools.json is true" in named.said


def test_a_role_that_names_what_is_the_admins_there_is_named_whoever_holds_it():
    role = {"role_id": "store_writer", "note": "x", "grants": [grant(["run-sql-write"], server_id=["STORE"])]}
    users = parse(users_file([ADMIN], roles=[role]))

    assert [(one.user_id, one.origin, one.tool) for one in users.beyond_level] == [("", "role store_writer", "run-sql-write")]


@pytest.mark.parametrize("server", ["0", "NODE-HOST", "STORE"])
def test_a_node_that_states_false_lets_such_a_grant_stand(server):
    users = parse(users_file([ADMIN, user("ana", 80, grants=[grant(["run-cmd", "run-sql-write"], server_id=[server])])],
                             store_admin_only=False))

    assert users.beyond_level == () and users.store_admin_only is False


def test_reads_on_the_node_and_its_host_load():
    users = parse(users_file([ADMIN, user("ana", 50, grants=[
        grant(["read-store", "list-targets"], server_id=["0"]), grant(["read-host"], server_id=["NODE-HOST"])])]))

    assert A.reachable_server_ids(users.user_by_id("ana"), inventory_document=INVENTORY, levels=LEVELS) \
        == {"0", "NODE-HOST"}


def test_below_admin_the_store_is_read_and_never_written():
    # T29: run-sql-write on the store's own database would write the users and their grants.
    written = parse(users_file([ADMIN, user("ana", 50, grants=[grant(["run-sql-write"], server_id=["STORE"])])]))
    assert A.decide(written, written.user_by_id("ana"), tool="run-sql-write", operation="", server_ids=["STORE"],
                    inventory_document=INVENTORY, levels=LEVELS, app="claude.ai").verdict == A.REFUSED_NODE_HOST
    users = parse(users_file([ADMIN, user("ana", 50, grants=[grant(["read-instance"], server_id=["STORE"]),
                                                             grant(["run-sql-write"], db_type=["postgresql"])])]))
    # A selector over every PostgreSQL reaches the other ones - never the store.
    assert A.reachable_server_ids(users.user_by_id("ana"), inventory_document=INVENTORY, levels=LEVELS) \
        == {"STORE", "PG-A"}


def test_the_node_and_its_host_are_named_by_server_id_alone():
    refused(users_file([ADMIN, user("ana", 50, grants=[grant(["read-store"], server_id=["0"], db_type=["host"])])]),
            "named by server_id alone")


def test_a_sqlserver_selector_reaches_every_sqlserver_also_one_added_later_and_never_the_node():
    users = parse(users_file([ADMIN, user("ana", 50, roles=["sql_every_sqlserver"]),
                              user("cam", 80, roles=["cmd_every_os"])], roles=[SQL_ROLE, CMD_ROLE]))
    later = copy.deepcopy(INVENTORY)
    later["db_instances"].append({"server_id": "SQL-NEW", "db_type": "sqlserver", "platform": "windows",
                                  "environment": "prod"})

    reach = A.reachable_server_ids(users.user_by_id("ana"), inventory_document=later, levels=LEVELS)
    assert reach == {"SQL-A", "SQL-B", "SQL-NEW", "0"}
    # Every OS but the machine dbabrain runs on: a platform selector never reaches the node's host.
    cmd = A.reachable_server_ids(users.user_by_id("cam"), inventory_document=INVENTORY, levels=LEVELS)
    assert "NODE-HOST" not in cmd and {"WIN-HOST", "PG-A", "SQL-A", "0"} <= cmd


# --------------------------------------------------------------------------- #
# Apps and the tunnel key's lifetime (2.5, 2.6a)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("change, said", [
    ({"allowed_apps": ["claude.ai", " "]}, "blank name"),
    ({"allowed_apps": ["claude.ai", " claude.ai"]}, "names one app twice"),
    ({"allowed_apps": ["claude.ai", "claude.ai"]}, "allowed_apps"),
    ({"tunnel_key_seconds": 0}, "tunnel_key_seconds"),
    ({"tunnel_key_seconds": -1}, "tunnel_key_seconds"),
    ({"tunnel_key_seconds": "x"}, "tunnel_key_seconds"),
    ({"tunnel_key_seconds": 1.5}, "tunnel_key_seconds"),
], ids=["a blank app", "an app twice after strip", "an app twice", "0 s", "-1 s", "text", "a fraction"])
def test_apps_and_a_key_lifetime_are_stated_whole(change, said):
    refused(users_file([ADMIN, {**user("ana", 10), **change}]), said)


@pytest.mark.parametrize("missing", ["allowed_apps", "tunnel_key_seconds", "account"])
def test_a_user_states_every_field(missing):
    record = user("ana", 10)
    del record[missing]
    refused(users_file([ADMIN, record]), missing)


@pytest.mark.parametrize("field", ["tunnel_key_seconds", "invite_seconds", "local_user_id", "certificate_warn_days"])
def test_mcp_tools_json_states_the_lifetimes_and_the_local_user(field):
    document = _mcp_tools()
    del document[field]
    with pytest.raises(U.McpUsersError, match=field):
        U.parse_relay_settings(document)
    if field != "local_user_id":
        for wrong in (0, -1, "x", 1.5):
            with pytest.raises(U.McpUsersError, match=field):
                U.parse_relay_settings(_mcp_tools(**{field: wrong}))


def test_mcp_tools_json_states_whose_chat_hears_a_change_of_the_users():
    """2.7.0.84: the level is stated - missing, blank or no text, the whole file is refused naming it."""
    document = _mcp_tools()
    del document["notice_level"]
    with pytest.raises(U.McpUsersError, match="notice_level"):
        U.parse_relay_settings(document)
    for wrong in ("", "  ", None, 5, ["mcp"]):
        with pytest.raises(U.McpUsersError, match="notice_level"):
            U.parse_relay_settings(_mcp_tools(notice_level=wrong))
    assert U.parse_relay_settings(_mcp_tools()).notice_level == "critical", "as shipped: where it was said before"
    assert U.parse_relay_settings(_mcp_tools(notice_level=" MCP ")).notice_level == "mcp"


def test_mcp_tools_json_says_whether_the_nodes_own_servers_are_the_admins():
    """Left out, the file still loads - what it decides is refused by its name where it decides; a word is no answer."""
    document = _mcp_tools()
    assert U.parse_relay_settings(document).store_admin_only is True, "as shipped"
    del document["store_admin_only"]
    assert U.parse_relay_settings(document).store_admin_only is None
    assert U.parse_relay_settings(_mcp_tools(store_admin_only=False)).store_admin_only is False
    for wrong in ("no", 0, None):
        with pytest.raises(U.McpUsersError, match="store_admin_only"):
            U.parse_relay_settings(_mcp_tools(store_admin_only=wrong))


def test_mcp_tools_json_states_where_a_keys_code_may_go_each_a_bare_host():
    """ORD 568: redirect_hosts and redirect_host_required are stated; each host is bare and compared lower case."""
    for field in ("redirect_hosts", "redirect_host_required"):
        document = _mcp_tools()
        del document[field]
        with pytest.raises(U.McpUsersError, match=field):
            U.parse_relay_settings(document)
    held = U.parse_relay_settings(_mcp_tools(redirect_hosts=["Claude.AI", "claude.com.", "[::1]"]))
    assert held.redirect_hosts == ("claude.ai", "claude.com", "::1") and held.redirect_host_required is True
    for wrong in (["https://claude.ai"], ["claude.ai/api"], ["claude.ai:443"], [" "], ["claude.ai", "CLAUDE.AI"]):
        with pytest.raises(U.McpUsersError, match="redirect_hosts"):
            U.parse_relay_settings(_mcp_tools(redirect_hosts=wrong))
    with pytest.raises(U.McpUsersError, match="redirect_host_required"):
        U.parse_relay_settings(_mcp_tools(redirect_host_required="yes"))


def test_a_user_without_a_lifetime_takes_the_nodes():
    users = parse(users_file([ADMIN, user("ana", 10, tunnel_key_seconds=259200)]))

    assert users.user_by_id("boss").tunnel_key_seconds == 1209600
    assert users.user_by_id("ana").tunnel_key_seconds == 259200


def test_the_shipped_mcp_tools_json_its_example_and_the_masters_state_how_a_user_is_proved():
    for path in (PACKAGE / "mcp" / "catalogue" / M.FILE_NAME, REPO / "data" / "mcp_tools.example.json"):
        settings = U.parse_relay_settings(json.loads(path.read_text(encoding="utf-8")), source=str(path))
        # Shipped null: no install runs a local call as a user nobody named.
        assert settings.security_level in U.BUILT_SECURITY_LEVELS and settings.local_user_id is None
    own = REPO / "data" / M.FILE_NAME
    if own.is_file():  # the master's own file: a public checkout has only the example
        settings = U.parse_relay_settings(json.loads(own.read_text(encoding="utf-8")), source=str(own))
        # The node's admin states who a local call runs as - the master's operator stated his admin (bb91d643,
        # 2026-12-17); null, as shipped, refuses every local call.
        assert settings.security_level in U.BUILT_SECURITY_LEVELS
        assert settings.local_user_id is None or settings.local_user_id.strip()


def test_upgrade_config_states_the_relays_fields_at_the_shipped_files_values(tmp_path):
    from dbabrain.common import config_upgrade

    (tmp_path / M.FILE_NAME).write_text(json.dumps(dict(M.DEFAULTS)), encoding="utf-8")
    config_upgrade._stated_mcp_tools(tmp_path, dry_run=False, before_write=lambda _p: None)
    stated = json.loads((tmp_path / M.FILE_NAME).read_text(encoding="utf-8"))

    assert U.parse_relay_settings(stated) == U.parse_relay_settings(_mcp_tools())


def test_a_node_of_an_earlier_version_is_given_the_signing_fields_and_keeps_what_it_states(tmp_path):
    from dbabrain.common import config_upgrade

    # As a 2.7.0.29 node's file: its own redirect_hosts and local user, no word on signing.
    older = _mcp_tools(redirect_hosts=["claude.ai", "localhost"], local_user_id="boss")
    del older["unsigned_tools"], older["signed_call_seconds"]
    path = tmp_path / M.FILE_NAME
    path.write_text(json.dumps(older), encoding="utf-8")
    with pytest.raises(U.McpUsersError, match="unsigned_tools"):
        U.load_relay_settings(data_dir=tmp_path)

    config_upgrade._stated_mcp_tools(tmp_path, dry_run=False, before_write=lambda _p: None)

    settings = U.load_relay_settings(data_dir=tmp_path)
    assert (settings.unsigned_tools, settings.signed_call_seconds, settings.security_level) == (
        ("run-select",), 120, "account")
    assert (settings.redirect_hosts, settings.local_user_id) == (("claude.ai", "localhost"), "boss")


def test_an_empty_set_holds_no_user():
    users = parse({"roles": [], "users": []})

    assert users.users == () and users.routed_accounts() == []
    with pytest.raises(U.McpUsersError, match="users"):
        parse({"roles": []})


def test_every_selector_field_is_a_field_of_an_inventory_record():
    # A selector field is read on each inventory record under its own name: one that is no db_instance field would
    # match no record, and its grant would quietly grant nothing.
    selector = next(item for item in REFERENCE if item["object"] == U.SELECTOR_OBJECT)
    instance = {field["field"] for field in next(item for item in REFERENCE if item["object"] == U.INSTANCE_OBJECT)
                ["fields"]}
    strangers = [field["field"] for field in selector["fields"] if field["field"] not in instance]

    assert strangers == [], f"{U.SELECTOR_OBJECT} fields that are no {U.INSTANCE_OBJECT} field: {strangers}"


def test_a_selector_field_that_is_no_inventory_field_refuses_the_set():
    reference = copy.deepcopy(REFERENCE)
    selector = next(item for item in reference if item["object"] == U.SELECTOR_OBJECT)
    selector["fields"].append({**selector["fields"][-1], "field": "colour"})

    with pytest.raises(U.McpUsersError, match="mcp_server_selector.colour is no field of db_instance"):
        U.parse_mcp_users({"roles": [], "users": [ADMIN]}, settings=SETTINGS, inventory_document=INVENTORY,
                          levels=LEVELS, reference=reference, operations=OPERATIONS)
