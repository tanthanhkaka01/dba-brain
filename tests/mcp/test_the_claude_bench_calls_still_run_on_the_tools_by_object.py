"""Every MCP call the Claude bench made still runs on the 49 tools by object, and reaches the same command with the
same request.

The bench (2026-12-02 / 03, 21 scenarios - 14 short SQL Server tasks, 7 history and automation tasks on an application database) was run on the
94 tools of 2.88.7-2.88.18. ORD 516 (2026-12-08) renamed and grouped them into 49, and the commands underneath stayed
as they were. The scenarios themselves need a live SQL Server and that database, so they are not rerun here;
what is held offline is the path each of their calls took: the operator, 2026-12-09, *do the 21 scenarios have tests
covering them, and how do the 49 tools differ from the tools they ran on?*

``tests/fixtures/claude_bench_mcp_calls.json`` holds each call of the last valid run per scenario (server names,
addresses and database names replaced; identical calls folded). Each is sent as an agent would send it today - the new
tool, with its ``view`` / ``check`` / ``operation`` - and must reach exactly the command the old tool was, with the
request the bench sent, nothing refused on the way. A rename that refuses a request the bench's agent wrote fails here,
by scenario. Three calls the bench saw refused before anything ran are refused today for the same reason, unless a later
fix lets them through on purpose (``LET_THROUGH``); a call whose tool left MCP (``due-check``, the operator:
*superfluous*) runs nothing and says so.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from conftest import run_locally_as_an_admin
from answer_samples import command_answer
from run_sql_answer import run_sql_stdout

from dbabrain.lib import mcp_tools as M
from dbabrain.lib import shared_objects
from dbabrain.lib.data_sources import request_fill

ROOT = Path(__file__).resolve().parents[2]
CALLS = json.loads((ROOT / "tests/fixtures/claude_bench_mcp_calls.json").read_text(encoding="utf-8"))["calls"]
SCENARIOS = {f"S{n:02d}" for n in range(1, 15)} | {"H1", "H2", "H3", "H4", "A1", "A3", "A4"}
#: A call the bench saw refused that runs today, and the fix that made it run.
LET_THROUGH = {("S08", "sql_file"): "run-sql reads a sql_file where the node offers read-file, and checks its text "
                                    "as sql_text (the bench's S08 agent wrote a script to put its report file into JSON)"}
#: A call the bench ran that is refused today on purpose, and the rule that refuses it: the field the refusal names.
REFUSED_SINCE = {("sql-target-add", "credential_name"): "2.7.0.28 (the operator, 2026-12-21: no fallback in dbabrain) - "
                 "a SQL target names its login; the bench's A1 / A3 agent left it out and the target ran with its "
                 "instance's default_credential_name"}

#: run-select's first word is SELECT since 2.7.0.33 (the operator, 2026-12-22: *no DECLARE, no WITH*): what the bench's
#: agents wrote as a WITH query or behind DECLARE lines ran then and is refused now, the refusal saying what to write.
SELECT_FIRST = "starts with SELECT"


def _catalogue():
    return json.loads((ROOT / "dbabrain/common/catalogue/emergency_operations.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def node(tmp_path_factory):
    from dbabrain.mcp import server as S

    node = S.Node(data_dir=tmp_path_factory.mktemp("node"), config_path=None, settings=M.parse_mcp_tools(M.DEFAULTS),
                  reference=shared_objects.load(), operations=M.operation_commands(_catalogue()))
    run_locally_as_an_admin(node)
    return node


@pytest.fixture
def ran(monkeypatch, node):
    """What reaches common.cli (a command) or the store (read-store), instead of running it."""
    from dbabrain.db import backend, read_only_query
    from dbabrain.mcp import server as S

    calls: list[tuple[str, dict]] = []

    def spawn(command, request, **_k):
        calls.append((command, request))
        # run-sql answers its whole answer: run-select's is held to its model before it is sent (2.7.0.25).
        # Any other its least whole answer: every answer is held to its operation's model (2.7.0.27).
        stdout = run_sql_stdout(request) if command == "run-sql" else json.dumps(command_answer(command))
        return type("R", (), {"stdout": stdout, "stderr": "", "returncode": 0})(), ""

    def store(name):
        def run(_target, *args, **kwargs):
            calls.append((name, {"args": list(args), **{k: v for k, v in kwargs.items() if k in ("table", "max_rows")}}))
            # What db.read_only_query answers: one SELECT's rows, or the tables with their columns.
            return ({"columns": ["n"], "rows": [[1]], "row_count": 1, "truncated": False} if name == "store-query"
                    else {"tables": {"job_runs": "id, job_code"}})
        return run

    monkeypatch.setattr(S.common_cli, "spawn", spawn)
    monkeypatch.setattr(S, "_log", lambda node, **row: None)
    monkeypatch.setattr(request_fill, "fill_request", lambda _c, request, **_k: request)
    # These servers are in no inventory: the engine is stated as the connection is.
    monkeypatch.setattr("dbabrain.lib.mcp_calls.engine_of", lambda _request, **_k: "sqlserver")
    monkeypatch.setattr(read_only_query, "store_query", store("store-query"))
    monkeypatch.setattr(read_only_query, "store_schema", store("store-schema"))
    monkeypatch.setattr(backend.StoreTarget, "from_config", classmethod(lambda cls, _config: None))
    monkeypatch.setattr(node, "config", lambda: {})
    monkeypatch.setattr(node, "key_decision", lambda: type("D", (), {"allowed": True})())
    return calls


def _where(old: str, request: dict) -> tuple[str, str]:
    """The tool and value an old tool name is today. A tool that kept its name (``list-objects``, ``check-config``:
    grouped already in 1.3.0) is chosen in by its request; ``db-activity`` was one tool of several views, each view a
    value of read-instance now."""
    if old in M.TOOLS and (not M.TOOLS[old].field or {M.TOOLS[old].field, M.TOOLS[old].former_field} & set(request)):
        spec = M.TOOLS[old]
        return old, str(request.get(spec.field) or request.get(spec.former_field) or "") if spec.field else ""
    found = [(tool, value) for tool, spec in M.TOOLS.items() for value, operation in spec.operations.items()
             if operation.command == old
             and (old != "db-activity" or dict(operation.sets).get("view") == request.get("view"))]
    assert len(found) == 1, (old, found)
    return found[0]


def _today(call: dict, tmp_path: Path) -> tuple[str, dict, str, dict]:
    """The call as an agent sends it today, and the command and request it must reach."""
    old, arguments = call["tool"], dict(call["arguments"])
    if old in M.STORE_TOOLS:
        view = old.removeprefix("store-")
        cap = int(M.DEFAULTS["store_query_max_rows"])
        expected = ({"args": [arguments["sql"]], "max_rows": min(int(arguments.get("max_rows") or cap), cap)}
                    if view == "query" else {"args": [], "table": arguments.get("table") or ""})
        return "read-store", {**arguments, "view": view}, old, expected
    request = dict(arguments["request"])
    tool, value = _where(old, request)
    spec = M.TOOLS[tool]
    sent = dict(request)
    if spec.former_field and spec.former_field in sent:
        # list-objects chose by `kind`; it is `view` now, the values the same.
        assert sent[spec.former_field] == value
        sent.pop(spec.former_field)
        request.pop(spec.former_field)
    if spec.field:
        sent[spec.field] = value
        request.pop(spec.field, None)
    expected = {**request, **dict(spec.operations[value].sets)}
    command = spec.operations[value].command
    if command == "query-plan":
        # The plan document is the node's to keep or drop (lib.result_format.slim_plan_envelope); never sent on.
        expected.pop("plan_xml", None)
    if command == "run-sql":
        if request.get("sql_file"):
            # The bench's report file is gone; the route is what is held - the file read and checked as sql_text.
            file = tmp_path / "slow_query.sql"
            file.write_text("SELECT TOP (10) name FROM sys.objects;", encoding="utf-8")
            sent["sql_file"] = str(file)
            request = {**{k: v for k, v in request.items() if k != "sql_file"}, "sql_text": file.read_text("utf-8")}
        try:
            expected = M.read_only_request(request, "sqlserver")
        except M.ReadOnlyRefusal:
            expected = None  # refused before it reaches run-sql: nothing is expected there
    elif command == M.SQL_WRITE_TOOL:
        command = "run-sql"
    return tool, {"request": sent}, command, expected


def test_the_fixture_holds_every_scenario_of_the_bench():
    assert {scenario for call in CALLS for scenario in call["scenarios"]} == SCENARIOS


def test_every_old_tool_the_bench_called_has_a_place_today_or_left_for_a_named_reason():
    for old in {call["tool"] for call in CALLS}:
        assert old in M.TOOLS or old in M.STORE_TOOLS or old in M.OFF_MCP_TOOLS or any(
            operation.command == old for spec in M.TOOLS.values() for operation in spec.operations.values()), old


def _let_through(call: dict) -> str:
    request = (call["arguments"] or {}).get("request") or {}
    return next((why for (scenario, field), why in LET_THROUGH.items()
                 if scenario in call["scenarios"] and field in request), "")


def _refused_since(call: dict) -> str:
    request = (call["arguments"] or {}).get("request") or {}
    if call["tool"] == "run-sql" and re.match(r"(?:\s|--[^\n]*\n|/\*.*?\*/)*(?:WITH|DECLARE)\b", str(request.get("sql_text") or ""),
                                              re.IGNORECASE | re.DOTALL):
        return SELECT_FIRST
    return next((field for (tool, field) in REFUSED_SINCE if call["tool"] == tool and field not in request), "")


def _id(call: dict) -> str:
    return f"{'+'.join(call['scenarios'])}-{call['tool']}"


@pytest.mark.parametrize("call", [c for c in CALLS if c["tool"] not in M.OFF_MCP_TOOLS and not _refused_since(c)
                                  and (c["bench_answer"] == "ran" or _let_through(c))], ids=_id)
def test_a_bench_call_reaches_its_command_with_its_request_through_the_new_tool(tmp_path, node, ran, call):
    from dbabrain.mcp import server as S

    tool, arguments, command, expected = _today(call, tmp_path)
    answer = json.loads(S.call_tool(node, tool, arguments))

    # read-store answers its rows or tables, with no `success` - only a refusal or a failure says false.
    assert answer.get("success") is not False and not answer.get("error"), answer
    assert ran == [(command, expected)]


@pytest.mark.parametrize("call", [c for c in CALLS if c["bench_answer"] == "refused" and not _let_through(c)], ids=_id)
def test_a_bench_call_refused_then_is_refused_today_for_the_same_reason(tmp_path, node, ran, call):
    from dbabrain.mcp import server as S

    tool, arguments, _command, _expected = _today(call, tmp_path)
    answer = json.loads(S.call_tool(node, tool, arguments))

    kind = call["bench_refusal"].split(":")[0]
    assert answer["success"] is False and answer["error"].startswith(kind), answer
    assert ran == []


@pytest.mark.parametrize("call", [c for c in CALLS if _refused_since(c)
                                  and (c["bench_answer"] == "ran" or _let_through(c))], ids=_id)
def test_a_bench_call_a_later_rule_refuses_is_refused_by_that_rule_and_runs_nothing(tmp_path, node, ran, call):
    from dbabrain.mcp import server as S

    tool, arguments, _command, _expected = _today(call, tmp_path)
    answer = json.loads(S.call_tool(node, tool, arguments))

    assert answer["success"] is False and _refused_since(call) in answer["error"], answer
    assert ran == []


def test_every_rule_that_refuses_a_bench_call_refuses_one():
    for (tool, field) in REFUSED_SINCE:
        assert any(c["tool"] == tool and c["bench_answer"] == "ran" and field not in c["arguments"]["request"]
                   for c in CALLS), (tool, field)


def test_a_call_let_through_since_the_bench_was_refused_there():
    for (scenario, field), _why in LET_THROUGH.items():
        assert any(scenario in c["scenarios"] and c["bench_answer"] == "refused" and field in c["arguments"]["request"]
                   for c in CALLS), (scenario, field)


@pytest.mark.parametrize("call", [c for c in CALLS if c["tool"] in M.OFF_MCP_TOOLS], ids=_id)
def test_a_bench_call_to_a_tool_that_left_mcp_runs_nothing_and_says_so(node, ran, call):
    from dbabrain.mcp import server as S

    answer = json.loads(S.call_tool(node, call["tool"], call["arguments"]))

    assert answer["success"] is False and call["tool"] in answer["error"]
    assert ran == []
