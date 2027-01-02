"""An Oracle 8i target answers every command that runs SQL on it through its bridge - not run-sql alone.

2026-12-09 (from another session, at the operator's word): ``read-instance`` with ``view: errorlog`` on every 8i bridge
target answered *Oracle bridge secret not found: ... is not among the secrets stated with this request*, while
``run-select`` on the same server ran through the same bridge the same minute. Three things were missing, each held by
its own test here:

* the node completed the bridge's secret into ``run-sql``'s request only - every other command that runs SQL
  (db-activity, table-info, list-databases ...) reached the bridge without it;
* ``db_inspect`` and ``db_catalog`` dropped the request's ``secrets`` on their way to ``sql_run``;
* the Oracle views of ``db-activity`` read V$SESSION columns, V$SQL columns and V$DIAG_ALERT_EXT that 8.1.7 does not
  have. On 8i they read what it has (each statement read on an 8.1.7 instance first), and ``errorlog`` - which 8i keeps
  as a file only - says so, and where the file is.
"""

from __future__ import annotations

import json
import re

import pytest
from conftest import whole

from dbabrain.common import db_catalog, db_inspect, sql_run
from dbabrain.lib import model_rules, request_check
from dbabrain.lib.data_sources import request_fill

BRIDGE = {"method": "api", "bridge_url": "http://192.0.2.9:8765/query", "secret_ref": "BRIDGE_REF"}
SECRETS = {"P_REF": "p-value", "BRIDGE_REF": "sign-me"}
#: The commands the node completes a SQL connection for - but the two of two sides (each side its own) and SQL
#: Server's own, which never reach an Oracle target.
SQL_COMMANDS = sorted(command for command, needs in request_fill.FILLS.items()
                      if request_fill._SQL in needs and command not in ("copy-schema", "compare-databases")  # noqa: SLF001
                      and not command.startswith("sqlserver-"))


@pytest.fixture
def data_dir(tmp_path):
    (tmp_path / "db_instances.json").write_text(json.dumps({"db_instances": [
        whole("db_instance", {
            "server_id": "LAB-8I", "ip": "192.0.2.5", "port": 1521, "db_type": "oracle", "platform": "windows",
            "service_name": "ORCL", "instance_name": "ORCL", "database_name": "ORCL", "default_credential_name": "lab",
            "active": True, "sql_access": BRIDGE})]}), encoding="utf-8")
    (tmp_path / "users.json").write_text(json.dumps({"database_credentials": [
        {"server_id": "LAB-8I", "db_type": "oracle", "credentials": [
            {"credential_name": "lab", "username": "u", "password_ref": "P_REF", "role": "DBA"}]}],
        "remote_credentials": []}), encoding="utf-8")
    return tmp_path


@pytest.fixture
def sent(monkeypatch):
    """The requests that reach sql_run, answered by ``rows_for`` (keyed by a word of the SQL)."""
    calls: list[dict] = []
    rows_for: dict[str, list] = {}

    def run_sql(request, **_kw):
        calls.append(request)
        rows = next((rows for word, rows in rows_for.items() if word in request["sql_text"]), [])
        columns = list(rows[0]) if rows else ["x"]
        values = [list(row.values()) for row in rows]
        return {"columns": columns, "rows": values, "result_sets": [{"columns": columns, "rows": values}]}

    monkeypatch.setattr(sql_run, "run_sql", run_sql)
    monkeypatch.setattr(sql_run, "json_safe_result", lambda result: result)
    return calls, rows_for


def _filled(command, data_dir, **request):
    return request_fill.fill_request(command, {"server_id": "LAB-8I", **request}, data_dir=data_dir, secrets=SECRETS)


def test_the_commands_that_run_sql_are_found():
    assert {"run-sql", "db-activity", "table-info", "list-databases", "db-status"} <= set(SQL_COMMANDS)


#: The commands that never reach an 8i: SQL Server's or MySQL's own sessions and jobs, and a load that binds its rows.
NOT_OVER_THE_BRIDGE = {"shrink-log", "kill-spid", "start-job", "disable-job", "trace-session", "create-table-from-xlsx"}


@pytest.mark.parametrize("command", SQL_COMMANDS)
def test_every_command_that_runs_sql_on_an_8i_target_carries_its_bridges_secret(data_dir, command):
    filled = _filled(command, data_dir)
    assert filled.get("secrets") == (None if command in NOT_OVER_THE_BRIDGE else {"BRIDGE_REF": "sign-me"}), command


@pytest.mark.parametrize("command", SQL_COMMANDS)
def test_what_the_node_completes_is_a_request_the_command_takes(data_dir, command):
    """The secret was sent to db-status and to db-activity, whose references named none: *Extra inputs are not permitted*, for the
    state of an 8i that was down. What a request misses is its caller's; what the node adds has to be known to the command."""
    unknown = [one["field"] for one in request_check.check(command, _filled(command, data_dir)) if model_rules.UNDECLARED in one["detail"] or one["field"] == "secrets"]
    assert not unknown, f"{command} is handed {unknown}, which its request does not declare"


@pytest.mark.parametrize("run", [lambda r: db_inspect.db_activity({**r, "view": "requests"}),
                                 lambda r: db_inspect.table_info({**r, "object": "T"}),
                                 db_catalog.list_databases], ids=["db-activity", "table-info", "list-databases"])
def test_the_requests_secrets_reach_sql_run(data_dir, sent, run):
    calls, _rows = sent
    try:
        run(_filled("db-activity", data_dir))
    except (db_inspect.DbInspectError, db_catalog.DbCatalogError):
        pass  # what an empty answer makes of it is not this test's job
    assert calls and all(call.get("secrets") == {"BRIDGE_REF": "sign-me"} for call in calls)


@pytest.mark.parametrize("view", ["requests", "blocking", "waits", "top_queries"])
def test_an_8i_view_reads_only_what_8i_has(data_dir, sent, view):
    calls, _rows = sent
    db_inspect.db_activity({**_filled("db-activity", data_dir), "view": view})
    sql = calls[-1]["sql_text"].lower()
    for later in ("wait_class", "blocking_session", "sql_id", "cpu_time", "elapsed_time", "fetch first", "join"):
        assert not re.search(rf"\b{later}\b", sql), (view, later)


def test_8i_errorlog_says_it_is_a_file_and_where(data_dir, sent):
    _calls, rows = sent
    rows["background_dump_dest"] = [{"background_dump_dest": "D:\\oracle\\admin\\ORCL\\bdump", "instance_name": "orcl",
                                     "version": "8.1.7.0.0"}]
    with pytest.raises(db_inspect.DbInspectError) as said:
        db_inspect.db_activity({**_filled("db-activity", data_dir), "view": "errorlog"})
    assert "8.1.7.0.0 has no view of its alert log" in str(said.value)
    assert "D:\\oracle\\admin\\ORCL\\bdump" in str(said.value) and "orclALRT.LOG" in str(said.value)
