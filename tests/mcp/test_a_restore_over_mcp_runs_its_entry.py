"""A restore over MCP runs its entry, as the schedule and the command line run it (2.2, item 1.593).

The operator, 2026-12-14: *MCP must run as dbabrain runs on the CLI and on the schedule.* The restore steps one by
one took the host, the Oracle home and SID, the backup path from whoever called - a caller could point a restore at a
host the entry never names. Now a restore is ``run-restore entry`` with a ``restore_id``, and ``check-instance
restore`` is that entry's plan; the rest of the request is refused by name, and nothing runs.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import datetime, timezone

import pytest
from conftest import run_locally_as_an_admin, shipped_config, shipped_data_dir

from dbabrain.lib import mcp_tools as M
from dbabrain.lib import shared_objects
from dbabrain.lib.data_sources import request_fill
from dbabrain.lib.mcp_calls import McpToolError
from dbabrain.lib.process_liveness import is_pid_alive
from dbabrain.mcp import entry_restore


def _catalogue() -> dict:
    # The operator's data/ file where it is, else the shipped example - a public checkout has only the example.
    return json.loads(shipped_config("emergency_operations.json").read_text(encoding="utf-8"))


def _node(tmp_path, **settings):
    from dbabrain.mcp import server as S

    data = tmp_path / "data"
    data.mkdir()
    node = S.Node(data_dir=data, config_path=None, settings=M.parse_mcp_tools({**M.DEFAULTS, **settings}),
                  reference=shared_objects.load(), operations=M.operation_commands(_catalogue()))
    run_locally_as_an_admin(node)
    return S, node


@pytest.fixture
def started(monkeypatch):
    """What the server started or waited on - no process runs, and common.cli is never reached."""
    from dbabrain.mcp import server as S

    calls: dict[str, list] = {"start": [], "wait": [], "common": []}

    def start(argv, **kwargs):
        calls["start"].append((argv, kwargs))
        return type("P", (), {"pid": 4242})()

    def wait(argv, **kwargs):
        calls["wait"].append((argv, kwargs))
        return type("R", (), {"returncode": 0, "stdout": "plan: full + 3 logs onto TARGET\n", "stderr": ""})()

    real = entry_restore.run
    monkeypatch.setattr(entry_restore, "run", lambda *a, **k: real(*a, **{**k, "start": start, "wait": wait}))
    monkeypatch.setattr(S.common_cli, "spawn", lambda command, request, **_k: calls["common"].append(command))
    monkeypatch.setattr(S, "_log", lambda node, **row: None)
    monkeypatch.setattr(request_fill, "fill_request", lambda _c, request, **_k: request)
    return calls


def _allowed(monkeypatch, node):
    monkeypatch.setattr(node, "key_decision", lambda: type("D", (), {"allowed": True})())


def _call(S, node, tool, request):
    return json.loads(S.call_tool(node, tool, {"request": request}))


# --------------------------------------------------------------------------- #
# What is offered
# --------------------------------------------------------------------------- #
def test_run_restore_offers_one_entry_operation_that_takes_the_restore_id_and_a_stated_dry_run(tmp_path):
    S, node = _node(tmp_path)
    tools = {tool["name"]: tool for tool in S.tool_list(node)}
    assert tools["run-restore"]["operations"] == ["entry"]
    schema = tools["run-restore"]["request_schema"]
    assert set(schema["properties"]) == {"operation", "restore_id", "point_in_time", "dry_run", "confirm_target"}
    assert "confirm_target" not in schema["required"] and "ask the person" in schema["properties"]["confirm_target"]["description"]
    assert {"restore_id", "dry_run"} <= set(schema["required"])
    assert "oracle_home" not in json.dumps(schema) and "server_id" not in schema["properties"]


def test_check_instance_restore_takes_only_the_entry_and_its_moment(tmp_path):
    S, node = _node(tmp_path)
    tools = {tool["name"]: tool for tool in S.tool_list(node)}
    assert "restore" in tools["check-instance"]["operations"]
    assert M.operation_read_only(M.TOOLS["check-instance"].operations["restore"], M.operation_commands(_catalogue()))
    # Its own entry (2.7.0.27): the check it is, the entry and the moment - nothing a restore step took.
    entry = M.command_entries(shared_objects.load())[M.RESTORE_ENTRY_PLAN]
    assert [field["field"] for field in entry["fields"]] == ["check", "restore_id", "point_in_time"]


def test_the_steps_one_by_one_are_not_offered_over_mcp():
    placed = {operation.command for spec in M.TOOLS.values() for operation in spec.operations.values()}
    assert not placed & M.ENTRY_ONLY_OVER_MCP


def test_the_assistant_is_not_offered_the_entry_plan_it_could_not_run(tmp_path):
    from dbabrain.telegram import ai_tools

    tools = ai_tools.mcp_read_tools(shipped_data_dir())
    check = next((tool for tool in tools.offered if tool["name"] == "check-instance"), None)
    assert check is None or "restore" not in check["operations"]


# --------------------------------------------------------------------------- #
# What runs
# --------------------------------------------------------------------------- #
def test_a_plan_runs_the_entry_through_restore_workflow_dry_run_and_answers_its_output(tmp_path, monkeypatch, started):
    S, node = _node(tmp_path)
    answer = _call(S, node, "check-instance", {"check": "restore", "restore_id": "LAB251_TO_252",
                                                "point_in_time": "2026-12-14 08:00:00 +07:00"})
    assert answer["success"] is True and answer["dry_run"] is True and "plan:" in answer["output"]
    (argv, kwargs), = started["wait"]
    assert argv[1:4] == ["-m", "dbabrain.backup_restore.cli", "restore-workflow"]
    assert argv[argv.index("--restore-id") + 1] == "LAB251_TO_252" and "--dry-run" in argv
    assert argv[argv.index("--point-in-time") + 1] == "2026-12-14 01:00:00 +00:00", "the same moment, in UTC"
    assert kwargs["cwd"] == str(tmp_path) and started["start"] == [] and started["common"] == []


def test_a_restore_is_started_on_the_node_and_answers_how_to_follow_it(tmp_path, monkeypatch, started):
    S, node = _node(tmp_path)
    _allowed(monkeypatch, node)
    answer = _call(S, node, "run-restore", {"operation": "entry", "restore_id": "LAB251_TO_252", "dry_run": False})
    assert answer["success"] is True and answer["started"] is True and answer["pid"] == 4242
    assert "job_runs" in answer["follow"] and answer["log"].startswith("logs/mcp_restores/")
    (argv, kwargs), = started["start"]
    assert "--dry-run" not in argv and argv[argv.index("--restore-id") + 1] == "LAB251_TO_252"
    assert kwargs["stdin"] == subprocess.DEVNULL and kwargs["stderr"] == subprocess.STDOUT
    assert ("creationflags" in kwargs) if sys.platform == "win32" else kwargs["start_new_session"]
    assert (tmp_path / answer["log"]).read_text(encoding="utf-8").startswith("# restore-workflow --restore-id")
    assert started["wait"] == [] and started["common"] == []


def test_a_started_restore_is_sent_as_its_started_answer_and_not_its_plan(tmp_path, monkeypatch, started):
    """No live sample holds this answer - a call that starts a restore is not made to get one (2.7.0.27, ORD 566). So
    the answer the node sends is held here to the one of its operation's two answers that ``dry_run`` false chose:
    the restore started and how to follow it, never the plan an agent would read as nothing having run."""
    from dbabrain.lib import mcp_answers, model_rules, models

    S, node = _node(tmp_path)
    _allowed(monkeypatch, node)
    answer = _call(S, node, "run-restore", {"operation": "entry", "restore_id": "LAB251_TO_252", "dry_run": False})

    assert models.MCP_ANSWERS["run-restore entry"] == ("output_mcp_run_restore_entry_plan",
                                                       "output_mcp_run_restore_entry_started")
    assert not model_rules.problems("output_mcp_run_restore_entry_started", answer), answer
    assert model_rules.problems("output_mcp_run_restore_entry_plan", answer), "a started restore is not a plan"
    assert answer["operation"] == M.RESTORE_ENTRY and answer["restore_id"] == "LAB251_TO_252"
    assert {"started", "pid", "log", "follow"} <= set(answer) and "dry_run" not in answer and "output" not in answer
    # And the tool's outputSchema holds it, as the SDK checks a structuredContent before it is sent.
    assert mcp_answers.holds(mcp_answers.tool_answers("run-restore", M.TOOLS), answer)
    assert len(started["start"]) == 1 and started["wait"] == []


def test_a_restore_needs_the_key_and_starts_nothing_without_one(tmp_path, monkeypatch, started):
    S, node = _node(tmp_path)
    monkeypatch.setattr(node, "key_decision", lambda: type("D", (), {"allowed": False,
                                                                     "sentence": "no dbabrain key on this node"})())
    answer = _call(S, node, "run-restore", {"operation": "entry", "restore_id": "LAB251_TO_252", "dry_run": False})
    assert answer["success"] is False and "dbabrain key" in answer["error"]
    assert started["start"] == [] and started["wait"] == []


# --------------------------------------------------------------------------- #
# What is refused - nothing runs
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("extra", [
    {"oracle_home": "/u01/app/oracle/product/19c"}, {"oracle_sid": "ORCL"}, {"host": "10.0.0.9"},
    {"server_id": "OTHER-HOST"}, {"backup_path": "/mnt/nas/x"}, {"database_names": ["X"]},
])
def test_a_value_that_is_the_entrys_is_refused_by_name(tmp_path, monkeypatch, started, extra):
    S, node = _node(tmp_path)
    _allowed(monkeypatch, node)
    answer = _call(S, node, "run-restore", {"operation": "entry", "restore_id": "R1", "dry_run": True, **extra})
    assert answer["success"] is False and "Nothing ran" in answer["error"]
    assert next(iter(extra)) in answer["error"] or "not a field" in answer["error"]
    assert started["start"] == [] and started["wait"] == []


def test_the_plan_refuses_a_stated_oracle_home_too(tmp_path, started):
    S, node = _node(tmp_path)
    answer = _call(S, node, "check-instance", {"check": "restore", "restore_id": "R1", "oracle_home": "/u01/x"})
    assert answer["success"] is False and "oracle_home" in answer["error"] and started["wait"] == []


def test_dry_run_is_stated_never_defaulted(tmp_path, monkeypatch, started):
    S, node = _node(tmp_path)
    _allowed(monkeypatch, node)
    answer = _call(S, node, "run-restore", {"operation": "entry", "restore_id": "R1"})
    assert answer["success"] is False and "dry_run" in answer["error"]
    assert started["start"] == [] and started["wait"] == []


@pytest.mark.parametrize("restore_id", ["", "--force", "a b", "x;rm -rf /"])
def test_a_restore_id_that_is_not_an_entrys_name_runs_nothing(restore_id, tmp_path):
    with pytest.raises(McpToolError):
        entry_restore.argv_for(M.RESTORE_ENTRY, {"restore_id": restore_id, "dry_run": True},
                               config_path=tmp_path / "config.json")


@pytest.mark.parametrize("step", M.RESTORE_STEPS_RETIRED)
def test_a_step_called_by_its_old_operation_is_answered_with_entry(tmp_path, monkeypatch, started, step):
    S, node = _node(tmp_path)
    _allowed(monkeypatch, node)
    answer = _call(S, node, "run-restore", {"operation": step, "db_type": "oracle", "server_id": "S",
                                            "oracle_home": "/u01/x"})
    assert answer["success"] is False and "operation entry" in answer["error"] and "Nothing ran" in answer["error"]
    assert started["start"] == [] and started["wait"] == [] and started["common"] == []


def test_a_plan_that_outlasts_the_call_is_stopped_with_what_it_started_and_says_so(tmp_path, monkeypatch):
    """A plan reads its hosts through processes of its own. ``subprocess.run`` ended the plan alone: its ``ssh`` lived on,
    and the answer said the plan was stopped."""
    pid_file = tmp_path / "asks_a_host.pid"
    asks_a_host = f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(120)"
    plan = f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {asks_a_host!r}]); time.sleep(120)"
    monkeypatch.setattr(entry_restore, "_command", lambda: {
        "command_argv": ["{python}", "-c", plan.replace("{", "{{").replace("}", "}}"), "--restore-id", "{restore_id}"],
        "conditional_args": [{"parameter": "dry_run", "argv": ["--dry-run"]},
                             {"parameter": "point_in_time", "argv": ["--point-in-time", "{point_in_time}"]}]})

    answer, ok = entry_restore.run(M.RESTORE_ENTRY_PLAN, {"restore_id": "R1"}, tool_root=tmp_path,
                                   config_path=tmp_path / "config.json", timeout_seconds=4,
                                   now=lambda: datetime(2026, 12, 14, tzinfo=timezone.utc))

    assert ok is False and next(iter(answer)) == M.UNTRUSTED_FIELD
    assert "did not finish in 4 s" in answer["error"] and "nothing was copied or restored" in answer["error"]
    assert "what it started on another host may still be running there" in answer["error"]
    left_by = time.monotonic() + 15
    while is_pid_alive(int(pid_file.read_text())) and time.monotonic() < left_by:
        time.sleep(0.1)
    assert not is_pid_alive(int(pid_file.read_text())), "what the plan had started outlived it"


def test_a_moment_that_does_not_say_its_clock_starts_nothing(tmp_path, monkeypatch, started):
    S, node = _node(tmp_path)
    _allowed(monkeypatch, node)
    answer = _call(S, node, "run-restore", {"operation": "entry", "restore_id": "LAB251_TO_252", "dry_run": False,
                                            "point_in_time": "2026-12-14 08:00:00"})
    assert answer["success"] is False and "which clock" in answer["error"] and "Nothing ran" in answer["error"]
    assert started["start"] == [] and started["wait"] == []


def test_the_target_the_person_names_reaches_the_command_and_is_never_filled_in(tmp_path):
    """2.10.0.35: the command asks for it the first time an entry may replace databases. Only the person can say it."""
    asked = {"restore_id": "R1", "dry_run": False}

    said = entry_restore.argv_for(M.RESTORE_ENTRY, {**asked, "confirm_target": "LAB-SQL-02"},
                                  config_path=tmp_path / "config.json")
    unsaid = entry_restore.argv_for(M.RESTORE_ENTRY, asked, config_path=tmp_path / "config.json")

    assert said[-2:] == ["--confirm-target", "LAB-SQL-02"] and "--confirm-target" not in unsaid
    with pytest.raises(McpToolError, match="not a server's name"):
        entry_restore.argv_for(M.RESTORE_ENTRY, {**asked, "confirm_target": "--force"},
                               config_path=tmp_path / "config.json")
