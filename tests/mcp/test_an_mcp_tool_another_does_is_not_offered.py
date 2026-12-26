"""Over MCP, one object is one tool, each tool is named ``<verb>-<object>``, and each says what it does and which
sibling to take instead.

Glama's review of 1.1.0 named ``delete-verified-file`` / ``delete-verified-files`` and ``key-request`` / ``key-renew`` as
tools an agent could not choose between; its review of 1.2.0 (C 2.5/5) named the families an agent picks wrongly in -
file transfer, deletion, SQL execution, *numerous backup/restore variants*. 1.3.0 grouped five tools that shared one
request (1.439).

ORD 516 (the operator, 2026-12-08), reading the 94 tools one by one: *merge the MCP tools that do the same thing, and
the add / remove / ... operations on one object*, named the way Glama's TDQS asks - and no new tool. So 94 tools are
49 (``lib.mcp_tools.TOOLS``, the table ``audits/20261208_mcp_tools_by_object_table.md``), and what grouping must not
change is held here, one guard per job:

* every common.cli command is an operation of exactly one tool, or not offered for a reason named in one place;
* a tool never mixes a read with a write - its hint is one;
* each operation runs its own command with the fields it states, so its own gate and confirm price stay its own;
* a call by an old name runs nothing and answers the new tool and value;
* a node that switched a name off keeps exactly that operation off - and the rest of the tool on (D12);
* a field only another operation takes is refused, not passed to a command that would ignore it (D16).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from conftest import run_locally_as_an_admin

from answer_samples import command_answer

from dbabrain.lib import mcp_tools as M
from dbabrain.lib import shared_objects
from dbabrain.lib.data_sources import request_fill
from dbabrain.lib.mcp_tool_text import SQL_WRITE_TEXT, TOOL_TEXT

ROOT = Path(__file__).resolve().parents[2]

#: Table A of the ORD 516 table: each tool before 2026-12-08, and the tool and value it is now.
OLD_TO_NEW = {
    "app-command-set": ("manage-app-command", "set"), "backup-database": ("run-backup", "start"),
    "backup-stop": ("run-backup", "stop"), "check-identifiers": ("check-config", "identifiers"),
    "check-secret": ("check-config", "secrets"), "check-secret-literals": ("check-config", "secret-literals"),
    "create-db-docker": ("manage-lab-database", "create"),
    "credential-remove": ("manage-credential", "remove"), "db-activity": ("read-instance", "requests"),
    "db-status": ("read-instance", "status"), "delete-empty-folders": ("delete-files", "empty-folders"),
    "delete-file": ("delete-files", "stray-file"), "delete-verified-files": ("delete-files", "verified"),
    "describe-object": ("read-config-reference", ""), "disable-job": ("manage-job", "disable"),
    "encrypt-secret": ("manage-config", "encrypt-secrets"), "entry-remove": ("manage-config", "remove-entry"),
    "export-data": ("export-config", ""), "file-checksum": ("read-file", "sha256"),
    "finish-staging": ("manage-staging", "finish"), "guide": ("read-guide", ""), "host-facts": ("read-host", "facts"),
    "host-restart": ("manage-host", "restart-host"), "host-service": ("manage-host", "stop-service"),
    "import-data": ("import-config", ""), "init": ("create-tool-root", ""),
    "instance-active": ("manage-instance", "set-active"), "instance-add": ("manage-instance", "add"),
    "instance-remove": ("manage-instance", "remove"), "inventory-summary": ("build-inventory-summary", ""),
    "key-request": ("request-key", ""), "key-status": ("read-node", "key"), "kill-spid": ("kill-session", ""),
    "lift-example": ("manage-config", "lift-example"), "list-backup-files": ("list-files", "backup-sets"),
    "metric-env": ("manage-metric", "set-env"),
    "metric-severity": ("manage-metric", "set-severity"), "metric-toggle": ("manage-metric", "switch"),
    "move-db-docker": ("manage-lab-database", "move"), "object-source": ("read-object", "source"),
    "prepare-staging": ("manage-staging", "prepare"),
    "probe-host": ("read-host", "ports"), "push-file": ("send-file", "archive"),
    "query-plan": ("read-query-plan", ""), "relay-file": ("copy-files", "relay"),
    "remote-credential-add": ("manage-credential", "add-host-login"),
    "report-server-remove": ("manage-instance", "remove-from-report"), "restore": ("run-restore", "entry"),
    # 2.2 (1.593): the steps are one restore by its entry.
    "restore-key": ("run-restore", "entry"), "restore-metadata": ("run-restore", "entry"),
    "rotate-password": ("manage-credential", "rotate-password"), "run-sqlcmd": ("run-sql-script", ""), "run-sql": ("run-select", ""),
    "seal-ssh-key": ("manage-credential", "seal-ssh-key"), "self-status": ("read-node", "status"),
    "smb-credential": ("manage-credential", "add-share-login"), "smb-delete": ("delete-files", "share-file"),
    "smb-list": ("list-files", "share-folder"),
    "sql-command-add": ("manage-sql-task", "add-command"), "sql-target-add": ("manage-sql-task", "add-target"),
    "sqlserver-apply-cu": ("apply-patch", ""), "sqlserver-export-instance": ("copy-instance-metadata", "export"),
    "sqlserver-cu-check": ("check-instance", "patch-precheck"),
    "sqlserver-replay-instance": ("copy-instance-metadata", "replay"),
    "sqlserver-verify-instance": ("check-instance", "metadata"),
    "standardize-field-names": ("manage-config", "standardize-names"), "start-job": ("manage-job", "start"),
    "table-info": ("read-object", "table"), "trace-session": ("read-instance", "transactions"),
    "upgrade-config": ("manage-config", "upgrade"), "verify-restore": ("check-instance", "restore"),
    "store-schema": ("read-store", "schema"), "store-query": ("read-store", "query"),
}
#: The verbs a tool's name starts with, one meaning each (the table's section 2).
VERBS = ("list", "read", "check", "run", "manage", "copy", "send", "delete", "kill", "shrink", "apply", "encrypt",
         "request", "create", "export", "import", "build")


def _catalogue():
    return json.loads((ROOT / "dbabrain/common/catalogue/emergency_operations.json").read_text(encoding="utf-8"))


def _node(tmp_path, **settings):
    from dbabrain.mcp import server as S

    node = S.Node(data_dir=tmp_path, config_path=None, settings=M.parse_mcp_tools({**M.DEFAULTS, **settings}),
                  reference=shared_objects.load(), operations=M.operation_commands(_catalogue()))
    run_locally_as_an_admin(node)
    return S, node


@pytest.fixture
def ran(monkeypatch):
    from dbabrain.mcp import server as S

    calls: list[tuple[str, dict]] = []

    def spawn(command, request, **_k):
        calls.append((command, request))
        return type("R", (), {"stdout": json.dumps(command_answer(command)), "stderr": "",
                              "returncode": 0})(), ""
    monkeypatch.setattr(S.common_cli, "spawn", spawn)
    monkeypatch.setattr(S, "_log", lambda node, **row: None)
    monkeypatch.setattr(request_fill, "fill_request", lambda _c, request, **_k: request)
    return calls


def _names(S, node):
    return {tool["name"] for tool in S.tool_list(node)}


def _allowed(monkeypatch, node):
    monkeypatch.setattr(node, "key_decision", lambda: type("D", (), {"allowed": True})())


# --------------------------------------------------------------------------- #
# Every command has one place
# --------------------------------------------------------------------------- #
def test_every_command_is_one_operation_of_one_tool_or_not_offered_for_a_named_reason():
    """A new common.cli command is not a new MCP tool by itself (the operator, 2026-12-08: *MCP should not have too
    many tools*): it is an operation someone placed, or a command named here as not offered, and why."""
    reference = shared_objects.load()
    entries = M.command_entries(reference)
    refused = {str(c) for item in reference if item.get("object") == M.REFUSED_OUTPUT for c in item.get("commands") or []}
    placed = [operation.command for spec in M.TOOLS.values() for operation in spec.operations.values()]
    secret_only = {command for command, entry in entries.items()
                   if M.takes_a_secret_only(command, entry, filled=request_fill.FILLS.get(command, ()))}
    not_offered = (set(M.COVERED_TOOLS) | M.TERMINAL_TOOLS | M.NODE_ONLY_TOOLS | M.OFF_MCP_TOOLS | M.ENTRY_ONLY_OVER_MCP
                   | secret_only)

    assert set(entries) - set(placed) - not_offered == set()
    assert not (set(placed) - {M.SQL_WRITE_TOOL, *M.STORE_TOOLS}) - set(entries), "an operation names no command"
    assert not set(placed) & refused
    # host-service is three operations of manage-host (start, stop, restart) and db-activity six views; nothing else
    # is placed twice.
    twice = {command for command in placed if placed.count(command) > 1}
    assert twice == {"host-service", "db-activity"}


def test_every_tool_is_named_verb_then_object_in_kebab_case():
    for name in M.TOOLS:
        assert re.fullmatch(r"[a-z]+(-[a-z0-9]+)+", name), name
        assert name.split("-", 1)[0] in VERBS, name


def test_the_old_tools_are_the_new_ones_and_none_is_lost():
    """All 94 tools of 2026-12-08 have a place, or left MCP by the operator's word: due-check (*superfluous*), and in
    2.7.0.59 the seven commands of four tools nobody had called (*these tools have no meaning*)."""
    kept = {"check-config", "copy-files", "copy-schema", "encrypt-file", "list-files", "list-objects",
            "list-targets", "read-file", "run-cmd", "run-sql-write", "send-file", "shrink-log",
            "build-showcase"}
    assert kept <= set(M.TOOLS) and not kept & set(OLD_TO_NEW)
    assert len(OLD_TO_NEW) + len(kept) + len(M.OFF_MCP_TOOLS) == 94
    for old, (tool, value) in OLD_TO_NEW.items():
        assert value in M.TOOLS[tool].operations, (old, tool, value)
    assert len(M.TOOLS) == 45


def test_a_tool_that_left_mcp_is_answered_with_the_command_that_does_it_at_the_node(tmp_path, ran):
    S, node = _node(tmp_path)
    for name, command in {**{name: name for name in M.OFF_MCP_TOOLS}, **M.OFF_MCP_NAMES}.items():
        answer = json.loads(S.call_tool(node, name, {"request": {"server_id": "S"}}))
        assert answer["success"] is False and f"(dbabrain common {command})" in answer["error"], name
        assert name not in _names(S, node)
    assert ran == []


# --------------------------------------------------------------------------- #
# One hint per tool, and each operation's own gate
# --------------------------------------------------------------------------- #
def test_a_tool_never_mixes_a_read_with_a_write():
    operations = M.operation_commands(_catalogue())
    for name, spec in M.TOOLS.items():
        hints = {M.operation_read_only(operation, operations) for operation in spec.operations.values()}
        assert len(hints) == 1, name


def test_a_tools_hints_come_from_its_commands_never_from_its_name(tmp_path):
    """F10: hints were read from the command's name; a renamed tool reads them from what it runs."""
    S, node = _node(tmp_path)
    for tool in S.tool_list(node):
        spec = M.TOOLS[tool["name"]]
        assert tool["read_only"] == all(M.operation_read_only(op, node.operations) for op in spec.operations.values())
    tools = {tool["name"]: tool for tool in S.tool_list(node)}
    assert tools["read-guide"]["read_only"] and not tools["read-guide"]["needs_key"]
    assert tools["delete-files"]["destructive"] and tools["kill-session"]["destructive"]


@pytest.mark.parametrize("tool,request_,command,stated", [
    ("manage-host", {"operation": "stop-service", "server_id": "H"}, "host-service", {"action": "stop"}),
    ("manage-host", {"operation": "start-service", "server_id": "H"}, "host-service", {"action": "start"}),
    ("manage-host", {"operation": "restart-host", "server_id": "H"}, "host-restart", {}),
    ("manage-job", {"operation": "disable", "server_id": "S", "job_name": "j"}, "disable-job", {}),
    ("read-instance", {"view": "top-queries", "server_id": "S"}, "db-activity", {"view": "top_queries"}),
    ("read-instance", {"view": "status", "server_id": "S"}, "db-status", {}),
    ("list-objects", {"view": "schemas", "server_id": "S"}, "list-schemas", {}),
    ("check-config", {"check": "references"}, "check-references", {}),
    ("check-instance", {"check": "patch-build", "server_id": "S"}, "sqlserver-verify-build", {}),
    ("list-files", {"view": "prune-plan", "db_type": "sqlserver", "path": "/b"}, "prune-backup-files", {}),
    ("delete-files", {"operation": "empty-folders", "folders": [{"path": "/x/y", "must_be_under": "/x"}], "dry_run": True, "timeout_seconds": 60},
     "delete-empty-folders", {}),
    ("kill-session", {"server_id": "S", "session_id": 77}, "kill-spid", {}),
])
def test_an_operation_runs_its_own_command_with_the_fields_it_states(tmp_path, ran, monkeypatch, tool, request_,
                                                                       command, stated):
    """Its command keeps its own gate: ``host-service (stop)`` is still priced at two answers, ``(start)`` at one."""
    S, node = _node(tmp_path)
    _allowed(monkeypatch, node)

    S.call_tool(node, tool, {"request": request_})

    field = M.TOOLS[tool].field
    assert [c for c, _ in ran] == [command]
    sent = ran[0][1]
    assert all(sent[key] == value for key, value in stated.items())
    assert field not in sent or field in stated


def test_a_tool_without_its_choice_is_refused_before_anything_runs(tmp_path, ran):
    S, node = _node(tmp_path)
    answer = json.loads(S.call_tool(node, "list-objects", {"request": {"view": "tables", "server_id": "SRV"}}))
    assert answer["success"] is False and "databases, schemas, jobs" in answer["error"]
    assert ran == []


def test_a_field_by_its_old_name_is_answered_with_the_new_one(tmp_path, ran):
    S, node = _node(tmp_path)
    answer = json.loads(S.call_tool(node, "list-objects", {"request": {"kind": "jobs", "server_id": "SRV"}}))
    assert answer["success"] is False and "takes `view`" in answer["error"] and "`kind` is its old name" in answer["error"]
    assert ran == []


def test_a_field_only_another_operation_takes_is_refused(tmp_path, ran, monkeypatch):
    S, node = _node(tmp_path)
    _allowed(monkeypatch, node)
    answer = json.loads(S.call_tool(node, "delete-files", {"request": {"operation": "stray-file", "folders": ["/x"],
                                                                       "must_be_under": "/x"}}))
    assert answer["success"] is False and "folders: not a field of delete-files operation 'stray-file'" in answer["error"]
    assert ran == []


@pytest.mark.parametrize("file", ["db_instances.json", "data/users.json", "C:\\node\\data\\DB_INSTANCES.json"])
def test_the_generic_remover_leaves_an_instance_and_a_login_to_their_own_tools(tmp_path, ran, monkeypatch, file):
    """D2: `entry-remove` and `instance-remove` removed the same record two ways, and only the second cleared what
    pointed at it - TDQS flags a tool another one shadows."""
    S, node = _node(tmp_path)
    _allowed(monkeypatch, node)
    answer = json.loads(S.call_tool(node, "manage-config", {"request": {"operation": "remove-entry", "file": file,
                                                                        "match": {"server_id": "X"}}}))
    assert answer["success"] is False and "it also clears what points at the record" in answer["error"] and ran == []
    S.call_tool(node, "manage-config", {"request": {"operation": "remove-entry", "file": "telegram_groups.json",
                                                    "match": {"name": "x"}}})
    assert [command for command, _r in ran] == ["entry-remove"]


def test_a_field_an_operation_states_itself_is_not_taken_from_the_request(tmp_path, ran, monkeypatch):
    S, node = _node(tmp_path)
    _allowed(monkeypatch, node)
    answer = json.loads(S.call_tool(node, "manage-host", {"request": {"operation": "start-service", "action": "stop",
                                                                      "server_id": "H"}}))
    assert answer["success"] is False and "states `action` itself" in answer["error"] and ran == []


# --------------------------------------------------------------------------- #
# Old names
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("old", sorted(set(OLD_TO_NEW) - set(M.TOOLS)))
def test_a_call_by_an_old_name_runs_nothing_and_says_the_new_tool(tmp_path, ran, old):
    S, node = _node(tmp_path)
    tool, value = OLD_TO_NEW[old]
    answer = json.loads(S.call_tool(node, old, {"request": {}}))
    assert answer["success"] is False and f"the MCP tool {tool}" in answer["error"], answer
    assert not value or repr(value) in answer["error"]
    assert ran == []


def test_a_call_to_a_command_that_is_not_a_tool_says_what_to_call(tmp_path, ran):
    S, node = _node(tmp_path)
    for covered, cover in M.COVERED_TOOLS.items():
        answer = json.loads(S.call_tool(node, covered, {"request": {}}))
        assert answer["success"] is False and cover in answer["error"] and "not an MCP tool" in answer["error"]
    for asking in M.TERMINAL_TOOLS:
        answer = json.loads(S.call_tool(node, asking, {"request": {"prompt": "go?"}}))
        assert answer["success"] is False and "terminal" in answer["error"]
    # 2.0.0: a worker's files are opened at the node, never where an MCP request says.
    for own in M.NODE_ONLY_TOOLS | M.OFF_MCP_TOOLS:
        answer = json.loads(S.call_tool(node, own, {"request": {"action": "open", "root": "/", "path": "config.json"}}))
        assert answer["success"] is False and "not an MCP tool" in answer["error"]
    assert ran == []


def test_a_command_that_is_not_a_tool_is_not_offered_even_when_nothing_is_switched_off():
    settings = M.parse_mcp_tools(dict(M.DEFAULTS))
    assert settings.disabled_tools == ()
    assert not any(settings.offers(name) for name in [*M.COVERED_TOOLS, *M.TERMINAL_TOOLS, *M.NODE_ONLY_TOOLS,
                                                      *M.OFF_MCP_TOOLS, *(set(OLD_TO_NEW) - set(M.TOOLS))])


# --------------------------------------------------------------------------- #
# Switched off: per operation (D12)
# --------------------------------------------------------------------------- #
def test_a_name_switched_off_keeps_exactly_its_operation_off(tmp_path, ran, monkeypatch):
    """This master's file switches instance-add off and leaves instance-remove on: manage-instance offers remove,
    and add answers that it is switched off."""
    S, node = _node(tmp_path, disabled_tools=["instance-add", "store_query"])
    _allowed(monkeypatch, node)
    tools = {tool["name"]: tool for tool in S.tool_list(node)}
    assert "add" not in tools["manage-instance"]["request_schema"]["properties"]["operation"]["enum"]
    assert "remove" in tools["manage-instance"]["operations"]
    assert tools["read-store"]["operations"] == ["schema"]
    answer = json.loads(S.call_tool(node, "manage-instance", {"request": {"operation": "add", "server_id": "X"}}))
    assert answer["success"] is False and "switched off" in answer["error"] and ran == []


def test_an_old_group_name_switched_off_keeps_all_it_was_off(tmp_path):
    S, node = _node(tmp_path, disabled_tools=["restore", "sqlserver-cu-check", "list-backup-files"])
    tools = {tool["name"]: tool for tool in S.tool_list(node)}
    assert "run-restore" not in tools   # 2.2: its one operation, entry, is what `restore` was
    assert tools["check-instance"]["operations"] == ["restore", "metadata", "compare-databases"]
    assert "backup-sets" not in tools["list-files"]["operations"] and "prune-plan" not in tools["list-files"]["operations"]


def test_a_tool_switched_off_by_its_own_name_is_off_whole(tmp_path):
    S, node = _node(tmp_path, disabled_tools=["manage-credential"])
    assert "manage-credential" not in _names(S, node)


def test_a_tool_named_as_one_of_its_commands_keeps_the_commands_meaning(tmp_path):
    """`send-file` in a node's file meant the command before 2026-12-08; it still does - push-file's `archive`
    stays as the node had it."""
    S, node = _node(tmp_path, disabled_tools=["send-file", "read-file"])
    tools = {tool["name"]: tool for tool in S.tool_list(node)}
    assert tools["send-file"]["operations"] == ["archive"]
    assert tools["read-file"]["operations"] == ["sha256"]


# --------------------------------------------------------------------------- #
# Listing
# --------------------------------------------------------------------------- #
def test_a_tool_of_several_operations_is_listed_with_its_choice_first_and_required(tmp_path):
    S, node = _node(tmp_path)
    tools = {tool["name"]: tool for tool in S.tool_list(node)}
    for name, spec in M.TOOLS.items():
        if not spec.field or spec.kind == "store":
            continue
        schema = tools[name]["request_schema"]
        assert list(schema["properties"])[0] == spec.field and schema["required"][0] == spec.field, name
        assert schema["properties"][spec.field]["enum"] == list(spec.operations), name


def test_an_operation_is_not_offered_another_commands_field_of_a_shared_request(tmp_path):
    """F6: table-info offered db-activity's `view`, and disable-job offered kill-spid's `spid`."""
    S, node = _node(tmp_path)
    tools = {tool["name"]: tool for tool in S.tool_list(node)}
    assert "view" in tools["read-object"]["request_schema"]["properties"]  # the choosing field, not db-activity's
    assert tools["read-object"]["request_schema"]["properties"]["view"]["enum"] == ["table", "source"]
    assert "spid" not in tools["manage-job"]["request_schema"]["properties"]
    assert "action" not in tools["manage-host"]["request_schema"]["properties"]
    assert "write" not in tools["read-guide"]["request_schema"]["properties"]


def test_the_store_is_one_tool_and_its_old_names_answer_it(tmp_path, monkeypatch):
    S, node = _node(tmp_path)
    # Every call is logged in job_runs, and a row that cannot be written answers that failure (2.3): never the
    # store config.json names here.
    monkeypatch.setattr(S, "_log", lambda node, **row: None)
    names = _names(S, node)
    assert "read-store" in names and not {"store_schema", "store_query", "store-schema", "store-query"} & names
    assert all("_" not in name for name in names), "every tool name is kebab-case"
    answer = json.loads(S.call_tool(node, "store_query", {"sql": "select 1"}))
    assert answer["success"] is False and "read-store with view 'query'" in answer["error"]


# --------------------------------------------------------------------------- #
# The same answers over the protocol, not only from call_tool
# --------------------------------------------------------------------------- #
def _over_mcp(node, name, arguments):
    """One ``tools/call`` frame through the relay's own SDK server - the path dbabrain.dev's connector takes.

    The SDK refused every name it had not registered before ``call_tool`` was reached, so a client opened before a
    node's upgrade (still listing old names) was answered ``Unknown tool`` and never which tool to call (1.4.0)."""
    import asyncio

    from dbabrain.mcp.relay import LocalMcp

    local = LocalMcp(node)
    # Asked as this machine's own client, for the words alone: the relay's process refuses a call that names no caller.
    node.frames_alone = False
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": name, "arguments": arguments}})

    async def run():
        async with local.running():
            return await local.answer({"id": "f1", "body": body})

    reply = asyncio.run(run())
    assert reply["status"] == 200, reply
    return json.loads(reply["body"])["result"]


@pytest.mark.parametrize("name, arguments, says", [
    ("store_query", {"sql": "select 1"}, "read-store with view 'query'"),
    ("list-databases", {"request": {"server_id": "X"}}, "list-objects with view 'databases'"),
    ("restore-log", {"request": {}}, "run-restore with operation 'entry'"),
    ("db-status", {"request": {}}, "read-instance with view 'status'"),
    ("delete-verified-file", {"request": {}}, "not an MCP tool"),
])
def test_an_old_or_covered_name_called_over_mcp_says_which_tool_and_runs_nothing(tmp_path, ran, name, arguments, says):
    pytest.importorskip("mcp.server")
    _S, node = _node(tmp_path)
    result = _over_mcp(node, name, arguments)
    text = result["content"][0]["text"]
    assert result["isError"] is True and says in text and "Unknown tool" not in text
    assert ran == []


def test_a_tool_switched_off_called_over_mcp_says_so(tmp_path, ran):
    pytest.importorskip("mcp.server")
    _S, node = _node(tmp_path, disabled_tools=["run-cmd"])
    text = _over_mcp(node, "run-cmd", {"request": {"server_id": "X"}})["content"][0]["text"]
    assert "switched off" in text and ran == []


def test_a_registered_tool_called_over_mcp_still_runs_its_command(tmp_path, ran):
    pytest.importorskip("mcp.server")
    _S, node = _node(tmp_path)
    result = _over_mcp(node, "list-targets", {"request": {}})
    assert result.get("isError") is not True and json.loads(result["content"][0]["text"])["success"] is True
    assert [command for command, _request in ran] == ["list-targets"]


# --------------------------------------------------------------------------- #
# What a tool says
# --------------------------------------------------------------------------- #
def test_every_offered_tool_has_its_own_text_and_no_text_is_for_a_tool_not_offered(tmp_path):
    S, node = _node(tmp_path)
    names = _names(S, node)
    assert names == set(TOOL_TEXT), (sorted(names - set(TOOL_TEXT)), sorted(set(TOOL_TEXT) - names))


def test_a_tool_of_several_operations_says_each_one_in_a_line_of_its_own():
    """The operator, 2026-12-02: a grouped tool whose text is one long sentence gets run wrong - each operation's
    effect is a line of its own, starting with its value."""
    for name, spec in M.TOOLS.items():
        if spec.field:
            lines = TOOL_TEXT[name].split("\n")
            for value in spec.operations:
                assert any(line.startswith("- ") and value in line.split(":", 1)[0] for line in lines), (name, value)


def test_a_description_opens_with_what_the_tool_does(tmp_path):
    S, node = _node(tmp_path)
    for tool in S.tool_list(node):
        first = tool["description"].split("\n", 1)[0]
        assert not first.startswith("dbabrain common.cli"), tool["name"]
        assert first[0].isupper() and first.split()[0].rstrip(",").isalpha(), (tool["name"], first[:40])
    assert SQL_WRITE_TEXT.startswith("Run one statement that changes")


@pytest.mark.parametrize("tool,siblings", [
    ("send-file", ("copy-files",)), ("copy-files", ("send-file",)),
    ("run-select", ("run-sql-write", "run-sql-script")), ("run-sql-script", ("run-select", "run-sql-write")),
    ("read-host", ("manage-host", "run-cmd")), ("list-files", ("read-file", "delete-files")),
    ("copy-instance-metadata", ("check-instance", "run-restore")), ("manage-sql-task", ("manage-config",)),
    ("manage-instance", ("manage-credential", "manage-config")), ("read-object", ("read-query-plan", "list-objects")),
    ("run-restore", ("manage-staging", "check-instance")), ("read-instance", ("kill-session",)),
])
def test_a_tool_in_a_family_names_the_sibling_to_take_instead(tool, siblings):
    """Glama, 2026-11-27: *an agent can easily pick the wrong variant for a file transfer, deletion, or SQL
    execution* - each says when the other one is the right one."""
    assert all(sibling in TOOL_TEXT[tool] for sibling in siblings), tool


def test_a_retention_plan_is_a_read():
    operations = M.operation_commands(_catalogue())
    assert M.is_read_only("prune-backup-files", operations) and not M.needs_key("prune-backup-files", operations)
    # Its name still makes every other prune-, delete- command destructive.
    assert M.is_destructive("prune-anything", set()) and M.is_destructive("delete-file", set())
