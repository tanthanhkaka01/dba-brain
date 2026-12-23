"""What every ``tests/mcp/test_mcp_tool_*.py`` file shares: a node with one server it can reach, the tool's call, and
the checks each tool's use case asks (``use_cases/groups/20_mcp.md``, UC-445 to UC-493 - the operator, 2026-12-21,
ORD 566: *each tool has its use case, test cases that catch done, error ... and enough unit tests*).

Nothing runs for real: ``common.cli`` is replaced by a recorder that answers success, so a test sees exactly what the
MCP layer sent to which command - or that it sent nothing and refused. The checks here are shared; each tool's file
states its own requests and calls them, so a tool's behaviour is held in its own file under its own name.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from conftest import run_locally_as_an_admin, whole
from answer_samples import command_answer
from run_sql_answer import run_sql_stdout

from dbabrain.lib import mcp_schema
from dbabrain.lib import mcp_tools as M
from dbabrain.lib import shared_objects
from dbabrain.mcp import server as S

REPO = Path(__file__).resolve().parents[2]
SERVER = "LAB-SQL"
SECRETS = {"LAB_DBA": "a-stored-password", "LAB_HOST": "a-stored-host-password"}


def write_estate(data_dir: Path) -> Path:
    """One SQL Server the node reaches, with its login and its host's login - what a tool naming a server is
    completed from."""
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "db_instances.json").write_text(json.dumps({"db_instances": [
        whole("db_instance", {"server_id": SERVER, "ip": "10.0.0.6", "port": 1433, "db_type": "sqlserver",
                              "platform": "windows", "instance_name": "MSSQLSERVER", "default_credential_name": "lab_dba",
                              "active": True,
                              "cmd_access": {"method": "winrm", "host": "10.0.0.6", "port": 5985,
                                             "credential_name": "lab_host", "auth_type": "password"}}),
    ]}), encoding="utf-8")
    (data_dir / "users.json").write_text(json.dumps({
        "database_credentials": [{"server_id": SERVER, "db_type": "sqlserver", "credentials": [
            {"credential_name": "lab_dba", "username": "dba", "password_ref": "LAB_DBA", "role": "DBA"}]}],
        "remote_credentials": [{"server_id": SERVER, "host": "10.0.0.6", "credentials": [
            {"credential_name": "lab_host", "username": "administrator", "password_ref": "LAB_HOST",
             "role": "REMOTE"}]}],
    }), encoding="utf-8")
    # What the instance-metadata tools read beside the inventory: the shipped policy, as a node states it.
    shipped = REPO / "dbabrain/common/catalogue/sqlserver_instance_policy.json"
    (data_dir / shipped.name).write_text(shipped.read_text(encoding="utf-8"), encoding="utf-8")
    # The node's own store, SQLite under the root - what read-store reads.
    root = data_dir.parent
    (root / "config.json").write_text(json.dumps({"app_name": "dbabrain", "timezone": "UTC", "log_dir": "logs",
                                                  "runtime_dir": "runtime",
                                                  "store_config_file": "data/store_config.json"}), encoding="utf-8")
    # Its whole path: a relative one is read from this tree's root, where every test process shared one file, and one of
    # them read it before another had made its tables (2026-12-23: *no such table: job_runs*, one run in many).
    store = (root / "runtime" / "dbabrain.sqlite").resolve().as_posix()
    (data_dir / "store_config.json").write_text(json.dumps({"schema_version": 1, "backend": "sqlite", "sqlite": {
        "path": store, "connection_string": f"sqlite:///{store}"}}), encoding="utf-8")
    return data_dir


def make_node(data_dir: Path, *, disabled: tuple[str, ...] = ()) -> S.Node:
    catalogue = json.loads((REPO / "dbabrain/common/catalogue/emergency_operations.json").read_text(encoding="utf-8"))
    settings = dict(M.DEFAULTS)
    if disabled:
        settings["disabled_tools"] = list(disabled)
    node = S.Node(data_dir=write_estate(data_dir), config_path=data_dir.parent / "config.json", settings=M.parse_mcp_tools(settings),
                  reference=shared_objects.load(REPO / "data"), operations=M.operation_commands(catalogue))
    node._secrets = dict(SECRETS)
    run_locally_as_an_admin(node)
    if disabled:
        own = Path(node.data_dir) / M.FILE_NAME
        document = json.loads(own.read_text(encoding="utf-8"))
        document["disabled_tools"] = list(disabled)
        own.write_text(json.dumps(document), encoding="utf-8")
        node.settings = M.parse_mcp_tools(document)
    return node


class Commands(list):
    """Each (command, request) the MCP layer handed ``common.cli`` and the command took; ``refused``: the ones its
    request check refused, as the command's process does before it reads a field (R49)."""

    def __init__(self) -> None:
        super().__init__()
        self.refused: list[tuple[str, str]] = []
        #: The restore-workflow runs a restore by its entry started or waited on (run-restore, check-instance).
        self.workflows: list[list[str]] = []


def record_commands(monkeypatch) -> Commands:
    """``common.cli`` replaced: a request its reference refuses is answered as the command answers it; any other is
    recorded and answered success - nothing reaches a server."""
    from dbabrain.lib import request_check

    calls = Commands()
    monkeypatch.setattr(S, "_log", lambda node, **row: None)

    def spawn(command, request, **_kw):
        message = request_check.refusal(request_check.check(command, request))
        if message:
            calls.refused.append((command, message))
            return SimpleNamespace(stdout=json.dumps({"success": False, "operation": command, "error": message,
                                                      "error_kind": "request"}), stderr="", returncode=1), ""
        calls.append((command, request))
        # run-sql answers its whole answer: run-select's is held to its model before it is sent (2.7.0.25).
        # Every other command its least whole answer: each is held to its model before it is sent (2.7.0.27).
        stdout = (run_sql_stdout(request) if command == "run-sql" else json.dumps(command_answer(command)))
        return SimpleNamespace(stdout=stdout, stderr="", returncode=0), ""

    monkeypatch.setattr(S.common_cli, "spawn", spawn)

    # A restore by its entry is no common.cli command: the node's own restore-workflow, started or waited on.
    from dbabrain.mcp import entry_restore

    def start(argv, **_kw):
        calls.workflows.append(list(argv))
        return SimpleNamespace(pid=4242)

    def wait(argv, **_kw):
        calls.workflows.append(list(argv))
        return SimpleNamespace(returncode=0, stdout="plan: full + 3 logs onto the target\n", stderr="")

    real = entry_restore.run
    monkeypatch.setattr(entry_restore, "run", lambda *a, **k: real(*a, **{**k, "start": start, "wait": wait}))
    return calls


def call(node: S.Node, tool: str, request: dict[str, Any]) -> dict[str, Any]:
    spec = node.settings.tools[tool]
    arguments = dict(request) if spec.kind == "store" else {"request": request}
    return json.loads(S.call_tool(node, tool, arguments))


#: What the confirmation gate reads, and the rehearsal before it: an operation that only reads offers none of them -
#: its own entry does not take them (2.7.0.27; a list in lib.mcp_tools until then).
GATE_FIELDS = frozenset({"confirm", "confirm_target", "reason", "dry_run", "assume_yes", "authorized_by"})


def schema_of(tool: str) -> dict[str, Any]:
    """The tool's request as a client is sent it."""
    reference = shared_objects.load(REPO / "data")
    listed = {item["name"]: item for item in S.mcp_calls.offered_tools(
        M.parse_mcp_tools(dict(M.DEFAULTS)), M.command_entries(reference), set())}
    return listed[tool]


# --------------------------------------------------------------------------- #
# The checks each tool's use case asks
# --------------------------------------------------------------------------- #
def _sent(tool: str, value: str, request: dict[str, Any]) -> dict[str, Any]:
    spec = M.TOOLS[tool]
    return {spec.field: value, **request} if spec.field else dict(request)


def _command(tool: str, value: str) -> str:
    command = M.TOOLS[tool].operations[value].command
    return "run-sql" if command == M.SQL_WRITE_TOOL else command


def operation_schema(tool: str, value: str) -> dict[str, Any]:
    """One operation's own request, as the server checks it per call: its own model's schema (2.7.0.38)."""
    return mcp_schema.request_model(tool, (value,), choosing=False).model_json_schema()


def runs_each_operation(node: S.Node, commands: Commands, tool: str, requests: dict[str, dict[str, Any]]) -> None:
    """Every operation runs its own command, once, with the fields it states itself - and answers success."""
    assert set(requests) == set(M.TOOLS[tool].operations), "a request for every operation"
    for value, request in requests.items():
        before, workflows = len(commands), len(commands.workflows)
        answer = call(node, tool, _sent(tool, value, request))
        command = _command(tool, value)
        if M.TOOLS[tool].kind == "store":
            # The server's own read of the store: no command, no failure - rows or tables.
            assert "error" not in answer and answer.get("success") is not False, (value, answer)
            assert len(commands) == before, value
            continue
        assert answer.get("success") is True, (value, answer)
        if command in M.ENTRY_COMMANDS:
            assert len(commands.workflows) == workflows + 1 and len(commands) == before, value
            assert "restore-workflow" in commands.workflows[-1], value
            continue
        assert [name for name, _r in commands[before:]] == [command], value
        ran = commands[-1][1]
        for name, wanted in M.TOOLS[tool].operations[value].sets:
            assert ran.get(name) == wanted, (value, name)


def refuses_a_missing_required_field(node: S.Node, commands: Commands, tool: str,
                                     requests: dict[str, dict[str, Any]]) -> None:
    """A required field left out: refused, the field named, nothing run."""
    tried = 0
    for value, request in requests.items():
        for name in operation_schema(tool, value).get("required") or []:
            if name not in request:
                continue
            tried += 1
            before = len(commands)
            answer = call(node, tool, _sent(tool, value, {k: v for k, v in request.items() if k != name}))
            assert answer.get("success") is False and name in str(answer.get("error")), (value, name, answer)
            assert len(commands) == before, (value, name)
    assert tried, "no operation of this tool requires a field"


def refuses_an_unknown_field(node: S.Node, commands: Commands, tool: str, requests: dict[str, dict[str, Any]]) -> None:
    for value, request in requests.items():
        answer = call(node, tool, _sent(tool, value, {**request, "no_such_field": 1}))
        assert answer.get("success") is False and "no_such_field" in str(answer.get("error")), (value, answer)
    assert commands == []


def refuses_an_operation_it_does_not_have(node: S.Node, commands: Commands, tool: str) -> None:
    spec = M.TOOLS[tool]
    answer = call(node, tool, {spec.field: "no-such-operation"})
    assert answer.get("success") is False and spec.field in str(answer.get("error")), answer
    answer = call(node, tool, {})
    assert answer.get("success") is False and spec.field in str(answer.get("error")), answer
    assert commands == []


def refuses_a_field_of_another_operation(node: S.Node, commands: Commands, tool: str,
                                         requests: dict[str, dict[str, Any]]) -> None:
    """A field only another operation takes is refused - never passed to a command that would ignore it."""
    own = {value: set(operation_schema(tool, value)["properties"]) for value in requests}
    tried = 0
    for value, request in requests.items():
        foreign = sorted(set().union(*(names for other, names in own.items() if other != value)) - own[value])
        if not foreign:
            continue
        tried += 1
        answer = call(node, tool, _sent(tool, value, {**request, foreign[0]: "x"}))
        assert answer.get("success") is False and "another operation" in str(answer.get("error")), (value, answer)
    assert tried, "no operation of this tool has a field another lacks"
    assert commands == []


def refuses_an_unknown_server(node: S.Node, commands: Commands, tool: str, requests: dict[str, dict[str, Any]]) -> None:
    """A server_id the inventory does not hold: refused, pointing at list-targets - never a guess."""
    for value, request in requests.items():
        answer = call(node, tool, _sent(tool, value, {**request, "server_id": "NOWHERE"}))
        assert answer.get("success") is False and "list-targets" in str(answer.get("error")), (value, answer)
    assert commands == []


def answers_without_a_certificate(node: S.Node, commands: Commands, tool: str,
                                  requests: dict[str, dict[str, Any]]) -> None:
    """A tool that only reads answers on a node with no registration certificate."""
    for value, request in requests.items():
        answer = call(node, tool, _sent(tool, value, request))
        assert answer.get("success") is not False and not answer.get("error"), (value, answer)
    ran = [value for value in requests if M.TOOLS[tool].kind == "command"]
    assert len(commands) + len(commands.workflows) == len(ran)


def refused_without_a_certificate(node: S.Node, commands: Commands, tool: str,
                                  requests: dict[str, dict[str, Any]]) -> None:
    """A tool that changes something is refused on a node with no registration certificate, saying how to get one."""
    for value, request in requests.items():
        answer = call(node, tool, _sent(tool, value, request))
        assert answer.get("success") is False, (value, answer)
        assert "registration certificate" in str(answer.get("error")) and "dbabrain mcp register" in str(answer.get("error"))
    assert commands == []


def switched_off(tool: str) -> tuple[str, ...]:
    """What a node writes in ``disabled_tools`` to switch the whole tool off: its name and each operation's command.
    A tool named as one of its commands (``send-file``, ``read-file`` ...) switches that command alone by its name,
    as the name meant before the tools were grouped (``lib.mcp_tools._whole_name``)."""
    return (tool, *dict.fromkeys(operation.command for operation in M.TOOLS[tool].operations.values()))


def refused_when_switched_off(tmp_path: Path, monkeypatch, tool: str, requests: dict[str, dict[str, Any]]) -> None:
    node = make_node(tmp_path / "off", disabled=switched_off(tool))
    commands = record_commands(monkeypatch)
    for value, request in requests.items():
        answer = json.loads(S.call_tool(node, tool, {"request": _sent(tool, value, request)}
                                        if M.TOOLS[tool].kind != "store" else _sent(tool, value, request)))
        assert answer.get("success") is False, (value, answer)
    assert commands == []
    assert tool not in {item["name"] for item in S.tool_list(node)}


# --------------------------------------------------------------------------- #
# What a tool says - its description and its fields (read from the catalogue a client is sent)
# --------------------------------------------------------------------------- #
_DOCUMENT: dict[str, Any] = {}


def catalogue_tool(tool: str) -> dict[str, Any]:
    if not _DOCUMENT:
        _DOCUMENT.update({item["name"]: item for item in S.catalogue_document()["tools"]})
    return _DOCUMENT[tool]


def fields_of(item: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    request = (item["input_schema"].get("properties") or {}).get("request")
    return list(((request or item["input_schema"]).get("properties") or {}).items())


#: A verb of the tools' names: a ``<verb>-<object>`` word in a text is read as the name of something to call.
_VERBS = ("list|read|check|run|manage|copy|fetch|send|delete|kill|shrink|apply|pack|encrypt|load|request|create|export|"
          "import|build|prune|probe|restore|backup|host|smb|metric|instance|credential|secret|key|start|disable")
_NAME_LIKE = re.compile(rf"(?<![\w./`-])(?:{_VERBS})-[a-z]+(?:-[a-z]+)*(?![\w-])")
#: English compounds, and values an agent sends, that look like names and are not.
_PLAIN_WORDS = frozenset({"read-only", "read-write", "run-time", "key-value"})
_CODE_MARKS = re.compile(r"\bcommon\.cli\b|\b[a-z_]+/[a-z_]+\.py\b|\bR\d{2}\b|\bG\d+\.\d+\b|\bORD \d+")
_RETIRED_WORDS = re.compile(r"former name|\bremoved in \d|\brefused since \d", re.IGNORECASE)


def says_plainly(tool: str) -> None:
    """Its description and every field: nothing cut, no bare ``|`` between meanings, no name an agent cannot call,
    no mark of the code behind it, no field kept only to be refused or under an old name."""
    pytest.importorskip("mcp.server")   # read off the server as a client gets it: the core install has no SDK
    assert plain_problems(tool) == []


def plain_problems(tool: str) -> list[str]:
    item = catalogue_tool(tool)
    callable_names = set(M.TOOLS) | {value for spec in M.TOOLS.values() for value in spec.operations if value}
    texts = [("the tool", item["description"])] + [(name, str(prop.get("description") or ""))
                                                   for name, prop in fields_of(item)]
    problems = []
    for where, text in texts:
        if text.rstrip().endswith(("...", "\u2026")):
            problems.append(f"{where}: cut")
        bare = re.sub(r"`?dbabrain [^`;]*`?", "", text)
        for word in sorted(set(_NAME_LIKE.findall(bare)) - callable_names - _PLAIN_WORDS):
            problems.append(f"{where}: names {word}")
        for mark in _CODE_MARKS.findall(text):
            problems.append(f"{where}: {mark}")
        if where != "the tool" and _RETIRED_WORDS.search(text):
            problems.append(f"{where}: a retired field or an old name")
    problems += unlabelled_meanings(tool)
    for op in item["operations"]:
        offered = set((op.get("request_schema") or {}).get("properties") or {})
        if op["read_only"] and offered & GATE_FIELDS:
            problems.append(f"{op['value'] or tool}: only reads, and offers {sorted(offered & GATE_FIELDS)}")
    return problems


def unlabelled_meanings(tool: str) -> list[str]:
    """A field several operations take with different meanings: each meaning on its own line, led by its operations."""
    spec = M.TOOLS[tool]
    if not spec.field or spec.kind != "command":
        return []
    found = []
    merged = dict(fields_of(catalogue_tool(tool)))
    meanings: dict[str, dict[str, list[str]]] = {}
    for value in spec.operations:
        for name, prop in operation_schema(tool, value)["properties"].items():
            if prop.get("description"):
                meanings.setdefault(name, {}).setdefault(str(prop["description"]), []).append(value)
    for name, by_text in meanings.items():
        if len(by_text) < 2:
            continue
        text = str(merged.get(name, {}).get("description") or "")
        for meaning, owners in by_text.items():
            if f"{', '.join(owners)}: {meaning}" not in text.split("\n"):
                found.append(f"{name}: the meaning of {', '.join(owners)} not on its own line, led by them")
    return found


def held_to_models(tool: str, values: list[str]) -> None:
    """Each operation's command has a strict request model (checked before the command reads a field) and a strict
    answer model (a successful answer is held to it before it is printed)."""
    from dbabrain.lib import models

    for value in values:
        command = _command(tool, value)
        assert models.COMMAND_REQUESTS.get(command), (value, command, "no request model")
        assert models.COMMAND_ANSWERS.get(command), (value, command, "no answer model")
        for name in (models.COMMAND_REQUESTS[command], models.COMMAND_ANSWERS[command]):
            config = models.MODELS[name].model_config
            assert config.get("strict") is True and config.get("extra") == "forbid", (command, name)


def a_broken_answer_fails(tool: str, values: list[str]) -> None:
    """A successful answer whose data carries a key its model does not declare is the command's failure."""
    from dbabrain.lib import errors, response

    for value in values:
        command = _command(tool, value)
        held = response.held_to_its_answer({"success": True, "operation": command,
                                            "data": {"a_key_no_answer_declares": 1}})
        assert held.get("success") is False and held.get("error_kind") == errors.KIND_INTERNAL, (value, held)
        assert "does not match" in str(held.get("error")), (value, held)
