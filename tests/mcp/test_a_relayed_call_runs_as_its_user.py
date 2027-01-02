"""A call relayed by dbabrain.dev runs as its user - checked in order, stored before it is decided (2.3, 2.3.0.1).

The operator, 2026-12-17: *MCP runs per user*; *every MCP request is stored whole*; *a call needs both - a user in
dbabrain and that user's email signed in*. ``lib.mcp_access`` holds the decision and ``db.mcp_requests`` the rows;
this file holds the server that puts them together (``mcp.server.call_tool``, plan section 3): the account resolved
before any tool is looked up, the tunnel key checked, the row written first (a row that cannot be written refuses the
call), the decision on what the call **resolves to**, today's refusals, then the run - and a refusal that says no more
than the call sent. What would go wrong without it is exactly what users are for: a user below admin running what
they were never granted, two people's calls mixing their rights, or a call nobody can find afterwards.

Nothing here reaches a server or the live store: a SQLite store in the test's folder, a small inventory, and a stand-in
for the process a command tool starts.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from answer_samples import command_answer
from run_sql_answer import run_select_answer

from dbabrain.db import mcp_requests as R
from dbabrain.db.store import DbaBrainStore
from dbabrain.lib import mcp_calls
from dbabrain.lib import mcp_tools as M
from dbabrain.lib import shared_objects
from dbabrain.lib.json_io import load_json_file
from dbabrain.mcp import server as S
from dbabrain.mcp import users as U

PACKAGE = Path(S.__file__).resolve().parents[1]
REFERENCE = shared_objects.load(PACKAGE / "common" / "catalogue")
OPERATIONS = M.operation_commands(load_json_file(PACKAGE / "common" / "catalogue" / "emergency_operations.json"))
APP = "claude.ai"
OWNER = "boss@example.org"

#: Each record states what the inventory's model asks of it - a record that breaks it is left out where the file is read.
INVENTORY = {
    "db_instances": [
        {"server_id": server_id, "db_type": db_type, "platform": platform, "environment": environment,
         "site": "ACME", "ip": f"192.0.2.{index + 10}", "active": True}
        for index, (server_id, db_type, platform, environment) in enumerate((
            ("SQL-A", "sqlserver", "windows", "prod"), ("SQL-B", "sqlserver", "windows", "test"),
            ("PG-A", "postgresql", "linux", "prod"), ("WIN-HOST", "host", "windows", "prod"),
            ("NODE-HOST", "host", "linux", "prod"), ("STORE", "postgresql", "linux", "prod")))
    ],
    "dbabrain_node": {"server_id": "0", "store_server_id": "STORE", "host_server_id": "NODE-HOST",
                      "note": "the node of these tests"},
}


def grant(tools, **servers) -> dict:
    return {"servers": servers, "tools": list(tools)}


def user(user_id: str, level: int, *, roles=(), grants=(), active=True, apps=(APP,), seconds=None) -> dict:
    return {"user_id": user_id, "level": level, "roles": list(roles), "grants": list(grants),
            "allowed_apps": list(apps), "tunnel_key_seconds": seconds, "active": active, "added_by": "boss",
            "note": f"{user_id} of the tests"}


CMD_ROLE = {"role_id": "cmd_every_os", "note": "any command on every OS; reads the store", "grants": [
    grant(["read-host", "run-cmd"], platform=["windows", "linux"]),
    grant(["read-store", "list-targets"], server_id=["0"])]}


class Ran:
    """What reached a process - nothing runs for real. ``answers`` by command; ``hold`` seconds each run takes."""

    def __init__(self) -> None:
        self.commands: list[str] = []
        self.hold = 0.0
        self.lock = threading.Lock()
        self.answers = {"list-targets": {"success": True, "operation": "list-targets", "message": "6 target(s)",
                                         "data": {"targets": [{"server_id": item["server_id"], "active": True}
                                                              for item in INVENTORY["db_instances"]]},
                                         "metrics": {"target_count": 6, "active_count": 6}}}

    def command_call(self, settings, entries, operations, command, request, *, data_dir, secrets, spawn, admin):
        # The shape of lib.mcp_calls.command_call: its refusals first, then the process the caller's spawn starts.
        if M.secrets_carried(command, request):
            raise mcp_calls.McpToolError("no secret enters through MCP")
        result = spawn(command, request, timeout_seconds=5)
        return result, bool(result.get("success"))

    def spawn(self, command, request, timeout_seconds=0):
        if self.hold:
            time.sleep(self.hold)
        with self.lock:
            self.commands.append(command)
        # Each its whole answer: every answer is held to its operation's model before it is sent (2.7.0.27).
        if command in self.answers:
            return self.answers[command]
        if command == "run-sql":
            # As lib.mcp_calls.command_call answers it for run-select: the rows once, named as the tool.
            return run_select_answer(request)
        return command_answer(command)


class Node:
    """A node in the test's folder: its data, its store, its users - and what it logged."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch, *, local_user_id: str | None = None) -> None:
        self.root = root
        self.data = root / "data"
        self.data.mkdir(parents=True, exist_ok=True)
        (self.data / "db_instances.json").write_text(json.dumps(INVENTORY), encoding="utf-8")
        settings = load_json_file(PACKAGE / "mcp" / "catalogue" / M.FILE_NAME)
        settings["local_user_id"] = local_user_id
        (self.data / M.FILE_NAME).write_text(json.dumps(settings), encoding="utf-8")
        self.store = DbaBrainStore(root / "store.sqlite")
        self.store.initialize()
        self.node = S.Node(data_dir=self.data, config_path=None, settings=M.parse_mcp_tools(dict(M.DEFAULTS)),
                           reference=REFERENCE, operations=set(OPERATIONS))
        self.node._users = U.NodeUsers(self.node, store_=self.store)
        self.logged: list[dict] = []
        self.ran = Ran()
        self.told: list[str] = []
        monkeypatch.setattr(S, "_log", lambda node, **row: (self.logged.append(row), len(self.logged))[1])
        monkeypatch.setattr(S.mcp_calls, "command_call", self.ran.command_call)
        monkeypatch.setattr(S.common_cli, "spawn", self.ran.spawn)
        #: Whether each read-store ran as an admin's (2.6.0.2).
        self.store_admin: list[bool] = []
        monkeypatch.setattr(S, "_store_tool", lambda node, tool, arguments, *, admin: (
            self.ran.commands.append(tool), self.store_admin.append(admin), {"rows": [[1]]})[2])
        monkeypatch.setattr(U, "_operator_chat", lambda level: ("chat-of-the-operator", ""))

    def seed(self, *extra: dict, ties: dict[str, str] | None = None) -> None:
        R.role_upsert(self.store, CMD_ROLE, by="test")
        for record in (user("boss", 100), *extra):
            R.user_upsert(self.store, record, by="test")
        tied = []
        for user_id, account in {"boss": OWNER, **{item["user_id"]: f"{item['user_id']}@example.org"
                                                   for item in extra}, **(ties or {})}.items():
            if account:
                # Tied two days before the passes' keys were issued (an hour ago): a key issued before its tie never
                # opens it (2.6.0.3).
                R.tie_account(self.store, user_id, account, by="test", now=datetime.now(timezone.utc) - timedelta(days=2))
                tied.append(account)
        # dbabrain.dev's key term for each routed account, as its accounts-ok states it (2.3: a key is held to it).
        self.node.users().accounts_answered([{"account": account, "tunnel_key_seconds": 1209600} for account in tied])

    def rows(self, table: str = "mcp_requests") -> list[dict]:
        with self.store.connect() as conn:
            return [dict(row) for row in conn.execute(f"SELECT * FROM {table}").fetchall()]

    def telegram(self) -> list[str]:
        with self.store.connect() as conn:
            return [row["message_text"] for row in conn.execute("SELECT message_text FROM telegram_send_messages")]


def a_pass(user_id: str, **extra) -> dict:
    """What a 2.3 Worker signs for a frame: who asked, the app, the key (its issue and end), the machine."""
    now = int(time.time())
    return {"v": 1, "id": str(uuid.uuid4()), "user": f"{user_id}@example.org" if "@" not in user_id else user_id,
            "account": OWNER, "iat": now, "exp": now + 120, "client_id": "client-1", "client_name": APP, "redirect_host": "claude.ai",
            "key_id": f"key-{user_id}", "key_iat": now - 3600, "key_exp": now + 86400, "ip": "203.0.113.7",
            "country": "VN", "ua": "claude-test/1.0", "request_id": str(uuid.uuid4()), **extra}


def relayed(node: Node, who: str, tool: str, arguments: dict, **pass_fields) -> dict:
    token = S.PASS.set(a_pass(who, **pass_fields))
    try:
        return json.loads(S.call_tool(node.node, tool, arguments))
    finally:
        S.PASS.reset(token)


@pytest.fixture
def node(tmp_path, monkeypatch) -> Node:
    made = Node(tmp_path, monkeypatch)
    made.seed(user("ana", 50, grants=[grant(["run-select", "list-targets"], server_id=["SQL-A"]),
                                     grant(["read-store", "list-targets"], server_id=["0"])]),
              user("cmd", 80, roles=["cmd_every_os"], grants=[grant(["send-file"], server_id=["WIN-HOST"])]))
    return made


SELECT_ON = lambda server_id: {"request": {"server_id": server_id, "sql_text": "SELECT name FROM sys.databases"}}  # noqa: E731


# --------------------------------------------------------------------------- #
# UC-439: every relayed call and refusal recorded with its user
# --------------------------------------------------------------------------- #
def test_a_run_call_records_its_user(node):
    answer = relayed(node, "ana", "run-select", SELECT_ON("SQL-A"))

    assert answer.get("success") is True and node.ran.commands == ["run-sql"]
    logged = node.logged[-1]
    assert (logged["tool"], logged["user_id"], logged["verdict"], logged["server_id"], logged["ok"]) == (
        "run-select", "ana", "allowed", "SQL-A", True)
    row = node.rows()[-1]
    assert (row["user_id"], row["status"], row["verdict"], row["key_id"], row["via"]) == (
        "ana", "done", "allowed", "key-ana", "relay")
    assert (row["oauth_client_name"], row["client_ip"], row["tool"], row["command"]) == (
        APP, "203.0.113.7", "run-select", "run-sql")
    assert json.loads(row["server_ids"]) == ["SQL-A"] and row["job_run_id"] == len(node.logged)
    assert json.loads(row["result_json"]) == answer, "the whole answer the caller was sent"
    assert row["started_at"] is not None and row["finished_at"] is not None


def test_a_relayed_calls_row_holds_dbabrain_devs_request_id_from_its_verified_pass(node):
    """oracle/0005 (the operator, 2026-12-17: *store both ids in both places*): the row joins dbabrain.dev's record of
    the same call by what dbabrain.dev signed - and by the frame's id, as before."""
    relay_request = "0f0f0f0f-0f0f-4f0f-8f0f-0f0f0f0f0f0f"

    relayed(node, "ana", "run-select", SELECT_ON("SQL-A"), request_id=relay_request, id="1e1e1e1e-1e1e-4e1e-8e1e-1e1e1e1e1e1e")
    relayed(node, "ana", "run-select", SELECT_ON("SQL-B"), request_id="2d2d2d2d-2d2d-4d2d-8d2d-2d2d2d2d2d2d")

    ran, refused = node.rows()
    assert (ran["relay_request_id"], ran["frame_id"]) == (relay_request, "1e1e1e1e-1e1e-4e1e-8e1e-1e1e1e1e1e1e")
    assert (refused["verdict"], refused["relay_request_id"]) == ("refused_grant", "2d2d2d2d-2d2d-4d2d-8d2d-2d2d2d2d2d2d"), \
        "a refused call is joined the same way"


def test_a_refused_call_records_why_and_no_values(node):
    answer = relayed(node, "ana", "run-select", SELECT_ON("SQL-B"))

    assert answer["success"] is False and answer["refused"] == "refused_grant" and node.ran.commands == []
    logged = node.logged[-1]
    assert (logged["user_id"], logged["verdict"], logged["ok"]) == ("ana", "refused_grant", False)
    assert "sys.databases" not in json.dumps(logged["rule"]), "never the request's values"
    row = node.rows()[-1]
    assert (row["status"], row["verdict"], row["started_at"], row["result_json"]) == (
        "refused", "refused_grant", None, None)


@pytest.mark.parametrize("request_, operation", [
    ({"server_id": "SQL-A", "view": "status", "timeout_seconds": 30}, "status"),
    ({"server_id": "SQL-A", "view": "no-such-view"}, None),
], ids=["a field another operation takes", "an operation the tool does not have"])
def test_a_call_refused_as_a_bad_request_still_records_the_tool_and_the_server_it_names(node, request_, operation):
    """A trial run (2026-12-17): a read-instance status sent with a field only another view takes was refused as a
    bad request, and its row said tool NULL and server_ids [] - which call it was had to be read out of request_json."""
    answer = relayed(node, "ana", "read-instance", {"request": request_})

    assert answer["refused"] == "refused_request" and node.ran.commands == []
    row = node.rows()[-1]
    assert (row["verdict"], row["tool_sent"], row["tool"], row["operation"]) == (
        "refused_request", "read-instance", "read-instance", operation)
    assert json.loads(row["server_ids"]) == ["SQL-A"]
    assert node.logged[-1]["server_id"] == "SQL-A", "the job_runs row names it too"


def test_a_local_call_refused_as_a_bad_request_records_its_tool_and_server_too(tmp_path, monkeypatch):
    named = Node(tmp_path / "named", monkeypatch, local_user_id="boss")
    named.seed()

    answer = json.loads(S.call_tool(named.node, "read-instance", {"request": {
        "server_id": "SQL-A", "view": "status", "timeout_seconds": 30}}))

    assert answer["refused"] == "refused_request"
    row = named.rows()[-1]
    assert (row["via"], row["tool"], row["operation"], json.loads(row["server_ids"])) == (
        "local", "read-instance", "status", ["SQL-A"])


def test_a_call_its_command_did_not_carry_out_is_stored_failed_with_the_commands_error(node):
    """A trial run (2026-12-17): two run-cmd calls the confirmation gate stopped were read, beside the ones that
    ran, only as `allowed`. The verdict is the rights' decision and stays `allowed`; the status and error_text say
    the command answered that it did not succeed - and a call that did ends `done` with no error."""
    node.ran.answers["run-sql"] = {"success": False, "operation": "run-sql", "error_kind": "refused",
                                   "error": "the login was refused by the server"}

    failed = relayed(node, "ana", "run-select", SELECT_ON("SQL-A"))
    node.ran.answers.pop("run-sql")
    done = relayed(node, "ana", "run-select", SELECT_ON("SQL-A"))

    assert failed["success"] is False and done["success"] is True
    stopped, ran = node.rows()
    assert (stopped["verdict"], stopped["status"], stopped["error_text"]) == (
        "allowed", "failed", "refused: the login was refused by the server")
    assert (ran["verdict"], ran["status"], ran["error_text"]) == ("allowed", "done", None)


def test_list_targets_says_how_many_it_lists_then_how_many_are_active_and_switched_off(tmp_path, monkeypatch):
    """A trial run (2026-12-17) read "29 target(s) you can address; 12 switched off" above a list of 41."""
    made = Node(tmp_path, monkeypatch)
    made.seed(user("lister", 50, grants=[grant(["run-select"], server_id=["SQL-A", "SQL-B", "PG-A"]),
                                         grant(["list-targets"], server_id=["0"])]))
    made.ran.answers["list-targets"]["data"]["targets"][1]["active"] = False  # SQL-B

    answer = relayed(made, "lister", "list-targets", {"request": {}})

    assert [item["server_id"] for item in answer["data"]["targets"]] == ["SQL-A", "SQL-B", "PG-A"]
    assert answer["message"] == ("3 target(s) you can address: 2 active, 1 switched off (active: false) - listed, "
                                 "and nothing scheduled runs on those, except a backup or restore entry that is active itself.")
    assert (answer["metrics"]["target_count"], answer["metrics"]["active_count"]) == (3, 2)


# --------------------------------------------------------------------------- #
# UC-435: the users of the store, as the server runs them
# --------------------------------------------------------------------------- #
def test_no_readable_users_set_refuses_every_call_relayed_or_local(node):
    # ana's grant names SQL-A; the inventory loses it, so the whole set no longer holds (T08, T14).
    broken = {**INVENTORY, "db_instances": [item for item in INVENTORY["db_instances"] if item["server_id"] != "SQL-A"]}
    (node.data / "db_instances.json").write_text(json.dumps(broken), encoding="utf-8")

    for who in ("ana", "boss"):
        answer = relayed(node, who, "read-store", {"view": "query", "sql": "select 1"})
        assert answer["refused"] == "refused_users_file", "nothing falls back to 'the linked account is admin'"
        assert "SQL-A" not in answer["error"] and "ana" not in answer["error"].replace(f"{who}:", "", 1)
    assert node.ran.commands == []
    assert {row["verdict"] for row in node.rows()} == {"refused_users_file"}

    # Until 2.3 a local call still ran on a set that did not hold; now it runs as local_user_id, held to the set.
    settings = json.loads((node.data / M.FILE_NAME).read_text(encoding="utf-8"))
    (node.data / M.FILE_NAME).write_text(json.dumps({**settings, "local_user_id": "boss"}), encoding="utf-8")
    local = json.loads(S.call_tool(node.node, "read-store", {"view": "query", "sql": "select 1"}))
    assert local["refused"] == "refused_users_file" and node.ran.commands == []
    assert node.rows()[-1]["via"] == "local"


def test_read_store_runs_below_the_admin_level_for_a_user_below_it_and_as_an_admins_for_an_admin(node):
    """2.6.0.2: the tables read below the admin level are mcp_tools.json's open ones - the caller's level decides."""
    relayed(node, "ana", "read-store", {"view": "query", "sql": "select 1"})
    relayed(node, "boss", "read-store", {"view": "query", "sql": "select 1"})

    assert node.store_admin == [False, True]


def test_a_user_switched_off_is_refused_at_the_next_call(node):
    assert relayed(node, "ana", "run-select", SELECT_ON("SQL-A"))["success"] is True
    R.user_upsert(node.store, user("ana", 50, active=False, grants=[
        grant(["run-select", "list-targets"], server_id=["SQL-A"]),
        grant(["read-store", "list-targets"], server_id=["0"])]), by="test")

    assert relayed(node, "ana", "run-select", SELECT_ON("SQL-A"))["refused"] == "refused_inactive"
    R.user_remove(node.store, "ana", by="test")
    assert relayed(node, "ana", "run-select", SELECT_ON("SQL-A"))["refused"] == "refused_unknown_account"
    assert node.ran.commands == ["run-sql"], "no restart, and nothing ran after the change"


def test_a_frame_of_an_unknown_account_is_refused_before_any_tool_is_looked_up(node, monkeypatch):
    looked_up = []
    monkeypatch.setattr(S.mcp_calls, "resolve", lambda *a, **k: looked_up.append(a) or pytest.fail("looked up"))

    answer = relayed(node, "stranger@example.net", "run-select", {"request": {"server_id": "SQL-A",
                                                                              "password": "pw-of-a-stranger"}})

    assert answer["refused"] == "refused_unknown_account" and looked_up == [] and node.ran.commands == []
    assert node.rows() == [], "no request row: a frame of no user has no user to point at"
    kept = node.rows("mcp_unknown_account_frames")
    assert [row["account"] for row in kept] == ["stranger@example.net"]
    assert "pw-of-a-stranger" not in kept[0]["request_json"]
    assert len(kept[0]["relay_request_id"]) == 36, "kept apart, still joined to dbabrain.dev's row of the call"


# --------------------------------------------------------------------------- #
# UC-437 at the server
# --------------------------------------------------------------------------- #
def test_no_tool_below_admin_writes_or_deletes_a_node_config_file(node):
    to_config = {"request": {"operation": "file", "server_id": "WIN-HOST", "local_path": "runtime/output/a.json",
                             "remote_path": "D:/dbabrain/data/mcp_tools.json"}}

    answer = relayed(node, "cmd", "send-file", to_config)
    assert answer["refused"] == "refused_config_file" and node.ran.commands == []
    assert relayed(node, "cmd", "send-file", {"request": {"operation": "file", "server_id": "WIN-HOST", "local_path": "runtime/output/a.txt",
                                                          "remote_path": "D:/drop/a.txt"}})["success"] is True
    assert relayed(node, "boss", "send-file", to_config)["success"] is True, "the admin's own node"
    assert [row["verdict"] for row in node.rows()] == ["refused_config_file", "allowed", "allowed"]


def test_a_user_lists_only_what_is_granted(node):
    targets = relayed(node, "ana", "list-targets", {"request": {}})
    assert [item["server_id"] for item in targets["data"]["targets"]] == ["SQL-A"]
    assert targets["metrics"]["target_count"] == 1 and "6" not in targets["message"]
    assert len(relayed(node, "boss", "list-targets", {"request": {}})["data"]["targets"]) == 6
    assert relayed(node, "ana", "list-targets", {"request": {"format": "txt"}})["refused"] == "refused_request"

    names = [tool["name"] for tool in S.tool_list(node.node)]
    token = S.PASS.set(a_pass("ana"))
    try:
        assert set(S.tools_of_caller(node.node, names)) == {"run-select", "list-targets", "read-store"}
    finally:
        S.PASS.reset(token)
    assert S.tools_of_caller(node.node, names) == names, "a local caller is offered every tool"


def test_the_tool_list_a_relayed_client_receives_is_its_users(node):
    pytest.importorskip("mcp.server")
    server = S.build_server(node.node)

    async def listed(who: str | None) -> set[str]:
        token = S.PASS.set(a_pass(who) if who else {})
        try:
            return {tool.name for tool in await server.list_tools()}
        finally:
            S.PASS.reset(token)

    assert asyncio.run(listed("ana")) == {"run-select", "list-targets", "read-store"}
    assert "run-cmd" in asyncio.run(listed("cmd")) and "run-select" not in asyncio.run(listed("cmd"))
    assert asyncio.run(listed("stranger@example.net")) == set()
    assert len(asyncio.run(listed(None))) == len(S.tool_list(node.node))


def test_a_user_who_sees_every_tool_runs_none(node):
    """The operator, 2026-12-22, of the account a directory signs in with: *let it show all 45 tools, with the lowest right,
    level 0 - only shown; to run one is not allowed* (2.7.0.68, ``tools_listed``)."""
    R.user_upsert(node.store, user("seer", 0), by="test")
    R.tie_account(node.store, "seer", "seer@example.org", by="test", now=datetime.now(timezone.utc) - timedelta(days=2))
    node.node.users().accounts_answered([{"account": "seer@example.org", "tunnel_key_seconds": 1209600}])
    names = [tool["name"] for tool in S.tool_list(node.node)]

    def shown(who: str) -> list[str]:
        token = S.PASS.set(a_pass(who))
        try:
            return S.tools_of_caller(node.node, names)
        finally:
            S.PASS.reset(token)

    assert shown("seer") == [], "as shipped a user is shown what they may call"
    settings = node.data / "mcp_tools.json"
    settings.write_text(json.dumps({**json.loads(settings.read_text(encoding="utf-8")), "tools_listed": "all"}), encoding="utf-8")

    assert shown("seer") == names and shown("ana") == names
    for name in names:
        operation = next(iter(M.TOOLS[name].operations))
        asked = {"server_id": "SQL-A", **({"operation": operation} if operation else {})}
        refused = relayed(node, "seer", name, {"request": asked}).get("refused")
        assert refused in ("refused_level", "refused_grant", "refused_request"), f"{name}: {refused}"
    assert node.ran.commands == [], "shown is not given"
    assert shown("stranger@example.net") == []
    R.user_remove(node.store, "seer", by="test")
    assert shown("seer") == [], "nor is a user who was removed shown anything"


def test_read_stores_description_sends_no_caller_to_a_tool_by_name():
    """read-store is offered to a user who may have no other tool (a trial run, 2026-12-17: it said "a live server
    is read by read-instance or run-select" to a user with neither)."""
    from dbabrain.lib.mcp_tool_text import TOOL_TEXT

    text = TOOL_TEXT["read-store"]
    assert not [name for name in M.TOOLS if name != "read-store" and name in text], text


def test_the_node_answers_server_discover_when_its_method_header_crosses_with_it(node):
    """The node's half of 2026-12-17's 400: claude.ai's `server/discover` probe carries the 2026-07-28 protocol
    version, and the node's MCP SDK holds the body to an `Mcp-Method` header - which the Worker dropped. With it the
    probe is answered; without it the SDK answers -32020 (the Worker's half: `forwardedHeaders`, npm test)."""
    pytest.importorskip("mcp.server")
    from dbabrain.mcp.relay import LocalMcp

    local = LocalMcp(node.node)
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {"_meta": {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}}})
    version = {"mcp-protocol-version": "2026-07-28", "x-dbabrain-user": "ana@example.org"}

    async def both() -> tuple[dict, dict]:
        token = S.PASS.set(a_pass("ana"))
        try:
            async with local.running():
                without = await local.answer({"id": "f1", "headers": version, "body": body})
                with_method = await local.answer({"id": "f2", "body": body,
                                                  "headers": {**version, "mcp-method": "server/discover"}})
                return without, with_method
        finally:
            S.PASS.reset(token)

    without, with_method = asyncio.run(both())

    assert (without["status"], json.loads(without["body"])["error"]["code"]) == (400, -32020)
    assert with_method["status"] == 200
    assert json.loads(with_method["body"])["result"]["supportedVersions"] == ["2026-07-28"]


@pytest.mark.parametrize("passed", [None, {}], ids=["none", "an empty one"])
def test_a_frame_whose_caller_was_lost_on_the_way_runs_nothing(node, passed):
    """A call with no pass is this machine's own, and that runs as the node's admin. In the process that answers dbabrain.dev there
    is no such call: one that names nobody is a mistake somewhere before it, and until 2026-12-25 it would have run as the admin,
    whoever had sent it. Asked through the SDK, as a frame is, on a node whose local user is that admin."""
    pytest.importorskip("mcp.server")
    from dbabrain.mcp.relay import LocalMcp

    settings = json.loads((node.data / M.FILE_NAME).read_text(encoding="utf-8"))
    (node.data / M.FILE_NAME).write_text(json.dumps({**settings, "local_user_id": "boss"}), encoding="utf-8")
    local = LocalMcp(node.node)

    def body(method: str, **params) -> str:
        return json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})

    async def scene() -> tuple[dict, dict]:
        token = None if passed is None else S.PASS.set(passed)
        try:
            async with local.running():
                return (await local.answer({"id": "f1", "body": body("tools/call", name="run-select", arguments=SELECT_ON("SQL-A"))}),
                        await local.answer({"id": "f2", "body": body("tools/list")}))
        finally:
            if token is not None:
                S.PASS.reset(token)

    called, listed = asyncio.run(scene())

    said = json.loads(json.loads(called["body"])["result"]["content"][0]["text"])
    assert said["success"] is False and said["refused"] == "refused_no_caller"
    assert node.ran.commands == [] and node.rows() == [], "nothing ran, and nobody's name is on it"
    assert node.logged[-1]["verdict"] == "refused_no_caller"
    assert json.loads(listed["body"])["result"]["tools"] == []


def test_the_same_call_on_the_nodes_own_machine_still_runs_as_its_admin(node):
    settings = json.loads((node.data / M.FILE_NAME).read_text(encoding="utf-8"))
    (node.data / M.FILE_NAME).write_text(json.dumps({**settings, "local_user_id": "boss"}), encoding="utf-8")

    assert json.loads(S.call_tool(node.node, "run-select", SELECT_ON("SQL-A")))["success"] is True


def test_two_users_at_once_keep_their_own_rights(node):
    pytest.importorskip("mcp.server")
    from dbabrain.mcp.relay import LocalMcp

    node.ran.hold = 0.3
    local = LocalMcp(node.node)

    def frame(rid: str, server_id: str) -> dict:
        return {"id": rid, "body": json.dumps({"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": {
            "name": "run-select", "arguments": SELECT_ON(server_id)}})}

    async def as_user(who: str, server_id: str) -> dict:
        token = S.PASS.set(a_pass(who))  # in this frame's own task, as the relay does
        try:
            reply = await local.answer(frame(who, server_id))
        finally:
            S.PASS.reset(token)
        return json.loads(json.loads(reply["body"])["result"]["content"][0]["text"])

    async def both():
        async with local.running():
            return await asyncio.gather(as_user("ana", "SQL-A"), as_user("cmd", "SQL-A"), as_user("boss", "PG-A"))

    ana, cmd, boss = asyncio.run(both())

    assert ana["success"] is True and boss["success"] is True
    assert cmd["refused"] == "refused_grant" and cmd["error"].startswith("cmd: ")
    by_user = {row["user_id"]: (row["verdict"], json.loads(row["server_ids"])) for row in node.rows()}
    assert by_user == {"ana": ("allowed", ["SQL-A"]), "cmd": ("refused_grant", ["SQL-A"]),
                       "boss": ("allowed", ["PG-A"])}


def test_a_local_call_with_no_local_user_id_is_refused_naming_the_field(tmp_path, monkeypatch):
    # Until 2.3 a local caller was the machine's owner and ran unrecorded (job_runs only).
    bare = Node(tmp_path / "bare", monkeypatch)
    bare.seed()

    answer = json.loads(S.call_tool(bare.node, "run-cmd", {"request": {"server_id": "WIN-HOST",
                                                                       "command": "hostname"}}))

    assert answer["refused"] == S.REFUSED_LOCAL_USER and "local_user_id null" in answer["error"]
    assert bare.ran.commands == [] and bare.logged[-1]["verdict"] == S.REFUSED_LOCAL_USER


def test_a_local_call_runs_as_local_user_id_and_is_stored_as_a_relayed_one(tmp_path, monkeypatch):
    named = Node(tmp_path / "named", monkeypatch, local_user_id="boss")
    named.seed()

    assert json.loads(S.call_tool(named.node, "run-cmd", {"request": {"server_id": "WIN-HOST",
                                                                      "command": "hostname"}}))["success"] is True
    row = named.rows()[-1]
    assert (row["user_id"], row["via"], row["key_id"], row["status"], row["verdict"]) == (
        "boss", "local", None, "done", "allowed")


@pytest.mark.parametrize("local_user_id, seeded", [("ana", True), ("nobody", True), ("boss", False)],
                         ids=["a user below admin", "no such user", "a user tied to no email"])
def test_a_local_user_id_that_is_no_active_tied_admin_is_refused(tmp_path, monkeypatch, local_user_id, seeded):
    made = Node(tmp_path / "n", monkeypatch, local_user_id=local_user_id)
    if seeded:
        made.seed(user("ana", 50, grants=[grant(["run-select"], server_id=["SQL-A"])]))
    else:
        R.user_upsert(made.store, user("boss", 100), by="test")

    answer = json.loads(S.call_tool(made.node, "run-select", SELECT_ON("SQL-A")))

    assert answer["success"] is False and made.ran.commands == []
    assert answer.get("refused") in (S.REFUSED_LOCAL_USER, S.REFUSED_NOT_STORED, "refused_users_file"), answer


def test_a_key_whose_term_dbabrain_dev_has_not_stated_is_refused(tmp_path, monkeypatch):
    # 2.3: until dbabrain.dev's accounts-ok states the account's term, no key is accepted on the node's word alone.
    made = Node(tmp_path / "n", monkeypatch)
    made.seed(user("ana", 50, grants=[grant(["run-select"], server_id=["SQL-A"])]))
    made.node.users().effective.clear()

    answer = relayed(made, "ana", "run-select", SELECT_ON("SQL-A"))

    assert answer["refused"] == R.KEY_TERM_NOT_HELD and made.ran.commands == []


def test_a_result_that_cannot_be_recorded_is_answered_as_that_failure(node, monkeypatch):
    def lost(*_a, **_k):
        raise RuntimeError("the store went away")

    monkeypatch.setattr(R, "request_finished", lost)

    answer = relayed(node, "ana", "run-select", SELECT_ON("SQL-A"))

    assert answer["success"] is False and answer["not_recorded"] is True and answer["ran"] is True
    assert "rows" not in json.dumps(answer), "an answer is never sent unrecorded"


# --------------------------------------------------------------------------- #
# UC-441 at the server: stored first, or nothing runs; the key and the app
# --------------------------------------------------------------------------- #
def test_a_request_that_cannot_be_stored_does_not_run(node, monkeypatch):
    def full(*_a, **_k):
        raise R.McpRequestNotStored("database or disk is full")

    monkeypatch.setattr(R, "request_received", full)
    answer = relayed(node, "boss", "run-select", SELECT_ON("SQL-A"))

    assert answer["refused"] == "refused_not_stored" and node.ran.commands == []
    assert "disk" not in answer["error"], "the store's trouble is the admin's to read, not the caller's"


def test_a_call_from_an_app_not_allowed_is_refused(node):
    answer = relayed(node, "ana", "run-select", SELECT_ON("SQL-A"), client_name="Another App")

    assert answer["refused"] == "refused_app" and node.ran.commands == []
    assert [(row["verdict"], row["oauth_client_name"]) for row in node.rows()] == [("refused_app", "Another App")]


def test_an_app_of_the_same_name_under_another_client_id_is_refused_and_kept_apart(node):
    """ORD 568: an app names itself, so its name proves nothing; the tie keeps the client_ids its user may call
    from. The first app is listed by the node, another client_id under the same name is refused before any tool."""
    first = relayed(node, "ana", "run-select", SELECT_ON("SQL-A"))
    assert "refused" not in first

    answer = relayed(node, "ana", "run-select", SELECT_ON("SQL-A"), client_id="client-of-a-look-alike",
                     key_id="key-look-alike")

    assert answer["refused"] == "refused_key_client_not_allowed"
    assert "client-allow" in answer.get("detail", json.dumps(answer))
    kept = node.rows("mcp_unknown_account_frames")
    assert [row["verdict"] for row in kept] == ["refused_key_client_not_allowed"]
    assert len(node.ran.commands) == 1, "only the first app's call ran"


def node_settings(node: Node, **fields) -> None:
    """The node's own mcp_tools.json with ``fields`` stated otherwise."""
    path = node.data / M.FILE_NAME
    settings = json.loads(path.read_text(encoding="utf-8"))
    settings.update(fields)
    path.write_text(json.dumps(settings), encoding="utf-8")


def test_a_key_whose_sign_in_sent_its_code_elsewhere_runs_nothing_and_never_becomes_the_ties(node):
    """ORD 568: dbabrain.dev signs where the key's code went; a key an app got by sending it anywhere but the node's
    redirect_hosts (claude.ai, claude.com as shipped) is refused before the key is recorded - so it cannot become the
    first app of the tie either."""
    answer = relayed(node, "ana", "run-select", SELECT_ON("SQL-A"), redirect_host="claude.ai.evil.example")

    assert answer["refused"] == "refused_redirect_host" and node.ran.commands == []
    assert node.rows() == [] and node.rows("mcp_user_keys") == [] and node.rows("mcp_user_clients") == []
    kept = node.rows("mcp_unknown_account_frames")
    assert [row["verdict"] for row in kept] == ["refused_redirect_host"]
    assert "claude.ai.evil.example" in kept[0]["verdict_detail"]


def test_a_shipped_redirect_host_is_taken_whatever_its_case_port_or_trailing_dot(node):
    for host in ("Claude.AI", "claude.com:443", "claude.ai."):
        answer = relayed(node, "ana", "run-select", SELECT_ON("SQL-A"), redirect_host=host)
        assert "refused" not in answer, host
    assert len(node.ran.commands) == 3


def test_a_pass_naming_no_redirect_host_is_refused_until_the_node_lets_older_keys_through(node):
    refused = relayed(node, "ana", "run-select", SELECT_ON("SQL-A"), redirect_host=None)
    assert refused["refused"] == "refused_redirect_host" and node.ran.commands == []

    node_settings(node, redirect_host_required=False)
    taken = relayed(node, "ana", "run-select", SELECT_ON("SQL-A"), redirect_host=None)
    assert "refused" not in taken and len(node.ran.commands) == 1
    elsewhere = relayed(node, "ana", "run-select", SELECT_ON("SQL-A"), redirect_host="evil.example")
    assert elsewhere["refused"] == "refused_redirect_host", "a host that is named is held to the list either way"


def test_claude_code_signs_in_through_localhost_and_runs_once_the_node_lists_it(node):
    assert relayed(node, "ana", "run-select", SELECT_ON("SQL-A"),
                   redirect_host="localhost")["refused"] == "refused_redirect_host"

    node_settings(node, redirect_hosts=["claude.ai", "claude.com", "localhost", "127.0.0.1"])
    assert "refused" not in relayed(node, "ana", "run-select", SELECT_ON("SQL-A"), redirect_host="localhost")


def test_a_pass_without_its_key_runs_nothing_and_is_kept_apart(node):
    answer = relayed(node, "ana", "run-select", SELECT_ON("SQL-A"), key_id=None, key_iat=None, key_exp=None)

    assert answer["refused"] == "refused_key_unknown" and node.ran.commands == []
    assert node.rows() == [] and [row["verdict"] for row in node.rows("mcp_unknown_account_frames")] == [
        "refused_key_unknown"]


def test_a_key_past_its_lifetime_is_refused_and_stored(node):
    now = int(time.time())
    answer = relayed(node, "ana", "run-select", SELECT_ON("SQL-A"), key_id="key-old", key_iat=now - 1209601,
                     key_exp=now + 60)

    assert answer["refused"] == "refused_key_too_long" and node.ran.commands == []
    assert [(row["verdict"], row["key_id"]) for row in node.rows()] == [("refused_key_too_long", "key-old")]


def test_dbabrain_devs_shorter_lifetime_holds_on_the_node(node):
    now = int(time.time())
    node.node.users().accounts_answered([{"account": "ana@example.org", "tunnel_key_seconds_stated": 1209600,
                                          "tunnel_key_seconds": 3600}])

    answer = relayed(node, "ana", "run-select", SELECT_ON("SQL-A"), key_id="key-2h", key_iat=now - 60,
                     key_exp=now + 7200)

    assert answer["refused"] == "refused_key_too_long", "a key never lives longer than either side says"


def test_a_key_issued_before_its_tie_is_refused_telling_the_person_to_connect_again(node):
    now = int(time.time())
    # The seed tied ana two days ago; this key was issued three days ago (2.6.0.3).
    answer = relayed(node, "ana", "run-select", SELECT_ON("SQL-A"), key_id="key-before", key_iat=now - 3 * 86400,
                     key_exp=now + 86400)

    assert answer["refused"] == "refused_key_before_tie" and node.ran.commands == []
    assert "connect the app again" in answer["error"]
    assert [(row["verdict"], row["key_id"]) for row in node.rows()] == [("refused_key_before_tie", "key-before")]


def test_a_call_cut_by_a_restart_is_closed_at_the_first_call(node):
    left = R.request_received(node.store, user_id="boss", account=OWNER, via="local", security_level="account",
                              tool_sent="run-cmd", request_json={})
    relayed(node, "ana", "run-select", SELECT_ON("SQL-A"))

    assert {row["request_id"]: row["status"] for row in node.rows()}[left] == "interrupted"
    assert node.node.users().interrupted_closed == 1


def test_a_secret_carried_in_a_request_is_refused_and_stored_redacted(node):
    answer = relayed(node, "boss", "run-select", {"request": {"server_id": "SQL-A", "sql_text": "select 1",
                                                              "password": "pw-123456"}})

    assert answer["refused"] == "refused_request" and node.ran.commands == []
    row = node.rows()[-1]
    assert row["verdict"] == "refused_request" and "pw-123456" not in row["request_json"]


def test_the_users_set_is_read_again_only_when_it_changed(node):
    users = node.node.users()
    first = users.snapshot()
    assert users.snapshot() is first, "one COUNT(*) per call, no rebuild"
    R.role_upsert(node.store, {"role_id": "reader", "note": "reads the store",
                               "grants": [grant(["read-store"], server_id=["0"])]}, by="test")
    assert users.snapshot() is not first
