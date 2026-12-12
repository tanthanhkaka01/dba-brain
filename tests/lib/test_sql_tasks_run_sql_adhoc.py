"""`sql_tasks run-sql-adhoc` - SQL that is not a task, the login resolved by the app, nothing kept unasked.

Reading one server's DMVs by hand took `common.cli run-sql` and a scratch wrapper: `run-sql` reads no
secret store (rules R09), so the wrapper decrypted the password itself. A script is a missing command,
and this one belongs to an app - the way a task's run does: the app finishes the request from `data/`
and calls `run-sql` over the transport, the password on stdin.

What is held here, with no database: the request is refused rather than half-read (a misspelt
`comit` would roll back what the operator meant to keep and still say success); a read is rolled back
and asks nobody; a write asks one typed `yes` first and runs nothing when refused; `run-sql`'s answer
reaches the caller as `run-sql` gave it; a rehearsal never shows the password.
"""

from __future__ import annotations

import json
import sys

import pytest

from dbabrain.lib import common_cli as lib_common_cli
from dbabrain.lib.data_sources import request_fill
from dbabrain.sql_tasks import adhoc, runner
from dbabrain.transport import common_cli
from dbabrain.transport.process import ProcessResult

SERVER = "ACME-192-0-2-10-MSSQL-1433"
PASSWORD = "s3cret-not-for-stdout"


@pytest.fixture
def calls(monkeypatch):
    """The transport faked: `authorize` answers as the test sets it, `run-sql` answers an envelope."""
    seen: dict = {"spawn": [], "authorize": [], "authorized": True}

    def fill(command, request, **_kwargs):
        filled = dict(request)
        if command == "run-sql":
            filled["connection"] = {"db_type": "sqlserver", "host": "192.0.2.10", "port": 1433,
                                    "username": "dba", "password": PASSWORD}
        return filled

    def run_allowing_failure(command, request, **_kwargs):
        assert command == "authorize"
        seen["authorize"].append(request)
        if seen["authorized"]:
            return True, {"gates": [{"name": "confirm", "status": "OK"}]}, ""
        return False, {"gates": [{"name": "confirm", "status": "FAIL", "detail": "not confirmed"}]}, ""

    def spawn(command, request, **_kwargs):
        seen["spawn"].append((command, request))
        return ProcessResult(returncode=0, stderr="",
                             stdout='{"success": true, "operation": "run-sql"}\n'), ""

    monkeypatch.setattr(request_fill, "fill_request", fill)
    monkeypatch.setattr(common_cli, "run_allowing_failure", run_allowing_failure)
    monkeypatch.setattr(common_cli, "spawn", spawn)
    return seen


def _run(capsys, request: dict, *, dry_run: bool = False, tmp_path=None) -> tuple[int, str, str]:
    code = adhoc.main(json.dumps(request), data_dir=tmp_path, dry_run=dry_run)
    out, err = capsys.readouterr()
    return code, out, err


# --------------------------------------------------------------------------- #
# The request: everything named, nothing guessed
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("request_, reason", [
    ({"server_id": SERVER, "sql_text": "UPDATE t SET x = 1", "comit": True}, "unknown field"),
    ({"sql_text": "SELECT 1"}, "server_id is required"),
    ({"server_id": SERVER}, "exactly one of sql_text and sql_file"),
    ({"server_id": SERVER, "sql_text": "SELECT 1", "sql_file": "q.sql"}, "exactly one"),
    ({"server_id": SERVER, "sql_text": "SELECT 1", "commit": "true"}, "true or false"),
])
def test_a_request_that_cannot_be_read_as_written_is_refused(request_, reason):
    with pytest.raises(adhoc.AdhocRequestError, match=reason):
        adhoc.checked(request_)


def test_the_sql_file_is_read_by_the_app_so_run_sql_receives_the_whole_of_what_runs(tmp_path):
    (tmp_path / "q.sql").write_text("SELECT name FROM sys.databases;", encoding="utf-8")

    request = adhoc.checked({"server_id": SERVER, "sql_file": "@q.sql"}, cwd=tmp_path)

    assert request["sql_text"] == "SELECT name FROM sys.databases;"
    assert "sql_file" not in request


def test_a_dash_for_sql_file_reads_the_sql_from_stdin_as_it_is(tmp_path):
    """Claude bench S04/S05 (2026-12-02): an agent in Git Bash had to escape SQL into JSON or write it to a
    /tmp path Windows Python cannot open; on stdin the SQL needs neither."""
    sql = "SELECT N'it''s' AS a, \"b\" = 1\nGO\nSELECT 2"
    request = adhoc.checked({"server_id": SERVER, "sql_file": "-"}, cwd=tmp_path, read_stdin=lambda: sql)

    assert request["sql_text"] == sql and "sql_file" not in request


def test_a_dash_for_sql_file_is_refused_when_stdin_carries_the_request_or_holds_nothing(tmp_path):
    with pytest.raises(adhoc.AdhocRequestError, match="already carries the request"):
        adhoc.checked({"server_id": SERVER, "sql_file": "-"}, cwd=tmp_path, read_stdin=None)
    with pytest.raises(adhoc.AdhocRequestError, match="held no SQL"):
        adhoc.checked({"server_id": SERVER, "sql_file": "-"}, cwd=tmp_path, read_stdin=lambda: " \n")


@pytest.mark.skipif(sys.platform != "win32", reason="a Git Bash path is a Windows-only confusion")
def test_a_git_bash_path_that_windows_cannot_open_says_how_to_send_the_sql(tmp_path):
    with pytest.raises(adhoc.AdhocRequestError, match='cygpath -w.*"sql_file": "-"'):
        adhoc.checked({"server_id": SERVER, "sql_file": "/tmp/no-such-dir/q.sql"}, cwd=tmp_path)


def test_an_empty_or_missing_sql_file_is_refused(tmp_path):
    (tmp_path / "empty.sql").write_text("  \n", encoding="utf-8")
    with pytest.raises(adhoc.AdhocRequestError, match="is empty"):
        adhoc.checked({"server_id": SERVER, "sql_file": "empty.sql"}, cwd=tmp_path)
    with pytest.raises(adhoc.AdhocRequestError, match="sql_file"):
        adhoc.checked({"server_id": SERVER, "sql_file": "missing.sql"}, cwd=tmp_path)


def test_the_run_sql_request_states_the_rollback_and_passes_run_sqls_own_options():
    built = adhoc.run_sql_request(adhoc.checked({
        "server_id": SERVER, "database": "master", "credential_name": "lab_sa",
        "sql_text": "SELECT 1", "format": "csv", "max_rows": 10, "timeout_seconds": 5,
        "confirm": "yes", "reason": "reading", "assume_yes": False,
    }))

    assert built == {"target": SERVER, "sql_text": "SELECT 1", "database_name": "master",
                     "credential_name": "lab_sa", "commit": False, "autocommit": False,
                     "format": "csv", "max_rows": 10, "timeout_seconds": 5}


# --------------------------------------------------------------------------- #
# A read, a write, a refusal
# --------------------------------------------------------------------------- #
def test_a_read_asks_nobody_and_answers_with_run_sqls_own_answer(calls, capsys, tmp_path):
    code, out, _err = _run(capsys, {"server_id": SERVER, "sql_text": "SELECT 1"}, tmp_path=tmp_path)

    assert code == 0
    # run-sql's answer, on one line for a reader that is not a terminal (answer_text).
    assert out == '{"success":true,"operation":"run-sql"}\n'
    assert calls["authorize"] == []
    [(command, request)] = calls["spawn"]
    assert command == "run-sql"
    assert request["commit"] is False and request["autocommit"] is False
    assert request["connection"]["password"] == PASSWORD


@pytest.mark.parametrize("flag", ["commit", "autocommit"])
def test_a_write_asks_for_one_typed_yes_before_anything_runs(calls, capsys, tmp_path, flag):
    code, _out, _err = _run(capsys, {"server_id": SERVER, "sql_text": "UPDATE t SET x = 1",
                                     flag: True, "confirm": "yes"}, tmp_path=tmp_path)

    assert code == 0
    [gate] = calls["authorize"]
    assert gate["operation"] == "run-sql-adhoc"
    assert gate["target_id"] == SERVER
    assert gate["confirm"] == "yes"
    assert len(calls["spawn"]) == 1


def test_a_refused_write_runs_nothing(calls, capsys, tmp_path):
    calls["authorized"] = False

    code, out, _err = _run(capsys, {"server_id": SERVER, "sql_text": "DELETE FROM t",
                                    "commit": True, "confirm": True}, tmp_path=tmp_path)
    answer = json.loads(out)

    assert code == 1
    assert calls["spawn"] == []
    # An answer on stdout like every other, so a caller parsing it reads the refusal.
    assert answer["success"] is False and answer["error_kind"] == "refused"
    assert "Nothing ran" in answer["error"]
    assert calls["authorize"][0]["confirm"] is True, "intent alone - the terminal still asks"


def test_the_write_is_priced_on_the_ladder_of_the_data_dir_the_login_came_from(calls, capsys,
                                                                                monkeypatch, tmp_path):
    dirs = []
    fill = request_fill.fill_request

    def recording(command, request, **kwargs):
        dirs.append((command, kwargs.get("data_dir")))
        return fill(command, request, **kwargs)

    monkeypatch.setattr(request_fill, "fill_request", recording)
    _run(capsys, {"server_id": SERVER, "sql_text": "UPDATE t SET x = 1", "commit": True,
                  "confirm": "yes"}, tmp_path=tmp_path)

    assert dirs == [("run-sql", tmp_path), ("authorize", tmp_path)]


def test_a_sql_file_that_is_not_utf8_is_refused_with_an_answer_not_a_traceback(calls, capsys, tmp_path,
                                                                               monkeypatch):
    (tmp_path / "q.sql").write_bytes("SELECT 'Hà Nội'".encode("utf-16-le"))
    monkeypatch.chdir(tmp_path)

    code, out, _err = _run(capsys, {"server_id": SERVER, "sql_file": "q.sql"}, tmp_path=tmp_path)
    answer = json.loads(out)

    assert code == 1
    assert answer["error_kind"] == "request" and "sql_file" in answer["error"]
    assert calls["spawn"] == []


def test_a_rehearsal_resolves_the_login_but_never_shows_the_password(calls, capsys, tmp_path):
    code, out, _err = _run(capsys, {"server_id": SERVER, "sql_text": "UPDATE t SET x = 1",
                                    "commit": True}, dry_run=True, tmp_path=tmp_path)

    assert code == 0
    assert PASSWORD not in out
    shown = json.loads(out)
    assert shown["writes"] is True
    assert shown["request"]["connection"]["password"] == "***"
    assert calls["spawn"] == [] and calls["authorize"] == []


def test_a_request_that_is_not_an_object_answers_the_envelope(calls, capsys, tmp_path):
    code = adhoc.main("[1, 2]", data_dir=tmp_path)
    answer = json.loads(capsys.readouterr().out)

    assert code == 1
    assert answer["success"] is False and answer["error_kind"] == "request"
    assert calls["spawn"] == []


def test_the_password_travels_on_stdin_never_on_the_command_line():
    spec = lib_common_cli.build_command("run-sql", {"connection": {"password": PASSWORD}})

    assert PASSWORD not in " ".join(spec.argv)
    assert PASSWORD.encode() in spec.stdin


def test_the_runner_routes_the_command_without_opening_the_store(calls, capsys, monkeypatch):
    def no_store(*_args, **_kwargs):
        raise AssertionError("run-sql-adhoc opened the runtime store")

    def no_config(*_args, **_kwargs):
        raise OSError("no configuration in this test")

    monkeypatch.setattr(runner.DbaBrainStore, "from_config", no_store)
    # The log line is not what runs the SQL: without a configuration the run still goes ahead.
    monkeypatch.setattr(runner, "load_config", no_config)

    code = runner.main(["run-sql-adhoc", json.dumps({"server_id": SERVER, "sql_text": "SELECT 1"})])

    assert code == 0
    assert len(calls["spawn"]) == 1
    assert "no log for this run" in capsys.readouterr().err


# --------------------------------------------------------------------------- #
# What a write costs
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("relative", ["dbabrain/common/catalogue/emergency_operations.json",
                                      "data/emergency_operations.example.json"])
def test_every_shipped_ladder_prices_a_write_at_one_typed_yes(relative):
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / relative
    operations = json.loads(path.read_text(encoding="utf-8-sig"))["operations"]

    assert operations[adhoc.WRITE_OPERATION]["level"] == 50


# --------------------------------------------------------------------------- #
# The second answer (1.403)
# --------------------------------------------------------------------------- #
# A ladder that does not price run-sql-adhoc prices it at the strictest: two answers, the target typed
# back. The request refused `confirm_target` as an unknown field, so off a terminal such a write could
# never be answered - on the worker (whose ladder lacked the entry) every hand write was refused,
# 2026-11-17. The gate already read the field; the request now carries it there.
def test_the_targets_id_typed_back_reaches_the_gate_with_the_yes(calls, capsys, tmp_path):
    code, _out, _err = _run(capsys, {"server_id": SERVER, "sql_text": "UPDATE t SET x = 1", "commit": True,
                                     "confirm": "yes", "confirm_target": f" {SERVER} "}, tmp_path=tmp_path)
    assert code == 0
    [gate] = calls["authorize"]
    assert (gate["confirm"], gate["confirm_target"]) == ("yes", SERVER)


def test_without_it_the_gate_is_asked_with_no_second_answer(calls, capsys, tmp_path):
    _run(capsys, {"server_id": SERVER, "sql_text": "UPDATE t SET x = 1", "commit": True, "confirm": "yes"},
         tmp_path=tmp_path)
    assert "confirm_target" not in calls["authorize"][0]


def test_a_second_answer_that_is_not_text_is_refused():
    with pytest.raises(adhoc.AdhocRequestError, match="confirm_target must be a string"):
        adhoc.checked({"server_id": SERVER, "sql_text": "UPDATE t SET x = 1", "commit": True,
                       "confirm": "yes", "confirm_target": True})


# --------------------------------------------------------------------------- #
# login os (G-19): the host's OS user, for one run
# --------------------------------------------------------------------------- #
def test_login_os_asks_run_sql_for_the_host_route_and_nothing_of_where_the_host_is():
    """ORD 504 ran every step that needed rights as sqlcmd -E inside run-cmd-adhoc; the route is named here, the host
    and its login stay the inventory's."""
    built = adhoc.run_sql_request(adhoc.checked({"server_id": SERVER, "sql_text": "SELECT 1", "login": "os",
                                                 "run_as": "oracle"}))

    assert built["sql_access"] == {"method": "host", "login": "os", "run_as": "oracle"}
    assert "access" not in built and "connection" not in built


def test_the_stored_login_stays_the_default():
    assert "sql_access" not in adhoc.run_sql_request(adhoc.checked({"server_id": SERVER, "sql_text": "SELECT 1"}))


@pytest.mark.parametrize("request_, reason", [
    ({"login": "windows"}, "login is database or os"),
    ({"run_as": "oracle"}, "only with login os"),
    ({"login": "os", "run_as": ""}, "only with login os"),
    ({"login": "os", "credential_name": "dba"}, "no credential_name is used"),
])
def test_a_login_that_cannot_be_read_as_written_is_refused(request_, reason):
    with pytest.raises(adhoc.AdhocRequestError, match=reason):
        adhoc.checked({"server_id": SERVER, "sql_text": "SELECT 1", **request_})


# --------------------------------------------------------------------------- #
# check, expect, archive (1.560)
# --------------------------------------------------------------------------- #
# On 10-11/12 about 37 runs against production and UAT went through runner scripts in dba-runbooks with
# their own login, for three things this command lacked: a NOEXEC rehearsal, a guard on the instance as
# well as the database (two instances hold a database called SALES_Prod), and a copy of what ran.
LANDS = {"server_name": "SALES-DB\\SALES", "database_name": "SALES_Prod"}


@pytest.fixture
def lands(calls, monkeypatch):
    """`run-sql` answers the expect probe with `LANDS` and anything else with the plain envelope."""
    def spawn(command, request, **_kwargs):
        calls["spawn"].append((command, request))
        if request["sql_text"] == adhoc.EXPECT_SQL:
            body = {"success": True, "data": {"columns": list(LANDS), "rows": [list(LANDS.values())]}}
            return ProcessResult(returncode=0, stderr="", stdout=json.dumps(body)), ""
        return ProcessResult(returncode=0, stderr="", stdout='{"success": true, "operation": "run-sql"}\n'), ""

    monkeypatch.setattr(common_cli, "spawn", spawn)
    return calls


def test_check_compiles_the_sql_under_noexec_and_keeps_nothing(calls, capsys, tmp_path):
    sql = "CREATE OR ALTER PROCEDURE dbo.p AS SELECT 1\nGO\nUPDATE t SET x = 1"
    code, _out, _err = _run(capsys, {"server_id": SERVER, "sql_text": sql, "check": True}, tmp_path=tmp_path)

    assert code == 0 and calls["authorize"] == []
    [(_command, request)] = calls["spawn"]
    # NOEXEC in its own batch, so the CREATE PROCEDURE that opens the script is still first in its own.
    assert request["sql_text"] == f"SET NOEXEC ON;\nGO\n{sql}\nGO\nSET NOEXEC OFF;\n"
    assert request["commit"] is False and request["autocommit"] is False


@pytest.mark.parametrize("flag", ["commit", "autocommit"])
def test_a_check_that_would_keep_what_it_changed_is_refused(flag):
    with pytest.raises(adhoc.AdhocRequestError, match="cannot commit or autocommit"):
        adhoc.checked({"server_id": SERVER, "sql_text": "UPDATE t SET x = 1", "check": True, flag: True})


def test_check_and_expect_on_another_engine_are_refused_and_nothing_runs(calls, capsys, tmp_path, monkeypatch):
    monkeypatch.setattr(request_fill, "fill_request",
                        lambda command, request, **_k: {**request, "connection": {"db_type": "postgresql"}})
    for asked in ({"check": True}, {"expect": {"database": "app"}}):
        code, out, _err = _run(capsys, {"server_id": SERVER, "sql_text": "SELECT 1", **asked}, tmp_path=tmp_path)
        assert code == 1 and "SQL Server's" in json.loads(out)["error"]
    assert calls["spawn"] == []


@pytest.mark.parametrize("expect", [{}, {"host": "x"}, {"database": ""}, {"database": 1}, "SALES_Prod"])
def test_an_expect_that_cannot_be_read_as_written_is_refused(expect):
    with pytest.raises(adhoc.AdhocRequestError, match="expect is an object"):
        adhoc.checked({"server_id": SERVER, "sql_text": "SELECT 1", "expect": expect})


def test_expect_reads_where_the_sql_lands_first_and_then_runs_it(lands, capsys, tmp_path):
    code, _out, _err = _run(capsys, {"server_id": SERVER, "sql_text": "SELECT 1", "format": "csv",
                                     "expect": {"server_name": "sales-db\\sales", "database": "SALES_PROD"}},
                            tmp_path=tmp_path)

    assert code == 0
    [(_c1, probe), (_c2, run)] = lands["spawn"]
    # The probe rides the same connection, rolled back, and without the run's own rendering.
    assert probe["sql_text"] == adhoc.EXPECT_SQL and probe["commit"] is False and "format" not in probe
    assert probe["connection"] == run["connection"]
    assert run["sql_text"] == "SELECT 1"


@pytest.mark.parametrize("expect", [{"server_name": "SALES-DB"}, {"database": "SALES_Testing"}])
def test_a_wrong_instance_or_database_runs_nothing_and_is_never_asked_about(lands, capsys, tmp_path, expect):
    """100.111 holds a database called SALES_Prod too: the instance's name is what tells them apart."""
    code, out, _err = _run(capsys, {"server_id": SERVER, "sql_text": "UPDATE t SET x = 1", "commit": True,
                                    "confirm": "yes", "expect": expect}, tmp_path=tmp_path)
    answer = json.loads(out)

    assert code == 1 and answer["error_kind"] == "refused" and "Nothing ran" in answer["error"]
    assert [request["sql_text"] for _c, request in lands["spawn"]] == [adhoc.EXPECT_SQL]
    assert lands["authorize"] == []


def test_each_run_leaves_its_sql_and_answer_in_one_file_and_never_the_login(lands, capsys, tmp_path):
    archive_dir = tmp_path / "archive"
    code = adhoc.main(json.dumps({"server_id": SERVER, "database": "SALES_Prod", "sql_text": "UPDATE t SET x = 1",
                                  "check": True, "reason": "ORD 525", "expect": {"database": "SALES_Prod"}}),
                      data_dir=tmp_path, archive_dir=archive_dir)
    capsys.readouterr()

    [kept] = archive_dir.iterdir()
    record = json.loads(kept.read_text(encoding="utf-8"))
    assert code == 0 and kept.name.endswith(f"_{SERVER}_check.json")
    assert (record["mode"], record["reason"], record["returncode"]) == ("check", "ORD 525", 0)
    assert record["sql_text"] == "UPDATE t SET x = 1" and record["sql_sent"].startswith("SET NOEXEC ON;")
    assert record["found"] == {"server_name": LANDS["server_name"], "database": "SALES_Prod"}
    assert '"operation": "run-sql"' in record["answer"]
    assert PASSWORD not in kept.read_text(encoding="utf-8")


def test_a_refused_expect_is_archived_and_no_folder_set_keeps_nothing(lands, capsys, tmp_path):
    archive_dir = tmp_path / "archive"
    adhoc.main(json.dumps({"server_id": SERVER, "sql_text": "SELECT 1", "expect": {"database": "other"}}),
               data_dir=tmp_path, archive_dir=archive_dir)
    adhoc.main(json.dumps({"server_id": SERVER, "sql_text": "SELECT 1"}), data_dir=tmp_path)
    capsys.readouterr()

    [kept] = archive_dir.iterdir()
    assert "database is 'SALES_Prod', expected 'other'" in json.loads(kept.read_text(encoding="utf-8"))["refused"]


def test_the_archive_folder_is_read_from_config_json_relative_to_it(tmp_path):
    from dbabrain.lib import config

    assert config._sql_adhoc_archive_dir({}, base_dir=tmp_path) is None
    assert config._sql_adhoc_archive_dir({"sql_adhoc_archive_dir": ""}, base_dir=tmp_path) is None
    assert config._sql_adhoc_archive_dir({"sql_adhoc_archive_dir": "runtime/a"}, base_dir=tmp_path) == \
        tmp_path / "runtime" / "a"
    with pytest.raises(ValueError, match="sql_adhoc_archive_dir"):
        config._sql_adhoc_archive_dir({"sql_adhoc_archive_dir": 5}, base_dir=tmp_path)
