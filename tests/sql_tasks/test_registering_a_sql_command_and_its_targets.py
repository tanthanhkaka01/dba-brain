"""Why registering a SQL task is two commands, and what each one refuses.

Until 2026-09-18 the only way to register a task was `add-sql`, which writes one file, one command
and one target in a single call. Everything it cannot say was a hand-edit of `sql_commands.json`
and `sql_targets.json`: a python-fed task, a folder of scripts, a second target for a task that
already had one. Hand-edits produced a task pointing at a script nobody had written, and an
`input.parameter` naming a parameter the command did not declare.

They are two commands because they are two decisions. `sql-command-add` says WHAT runs;
`sql-target-add` says WHERE. A task on Testing, UAT and production is one command and three
targets, which is what the reserved `{target_server_id}` / `{target_database}` placeholders exist
for — three copies of the command is the state they were written to end.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import whole

from dbabrain.common import sql_task_admin


@pytest.fixture()
def estate(tmp_path):
    """A tool root with an empty config pair and one script already written."""
    data = tmp_path / "data"
    data.mkdir()
    (data / "sql_commands.json").write_text(json.dumps({"sql_commands": []}), encoding="utf-8")
    (data / "sql_targets.json").write_text(json.dumps({"sql_targets": []}), encoding="utf-8")
    script = tmp_path / "assets" / "tasks" / "sqlserver" / "summary.sql"
    script.parent.mkdir(parents=True)
    script.write_text("SELECT 1;\n", encoding="utf-8")
    program = tmp_path / "assets" / "tasks" / "python" / "drain.py"
    program.parent.mkdir(parents=True)
    program.write_text("print('{}')\n", encoding="utf-8")
    return tmp_path


def add_command(estate, **overrides):
    request = {"sql_name": "Drain the queue", "db_type": "sqlserver",
               "script_path": "assets/tasks/sqlserver/summary.sql"}
    request.update(overrides)
    return sql_task_admin.add_sql_command(request, data_dir=estate / "data", tool_root=estate)


def add_target(estate, **overrides):
    request = {"sql_id": 1, "server_id": "ACME-192-0-2-111", "database_name": "PAYROLL_Test",
               "credential_name": "sqlserver_payroll_task"}
    request.update(overrides)
    return sql_task_admin.add_sql_target(request, data_dir=estate / "data")


def read(estate, name):
    return json.loads((estate / "data" / name).read_text(encoding="utf-8"))


def test_a_command_and_three_targets_is_one_command_and_three_targets(estate):
    """The shape the placeholders exist for, proved rather than described."""
    add_command(estate, input_type="python", input={
        "script": "assets/tasks/python/drain.py",
        "args": ["--target", "{target_server_id}", "--database", "{target_database}"]},
        parameters=[{"name": "payload", "type": "nvarchar(max)"}])
    for server, database in (("ACME-192-0-2-111", "PAYROLL_Test"),
                             ("ACME-192-0-2-111", "PAYROLL_Uat"),
                             ("ACME-192-0-2-250", "PAYROLL_Prod")):
        add_target(estate, server_id=server, database_name=database)

    commands = read(estate, "sql_commands.json")["sql_commands"]
    targets = read(estate, "sql_targets.json")["sql_targets"]
    assert len(commands) == 1, "one command"
    assert [t["target_no"] for t in targets] == [1, 2, 3], "numbered in the order they arrived"
    assert [t["database_name"] for t in targets] == ["PAYROLL_Test", "PAYROLL_Uat", "PAYROLL_Prod"]


def test_a_script_nobody_has_written_is_refused_here_not_at_three_in_the_morning(estate):
    with pytest.raises(sql_task_admin.SqlTaskAdminError, match="script_path not found"):
        add_command(estate, script_path="assets/tasks/sqlserver/does_not_exist.sql")


def test_a_placeholder_no_parameter_declares_is_refused_and_says_what_is_allowed(estate):
    """The runner raises this at run time. Raising it at registration is the whole point."""
    with pytest.raises(sql_task_admin.SqlTaskAdminError) as caught:
        add_command(estate, input_type="python", input={
            "script": "assets/tasks/python/drain.py",
            "args": ["--from", "{fromdate}"]},
            parameters=[{"name": "payload", "type": "nvarchar(max)"}])
    message = str(caught.value)
    assert "{fromdate}" in message
    assert "target_server_id" in message, "it names the reserved ones a caller may use"


def test_the_reserved_target_placeholders_need_no_parameter(estate):
    outcome = add_command(estate, input_type="python", input={
        "script": "assets/tasks/python/drain.py",
        "args": ["--target", "{target_server_id}", "--database", "{target_database}"]},
        parameters=[{"name": "payload", "type": "nvarchar(max)"}])
    assert outcome["input_type"] == "python"


def test_a_program_that_asks_for_its_connection_keeps_asking_once_registered(estate):
    """The registrar builds the input block field by field; a field it does not copy is a field the
    runner never sees - and SQLSERVER-030 would fail every run with "No decryption key provided"."""
    add_command(estate, input_type="python", input={
        "script": "assets/tasks/python/drain.py", "target_connection": True},
        parameters=[{"name": "payload", "type": "nvarchar(max)"}])

    assert read(estate, "sql_commands.json")["sql_commands"][0]["input"]["target_connection"] is True


def test_a_program_that_does_not_ask_is_written_as_before(estate):
    """Off is not written, so every command registered before the field keeps its bytes."""
    add_command(estate, input_type="python", input={"script": "assets/tasks/python/drain.py"},
                parameters=[{"name": "payload", "type": "nvarchar(max)"}])

    assert "target_connection" not in read(estate, "sql_commands.json")["sql_commands"][0]["input"]


def test_asking_for_the_connection_by_any_spelling_but_a_boolean_is_refused(estate):
    with pytest.raises(sql_task_admin.SqlTaskAdminError, match="target_connection must be true or false"):
        add_command(estate, input_type="python", input={
            "script": "assets/tasks/python/drain.py", "target_connection": "yes"},
            parameters=[{"name": "payload", "type": "nvarchar(max)"}])


def test_an_input_parameter_the_command_does_not_declare_is_refused(estate):
    """The runner writes the DECLARE from `parameters`; without the entry the SQL has no @payload."""
    with pytest.raises(sql_task_admin.SqlTaskAdminError, match="must also appear in parameters"):
        add_command(estate, input_type="python", input={
            "script": "assets/tasks/python/drain.py", "parameter": "rows"},
            parameters=[{"name": "payload", "type": "nvarchar(max)"}])


def test_sql_text_writes_the_file_so_telegram_and_a_shell_take_the_same_road(estate):
    """A task typed into Telegram has no file yet; one written in the repo has nothing to type."""
    outcome = add_command(estate, sql_name="Typed in a chat", script_path=None,
                          sql_text="SELECT GETDATE();")
    written = estate / outcome["script_written"]
    assert written.read_text(encoding="utf-8") == "SELECT GETDATE();\n"
    assert outcome["files_written"][0] == outcome["script_written"], "the file is written first"


def test_two_typed_tasks_get_two_files_rather_than_one_overwriting_the_other(estate):
    """The derived name carries the sql_id, so the second task cannot land on the first's file."""
    first = add_command(estate, sql_name="Typed in a chat", script_path=None, sql_text="SELECT 1;")
    second = add_command(estate, sql_name="Typed in a chat", script_path=None, sql_text="SELECT 2;")
    assert first["script_written"] != second["script_written"]
    assert (estate / first["script_written"]).read_text(encoding="utf-8") == "SELECT 1;\n"


def test_sql_text_does_not_overwrite_a_named_file_unless_replace_is_asked_for(estate):
    """Naming `script_path` with text is how a task is re-edited; silently was how one was lost."""
    with pytest.raises(sql_task_admin.SqlTaskAdminError, match="already exists"):
        add_command(estate, sql_text="SELECT 2;",
                    script_path="assets/tasks/sqlserver/summary.sql")
    add_command(estate, sql_text="SELECT 2;", replace=True,
                script_path="assets/tasks/sqlserver/summary.sql")
    assert (estate / "assets/tasks/sqlserver/summary.sql").read_text(encoding="utf-8") == "SELECT 2;\n"


def test_a_second_command_on_the_same_id_is_refused_unless_replace_is_asked_for(estate):
    add_command(estate)
    with pytest.raises(sql_task_admin.SqlTaskAdminError, match="already registered"):
        add_command(estate, sql_id=1)
    outcome = add_command(estate, sql_id=1, sql_name="Renamed", replace=True)
    assert outcome["replaced"] is True
    assert len(read(estate, "sql_commands.json")["sql_commands"]) == 1, "replaced, not appended"


def test_a_target_that_names_no_login_is_refused_and_nothing_is_written(estate):
    """2.7.0.28 (the operator, 2026-12-21: no fallback in dbabrain): the target names the login its task runs with. It
    used to be written without one and run with its instance's default - a login nobody chose for the task."""
    add_command(estate)
    with pytest.raises(sql_task_admin.SqlTaskAdminError, match="credential_name is required"):
        add_target(estate, credential_name="")
    assert read(estate, "sql_targets.json")["sql_targets"] == []


def test_a_target_for_a_command_that_does_not_exist_is_refused(estate):
    """It would be a row the runner never reads, and nothing else would ever say so."""
    with pytest.raises(sql_task_admin.SqlTaskAdminError, match="no SQL command with sql_id"):
        add_target(estate, sql_id=99)


def test_a_target_number_already_taken_is_refused_unless_replace_is_asked_for(estate):
    add_command(estate)
    add_target(estate)
    with pytest.raises(sql_task_admin.SqlTaskAdminError, match="already has target_no"):
        add_target(estate, target_no=1)
    outcome = add_target(estate, target_no=1, database_name="PAYROLL_Other", replace=True)
    assert outcome["replaced"] is True
    assert len(read(estate, "sql_targets.json")["sql_targets"]) == 1


def test_a_target_inherits_the_command_db_type_rather_than_asking_again(estate):
    add_command(estate)
    add_target(estate)
    target = read(estate, "sql_targets.json")["sql_targets"][0]
    assert target["db_type"] == "sqlserver"


def test_manual_only_is_the_repeat_interval_the_scheduler_skips(estate):
    add_command(estate)
    outcome = add_target(estate, manual_only=True)
    assert outcome["manual_only"] is True
    assert outcome["repeat_interval"] == -1


def test_a_target_writes_the_notify_object_in_its_canonical_nested_form(estate):
    """A half-migrated file is how a convention rots - `add_sql_task` says the same."""
    add_command(estate)
    add_target(estate, logging_on_run=False, alert_on_error=True)
    target = read(estate, "sql_targets.json")["sql_targets"][0]
    assert target["notify"]["logging_on_run"]["enabled"] is False
    assert target["notify"]["alert_on_error"]["enabled"] is True
    assert "logging_on_run" not in target, "never the old top-level spelling"


def test_a_target_whose_request_names_no_chat_points_at_nothing_and_says_so(estate):
    """ORD 535 F14 (2026-12-14): the SQL task guide's request switches the alerts on and names no chat, and the
    registrar wrote `logging` / `error` for it - levels a new install has no group for - so the node that followed
    the guide failed `check-references` with two DANGLING pointers it never wrote. The operator: no fallback, no
    example value. The target names no chat, the answer says which stream is not sent, and nothing dangles."""
    from dbabrain.lib import config_references

    rules = Path(__file__).resolve().parents[2] / "data" / config_references.FILENAME
    if not rules.is_file():
        rules = rules.with_name(config_references.FILENAME.replace(".json", ".example.json"))
    data = estate / "data"
    (data / config_references.FILENAME).write_bytes(rules.read_bytes())
    for name, payload in {
        "db_instances.json": {"db_instances": [whole("db_instance", {"server_id": "ACME-192-0-2-111",
                                                                     "db_type": "sqlserver", "active": True})]},
        # The login the target names (2.7.0.28), held, so only the chats are left to dangle.
        "users.json": {"database_credentials": [whole("database_credential_group", {
            "server_id": "ACME-192-0-2-111",
            "credentials": [whole("database_credential", {"credential_name": "sqlserver_payroll_task"})]})],
            "remote_credentials": []},
        "restore_config.json": {"backup_restore": {"backups": [], "restores": []}},
        "telegram_groups.json": {"telegram_groups": []},
        "telegram_config.json": {"level_chat_map": {}},
    }.items():
        (data / name).write_text(json.dumps(payload), encoding="utf-8")
    add_command(estate)

    outcome = add_target(estate, logging_on_run=False, alert_on_error=True)

    notify = read(estate, "sql_targets.json")["sql_targets"][0]["notify"]
    assert notify["logging_on_run"]["telegram_chat"] == "" and notify["alert_on_error"]["telegram_chat"] == ""
    assert notify["alert_on_error"]["enabled"] is True, "the switch is what the request said"
    assert len(outcome["warnings"]) == 1 and outcome["warnings"][0].startswith("alert_on_error is on but names no chat")
    result = config_references.check(data)
    assert result["dangling"] == [], result["dangling"]


def test_a_chat_the_request_names_is_the_chat_written(estate):
    """The other half: a named level is written as named, and no warning is raised for it."""
    add_command(estate)

    outcome = add_target(estate, logging_chat="sql", error_chat="sql")

    notify = read(estate, "sql_targets.json")["sql_targets"][0]["notify"]
    assert notify["logging_on_run"]["telegram_chat"] == "sql" == notify["alert_on_error"]["telegram_chat"]
    assert outcome["warnings"] == []


# --------------------------------------------------------------------------- #
# The engine: a valid engine for the estate is not automatically a runnable one
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("db_type", ["mysql"])
def test_an_engine_no_task_can_run_on_is_refused_at_registration(estate, db_type):
    """What this cost, on the node where it costs most.

    On 2026-09-21 three probe tasks were registered with ``db_type: "postgresql"`` on a soak node.
    `sql-command-add` accepted them, `check-references` passed them, and nothing said a word until
    the first one came due nine hours later and errored ``Unsupported db_type: postgresql``. The
    engine is a perfectly valid one for this estate — metrics collect from it and backup_restore
    backs it up — so the wide vocabulary was right and the narrow question was simply never asked.
    PostgreSQL itself became runnable on 2026-09-25; MySQL is the engine this still guards.
    """
    with pytest.raises(sql_task_admin.SqlTaskAdminError) as raised:
        add_command(estate, db_type=db_type)

    message = str(raised.value)
    assert db_type in message
    # The message has to say the engine is not *wrong*, only not runnable - otherwise its reader
    # goes looking for a typo in an inventory that is correct.
    assert "sqlserver" in message and "oracle" in message
    assert "first run" in message


def test_the_refusal_writes_nothing(estate):
    """A registration that half-applied would leave a script file with no command pointing at it."""
    with pytest.raises(sql_task_admin.SqlTaskAdminError):
        add_command(estate, db_type="mysql")

    commands = json.loads((estate / "data" / "sql_commands.json").read_text(encoding="utf-8"))
    assert commands["sql_commands"] == []
    assert not (estate / "assets" / "tasks" / "mysql").exists()


def test_the_registrar_and_the_runner_read_the_same_tuple():
    """The wiring, not the behaviour. Two literals spelling the same pair is how they drifted the
    first time: the runner has always refused postgresql and the registrar has always accepted it.
    """
    import importlib
    import inspect

    from conftest import SQL_RUNNER_MODULES
    from dbabrain.lib.sql_access import SQL_TASK_DB_TYPES

    assert SQL_TASK_DB_TYPES == ("sqlserver", "oracle", "postgresql")
    # The runner is five modules since 2026-10-03 (Q11); the check reads all of them, so a literal
    # pair cannot come back in whichever one a later edit touches.
    source = "".join(inspect.getsource(importlib.import_module(f"dbabrain.sql_tasks.{name}"))
                     for name in SQL_RUNNER_MODULES)
    assert "sql_access.SQL_TASK_DB_TYPES" in source
    assert '{"sqlserver", "oracle"}' not in source
