"""A SQL task's program can be handed its host's login, and its rows can be the run's result (2.2.0).

Asked for on 2026-12-12 (translated): *every 2 hours on both Oracle 8i hosts, KILL and orakill the LTR sessions idle
over 24 hours, and the list of what was killed comes back as a txt*. On Windows an 8i session is a thread inside
oracle.exe: ``KILL SESSION`` is SQL, ``orakill`` is a command on the host, and the program that does both was missing
two things. It could not reach the host - it opens no secret store (review 0.25.0, F4.2), and it was handed only a
database login. And its rows could only be bound into the task's SQL, never shown: the list of what it killed reached
no file.

So ``input.host_connection: true`` writes the host's login - its ``cmd_access`` resolved, the ``access`` block
``run-cmd`` takes - to the program's stdin beside ``connection`` (and, for a bridge target, the bridge's own secrets:
nothing else from the store), and ``input.rows_as_result: true`` makes the program's rows the run's first result set,
bound to nothing - the SQL then runs once, as written, and reads what the work left.
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from dbabrain.sql_tasks import python_source as ps

HOST = {"server_id": "server", "method": "wmi", "host": "192.0.2.10", "username": "dba", "password": "host-pw"}
CONNECTION = {"server_id": "server", "username": "user", "password": "one-login-password",
              "sql_access": {"method": "api", "secret_ref": "BRIDGE_TOKEN"}}

READS_STDIN = ("import json, sys\n"
               "document = json.loads(sys.stdin.read() or 'null')\n"
               "print(json.dumps({'data': [{'stdin': document}]}))\n")


@pytest.fixture
def root(tmp_path):
    (tmp_path / "assets" / "tasks" / "python").mkdir(parents=True)
    (tmp_path / "assets" / "tasks" / "python" / "work.py").write_text(READS_STDIN, encoding="utf-8")
    return tmp_path


# ------------------------------------------------------------------ what the program is handed

def test_a_program_that_works_on_its_host_reads_the_hosts_login_on_stdin(root):
    source = ps.PythonSource(script_path="assets/tasks/python/work.py", target_connection=True,
                             host_connection=True)

    row = ps.run(source, tool_root=root, connection=CONNECTION, host_connection=HOST,
                 sql_secrets={"BRIDGE_TOKEN": "signing-secret"}).rows[0]

    assert row["stdin"] == {"connection": CONNECTION, "host_connection": HOST,
                            "sql_secrets": {"BRIDGE_TOKEN": "signing-secret"}}


def test_the_hosts_login_is_not_handed_to_a_program_that_did_not_ask(root):
    source = ps.PythonSource(script_path="assets/tasks/python/work.py", target_connection=True)

    row = ps.run(source, tool_root=root, connection=CONNECTION, host_connection=HOST).rows[0]

    assert "host_connection" not in row["stdin"]


def test_asking_for_a_hosts_login_the_runner_cannot_give_refuses_before_the_program_runs(root):
    source = ps.PythonSource(script_path="assets/tasks/python/work.py", host_connection=True)

    with pytest.raises(ps.PythonSourceError, match="target host's login"):
        ps.run(source, tool_root=root, host_connection=None)


# ------------------------------------------------------------------ what the command says

def test_both_are_read_off_the_command_and_off_by_default():
    asked = ps.parse({"script": "a.py", "host_connection": True, "rows_as_result": True}, command_name="T")
    plain = ps.parse({"script": "a.py"}, command_name="T")

    assert (asked.host_connection, asked.rows_as_result) == (True, True)
    assert (plain.host_connection, plain.rows_as_result) == (False, False)


@pytest.mark.parametrize("name", ["host_connection", "rows_as_result"])
@pytest.mark.parametrize("spelling", ["yes", 1])
def test_only_a_boolean_turns_either_on(name, spelling):
    """A "yes" read as true would hand a host's login out on a spelling."""
    with pytest.raises(ps.PythonSourceError, match=f"{name} must be true or false"):
        ps.parse({"script": "a.py", name: spelling}, command_name="T")


def test_a_program_whose_rows_are_the_result_binds_nothing_and_names_no_parameter():
    from dbabrain.lib.sql_task_catalog import load_input_definition

    loaded = load_input_definition({"input_type": "python", "parameters": [],
                                    "input": {"script": "a.py", "rows_as_result": True}}, command_name="T")

    assert loaded["python_source"].rows_as_result is True


def test_registering_one_keeps_both_and_asks_for_no_parameter(tmp_path):
    from dbabrain.common.sql_task_admin import _check_input_block

    (tmp_path / "a.py").write_text("print('{}')", encoding="utf-8")
    block = _check_input_block({"script": "a.py", "host_connection": True, "rows_as_result": True,
                                "target_connection": True}, [], tmp_path, tmp_path)

    assert block["host_connection"] is block["rows_as_result"] is block["target_connection"] is True


# ------------------------------------------------------------------ what the run does with them

def _run(tmp_path, monkeypatch, *, rows_as_result=True, host_connection=True):
    from conftest import patch_sql_runner
    from tests.db.test_sql_task_claims import (RecordingSqlRunStore, inventory_and_credentials, sql_command,
                                               sql_target)

    from dbabrain.sql_tasks import runner

    data_dir = tmp_path / "data"
    (data_dir / "sql").mkdir(parents=True)
    (data_dir / "sql" / "status.sql").write_text("SELECT 1", encoding="utf-8")
    command = dataclasses.replace(
        sql_command(script_files=("sql/status.sql",)),
        python_source=ps.PythonSource(script_path="kill.py", target_connection=True,
                                      host_connection=host_connection, rows_as_result=rows_as_result))
    handed, executed = {}, []

    def program(**kwargs):
        handed.update(kwargs)
        if kwargs.get("rows_out") is not None:
            kwargs["rows_out"].extend([{"sid": 74, "spid": "17536", "result": "done"},
                                       {"sid": 73, "spid": "17004", "result": "done"}])
        return ["[]"]

    patch_sql_runner(monkeypatch, "_run_python_source", program)
    patch_sql_runner(monkeypatch, "host_connection_for", lambda target, **_: {**HOST, "server_id": target.server_id})
    patch_sql_runner(monkeypatch, "execute_sql", lambda **kwargs: executed.append(kwargs) or {
        "row_count": 1, "result_sets": [{"columns": ["processes"], "rows": [[482]], "truncated": False}]})
    patch_sql_runner(monkeypatch, "log_event", lambda *args, **kwargs: None)
    patch_sql_runner(monkeypatch, "enqueue_sql_task_message", lambda **_: None)
    inventory, credentials = inventory_and_credentials()
    store = RecordingSqlRunStore()
    ok = runner.run_one_sql_task(
        store=store, data_dir=data_dir, telegram_groups={}, command=command,
        target=sql_target(output_format="txt"), inventory=inventory, credentials=credentials,
        secrets={}, logger=None, stored_result_max_bytes=100_000)
    return ok, handed, executed, store, tmp_path / "runtime" / "output" / "sql_tasks"


def test_the_programs_rows_are_the_first_table_and_the_sql_runs_once_unbound(tmp_path, monkeypatch):
    ok, handed, executed, store, output = _run(tmp_path, monkeypatch)

    assert ok is True
    assert handed["host_connection"]["server_id"] == "server"
    assert len(executed) == 1 and "payload" not in (executed[0].get("parameter_values") or {})
    files = json.loads(json.dumps(store.updated[-1]["result"]))["files"]
    assert files[0]["result_sets"][0]["columns"] == ["sid", "spid", "result"]
    assert files[0]["row_count"] == 2
    text = next(output.glob("*.txt")).read_text(encoding="utf-8")
    assert text.index("17536") < text.index("482"), "what the program did comes first, then what it left"


def test_without_either_flag_the_run_is_what_it_was(tmp_path, monkeypatch):
    ok, handed, executed, store, _ = _run(tmp_path, monkeypatch, rows_as_result=False, host_connection=False)

    assert ok is True
    assert handed["host_connection"] is None and handed["rows_out"] is None
    assert store.updated[-1]["result"]["files"][0]["file_no"] != 0


# ------------------------------------------------------------------ a value lives once, in the parameters

ECHOES_ARGV = "import json, sys\nprint(json.dumps({'data': [{'argv': sys.argv[1:]}]}))\n"


@pytest.mark.parametrize("given, expected", [(None, ["--set", "limit=50"]), ({"limit": "5"}, ["--set", "limit=5"])])
def test_a_declared_default_fills_its_placeholder_when_the_run_gives_none(tmp_path, given, expected):
    """A scheduled run gives no parameters; until 2.2.0 an argument naming one was refused, so a value the program
    needed had to be written into its args or its code. Now it is the parameter's default, and --param overrides it."""
    from tests.db.test_sql_task_claims import sql_command, sql_target

    from dbabrain.sql_tasks.runner_execute import _run_python_source

    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "echo.py").write_text(ECHOES_ARGV, encoding="utf-8")
    command = dataclasses.replace(
        sql_command(), parameters=({"name": "limit", "type": "int", "default": "50"},),
        python_source=ps.PythonSource(script_path="assets/echo.py", args=("--set", "limit={limit}"),
                                      rows_as_result=True))
    rows: list = []

    _run_python_source(command=command, target=sql_target(), data_dir=tmp_path / "data", metadata={},
                       parameter_values=given, logger=None, rows_out=rows)

    assert rows == [{"argv": expected}]
