"""What it costs to authorize a destructive action, and that the cost cannot be skipped.

These are the commands that exist so a DBA does not have to reach a workstation during an
incident: restart a host, shrink a log that filled its volume, kill the session holding an estate
hostage, start the job that fixes it. Reachable from a phone is the point, and it is also the
risk — the confirmation is the only thing between a Telegram message and a production restart.

Two properties matter more than the rest and both are silent when wrong:

* a level-100 operation must cost **two** answers, the second one being the target's own id, so a
  payload written for one host cannot be replayed against another;
* an operation nobody remembered to configure must become **harder**, never easier.
"""

import json
from pathlib import Path

import pytest

from dbabrain.common import confirm, sqlserver_emergency
from dbabrain.common.evidence import GateReport
from conftest import shipped_config

OPERATIONS = shipped_config("emergency_operations.json")
TELEGRAM_COMMANDS = shipped_config("telegram_support_commands.json")
TARGET = "ACME-192-0-2-115"


def _report():
    return GateReport("test", target=TARGET)


def _ask(*answers):
    """A terminal that types ``answers`` in order, then nothing."""
    queue = list(answers)
    return lambda prompt: queue.pop(0) if queue else ""


# ---------------------------------------------------------------------------
# The level table
# ---------------------------------------------------------------------------


def test_an_operation_missing_from_the_table_gets_the_strictest_answer_not_the_weakest():
    """A command added to the CLI and forgotten in the config must become harder to run.

    The opposite default — unknown means unguarded — is how a destructive command ships with no
    confirmation at all and nobody notices until it is used.
    """
    rules = confirm.load_operation("some-command-added-next-year")
    assert (rules["level"], rules["confirmations"]) == (100, 2)


def test_an_unreadable_table_still_refuses_rather_than_waves_through(tmp_path):
    broken = tmp_path / "emergency_operations.json"
    broken.write_text("{ this is not json", encoding="utf-8")

    assert confirm.load_operation("shrink-log", path=broken)["confirmations"] == 2


# ---------------------------------------------------------------------------
# The gate
# ---------------------------------------------------------------------------
def test_intent_alone_is_not_authorization():
    """`confirm: true` says the payload meant it. It does not say a human saw this target."""
    report = _report()
    assert confirm.require_confirmation(
        report, {}, operation="shrink-log", target=TARGET, interactive=True,
        input_fn=_ask("yes"),
    ) is False
    assert report.facts["authorization"]["authorized"] is False


def test_one_yes_authorizes_a_level_50_operation():
    report = _report()
    assert confirm.require_confirmation(
        report, {"confirm": True}, operation="shrink-log", target=TARGET,
        interactive=True, input_fn=_ask("yes"), confirmations=1,
    ) is True
    assert report.facts["authorization"]["confirmations"] == 1


def test_a_level_100_operation_is_not_authorized_by_saying_yes_twice():
    """The second answer is the target's id, precisely so it cannot be muscle memory."""
    report = _report()
    assert confirm.require_confirmation(
        report, {"confirm": True}, operation="host-restart", target="a label",
        interactive=True, input_fn=_ask("yes", "yes"),
        confirmations=2, challenge=TARGET,
    ) is False
    assert "aborted at confirmation 2 of 2" in report.gates[-1].detail


def test_a_level_100_operation_is_authorized_by_typing_the_target_id():
    report = _report()
    assert confirm.require_confirmation(
        report, {"confirm": True}, operation="host-restart", target="a label",
        interactive=True, input_fn=_ask("yes", TARGET),
        confirmations=2, challenge=TARGET,
    ) is True
    assert report.facts["authorization"]["confirmations"] == 2


def test_a_payload_written_for_one_host_is_refused_by_another():
    """The replay case this exists for: the same JSON, aimed somewhere else.

    Whoever typed the id typed the id of the host they were looking at. Against a different
    target the answer no longer matches, and nothing runs.
    """
    payload = {"confirm": "yes", "confirm_target": "ACME-192-0-2-115"}
    report = _report()

    assert confirm.require_confirmation(
        report, payload, operation="host-restart", target="the OTHER host",
        interactive=False, confirmations=2, challenge="ACME-192-0-2-253",
    ) is False
    assert report.facts["authorization"]["expected"] == "ACME-192-0-2-253"


# ---------------------------------------------------------------------------
# Answers that arrive from somewhere other than a terminal
# ---------------------------------------------------------------------------
def test_answers_carried_in_the_request_authorize_without_a_terminal():
    """How a human answers from a phone: the Telegram processor asks, and forwards the replies.

    It must not need a tty — there is none — and it must not need `assume_yes`, which would
    record the run as unattended when a person actually answered.
    """
    report = _report()
    assert confirm.require_confirmation(
        report,
        {"confirm": "yes", "confirm_target": TARGET,
         "authorized_by": {"channel": "telegram", "user_id": "42"}},
        operation="host-restart", target="label", interactive=False,
        confirmations=2, challenge=TARGET,
    ) is True

    authorization = report.facts["authorization"]
    assert authorization["answered_by"] == ["request", "request"]
    assert authorization["channel"] == "telegram"


def test_a_bare_true_is_intent_only_so_a_terminal_run_still_asks():
    asked = []
    confirm.require_confirmation(
        _report(), {"confirm": True}, operation="shrink-log", target=TARGET,
        interactive=True, input_fn=lambda prompt: asked.append(prompt) or "yes",
    )
    assert len(asked) == 1, "a boolean must not count as the typed answer"


def test_without_a_terminal_and_without_answers_the_operation_names_what_is_missing():
    report = _report()
    assert confirm.require_confirmation(
        report, {"confirm": True}, operation="host-restart", target=TARGET,
        interactive=False, confirmations=2, challenge=TARGET,
    ) is False
    assert "'confirm'" in report.gates[-1].detail


def test_unattended_automation_is_recorded_as_unattended():
    """`assume_yes` stays available and stays honest: the evidence must not read like a person."""
    report = _report()
    assert confirm.require_confirmation(
        report, {"confirm": True, "assume_yes": True}, operation="host-restart",
        target=TARGET, interactive=False, confirmations=2, challenge=TARGET,
    ) is True
    assert report.facts["authorization"]["by"] == "assume_yes"


# ---------------------------------------------------------------------------
# The operations themselves
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["SALESDB; DROP DATABASE X", "a'b", "[weird]", "", "x" * 200])
def test_object_names_that_are_not_plain_names_are_refused_before_any_connection(name):
    """These values reach T-SQL. Quoting is applied too, but the narrow gate is what makes the
    quoting provably sufficient — and it fails before the target is even resolved."""
    with pytest.raises(sqlserver_emergency.EmergencyError):
        sqlserver_emergency._require_name(name, "database")


def test_shrinking_to_zero_cannot_be_asked_for_by_omission():
    """A missing size must fail, not default. A log shrunk "to 0" grows straight back."""
    with pytest.raises(sqlserver_emergency.EmergencyError, match="size_mb is required"):
        sqlserver_emergency.shrink_log({"target": TARGET, "database": "SALESDB"})


def test_system_sessions_are_not_killable():
    with pytest.raises(sqlserver_emergency.EmergencyError, match="system session"):
        sqlserver_emergency.kill_spid({"target": TARGET, "spid": 16})


# ---------------------------------------------------------------------------
# Other engines (ORD 516, E4 - 2026-12-08)
# ---------------------------------------------------------------------------
# The look and the kill were run on PostgreSQL 16, Oracle 23ai Free and MySQL 8.4 labs: a session holding a row with
# a second waiting on it, the holder found with its blocked count, the engine's own session (checkpointer, a
# BACKGROUND process, event_scheduler) found with its kind, and the holder killed - the waiter then went on.
def _on(engine):
    return {"target": TARGET, "connection": {"db_type": engine}}


@pytest.mark.parametrize(("engine", "why"), [("postgresql", "WAL"), ("oracle", "redo"), ("mysql", "binary logs")])
def test_a_log_shrink_on_another_engine_says_why_it_has_none_before_connecting(engine, why):
    """Before, the T-SQL went to the engine, which answered with its own syntax error."""
    with pytest.raises(sqlserver_emergency.EmergencyError, match=f"this target is {engine}.*{why}"):
        sqlserver_emergency.shrink_log({**_on(engine), "database_name": "app", "size_mb": 100})


@pytest.mark.parametrize(("engine", "why"), [("postgresql", "pg_cron has no run-now"),
                                             ("mysql", "a MySQL event has no run-now")])
def test_a_job_start_on_an_engine_without_a_run_now_is_refused_naming_it(engine, why):
    """SQL Server's Agent and Oracle's scheduler start a job now (Oracle since E5, in job_control); pg_cron and MySQL
    events have no run-now."""
    with pytest.raises(sqlserver_emergency.EmergencyError, match=f"Oracle \\(its scheduler\\); this target is "
                                                                 f"{engine} - {why}"):
        sqlserver_emergency.start_job({**_on(engine), "job_name": "nightly"})


def test_an_oracle_job_start_is_handed_to_job_control(monkeypatch):
    monkeypatch.setattr(sqlserver_emergency.job_control, "start_job", lambda request, echo=None: {"handed": request})
    assert sqlserver_emergency.start_job({**_on("oracle"), "job_name": "NIGHTLY"})["handed"]["job_name"] == "NIGHTLY"


def test_a_kill_on_an_engine_it_does_not_reach_is_refused_naming_it():
    with pytest.raises(sqlserver_emergency.EmergencyError, match="this target is db2"):
        sqlserver_emergency.kill_spid({**_on("db2"), "session_id": 700})


def test_session_id_is_the_field_and_spid_its_former_name_still_answered():
    assert sqlserver_emergency._session_id({"session_id": 723}) == 723
    assert sqlserver_emergency._session_id({"spid": "723"}) == 723
    assert sqlserver_emergency._session_id({"session_id": 723, "spid": 723}) == 723
    with pytest.raises(sqlserver_emergency.EmergencyError, match="two sessions"):
        sqlserver_emergency._session_id({"session_id": 723, "spid": 724})
    with pytest.raises(sqlserver_emergency.EmergencyError, match="session_id is required"):
        sqlserver_emergency._session_id({})


class _Cursor:
    def __init__(self, ran):
        self.ran = ran

    def execute(self, sql):
        self.ran.append(sql)


class _Connection:
    def __init__(self, ran):
        self.ran = ran

    def cursor(self):
        return _Cursor(self.ran)

    def close(self):
        pass


def _kill(monkeypatch, engine, look, request, *, answer=(True,)):
    """kill_spid against a session `look` describes; what it ran, and its report."""
    ran = []

    def rows(cursor, sql):
        ran.append(sql)
        if "pg_terminate_backend" in sql:
            return [list(answer)]
        return [look] if look else []

    monkeypatch.setattr(sqlserver_emergency, "_connect",
                        lambda request, database="": ({"server_id": TARGET, "db_type": engine}, _Connection(ran)))
    monkeypatch.setattr(sqlserver_emergency, "_rows", rows)
    monkeypatch.setattr(sqlserver_emergency, "_authorize", lambda *a, **k: True)
    return sqlserver_emergency.kill_spid({**_on(engine), **request}), ran


#: The holder on the labs, in the look's column order.
_HOLDER = {
    "postgresql": ["postgres", "", "ord516-victim", "active", 1, 2, "postgres", 1, 4, "client backend", 0],
    "oracle": ["APP", "0ca2b43a0c18", "sqlplus", "ACTIVE", 1, 4, "APP", 1, 4, "USER", 58125],
    "mysql": ["root", "localhost", "mysql", "Query", 1, 2, "ord516_lab", 1, 4, "root", 0],
}


@pytest.mark.parametrize(("engine", "statement"), [
    ("postgresql", "SELECT pg_terminate_backend(9)"),
    ("oracle", "ALTER SYSTEM KILL SESSION '9,58125' IMMEDIATE"),
    ("mysql", "KILL CONNECTION 9"),
])
def test_each_engine_kills_with_its_own_statement_a_small_id_included(monkeypatch, engine, statement):
    """PostgreSQL pids and MySQL connection ids can be small (9 and 10 on the lab): SQL Server's "50 and under is
    the system's" is SQL Server's alone. Oracle's kill names the serial# the look read, so a reused SID is not hit."""
    report, ran = _kill(monkeypatch, engine, _HOLDER[engine], {"session_id": 9})
    assert report["ok"] and ran[-1] == statement
    assert "blocking=1 session(s)" in report["gates"][0]["detail"]


def test_a_dry_run_names_the_statement_it_would_run_and_runs_nothing_more(monkeypatch):
    report, ran = _kill(monkeypatch, "oracle", _HOLDER["oracle"], {"session_id": 56, "dry_run": True})
    assert report["gates"][-1]["detail"].startswith("would run ALTER SYSTEM KILL SESSION '56,58125' IMMEDIATE")
    assert len(ran) == 1


@pytest.mark.parametrize(("engine", "kind"), [("postgresql", "checkpointer"), ("oracle", "BACKGROUND"),
                                              ("mysql", "event_scheduler"), ("mysql", "system user")])
def test_the_engines_own_sessions_are_not_killed(monkeypatch, engine, kind):
    look = _HOLDER[engine][:9] + [kind, 0]
    report, ran = _kill(monkeypatch, engine, look, {"session_id": 9})
    assert not report["ok"] and "the engine's own" in report["gates"][-1]["detail"] and len(ran) == 1


def test_a_session_that_is_gone_is_not_killed(monkeypatch):
    report, ran = _kill(monkeypatch, "mysql", None, {"session_id": 9})
    assert not report["ok"] and "Nothing was killed" in report["gates"][-1]["detail"] and len(ran) == 1


def test_a_postgresql_terminate_that_answers_false_is_a_failed_kill(monkeypatch):
    report, _ran = _kill(monkeypatch, "postgresql", _HOLDER["postgresql"], {"session_id": 9}, answer=(False,))
    assert not report["ok"] and "answered false" in report["gates"][-1]["detail"]


# ---------------------------------------------------------------------------
# The two config files have to agree
# ---------------------------------------------------------------------------
def test_the_telegram_clearance_matches_the_operation_level():
    """Two files, two questions: `command_type` is who may ask, the level is how hard to confirm.

    They are allowed to be separate — `common` reads no Telegram settings — but an operation that
    costs two confirmations must not be reachable from a chat cleared for level 50.
    """
    levels = json.loads(OPERATIONS.read_bytes().decode("utf-8-sig"))["operations"]
    commands = json.loads(TELEGRAM_COMMANDS.read_bytes().decode("utf-8-sig"))[
        "telegram_support_commands"
    ]
    by_operation = {
        str((entry.get("action_config") or {}).get("emergency_operation") or ""): entry
        for entry in commands
    }

    for operation, rules in levels.items():
        entry = by_operation.get(operation)
        if entry is None:
            continue  # not exposed to Telegram yet; the CLI still enforces the level
        assert int(entry["command_type"]) == int(rules["level"]), (
            f"{operation}: telegram command_type={entry['command_type']} but the operation is "
            f"level {rules['level']}"
        )


# ---------------------------------------------------------------------------
# A statement that was sent, and whose answer was lost
# ---------------------------------------------------------------------------
class _LostUnder(_Cursor):
    """A cursor whose connection goes away under the statement that holds ``word``."""

    def __init__(self, ran, word):
        super().__init__(ran)
        self.word = word

    def execute(self, sql):
        super().execute(sql)
        if self.word in sql:
            raise RuntimeError("Communication link failure")


def _lost(monkeypatch, word, looks, *, reconnects=True):
    """The first connection is lost under ``word``; ``looks`` are the rows read, in turn, over every connection."""
    ran, opened = [], []

    def connect(request, database=""):
        opened.append(database)
        if len(opened) > 1 and not reconnects:
            raise RuntimeError("the server does not answer")
        connection = _Connection(ran)
        connection.cursor = lambda: _LostUnder(ran, word)
        return {"server_id": TARGET, "db_type": "sqlserver"}, connection

    answers = iter(looks)
    monkeypatch.setattr(sqlserver_emergency, "_connect", connect)
    monkeypatch.setattr(sqlserver_emergency, "_rows", lambda cursor, sql: next(answers))
    monkeypatch.setattr(sqlserver_emergency, "_authorize", lambda *a, **k: True)
    return ran, opened


_LOG = [["app_log", 53000.0, 254.0, "L:\\app_log.ldf", "NOTHING", "FULL"]]


def test_a_shrink_whose_connection_is_lost_says_what_the_log_is_now(monkeypatch):
    ran, opened = _lost(monkeypatch, "SHRINKFILE", [_LOG, [[1024.0, 254.0]]])

    report = sqlserver_emergency.shrink_log({**_on("sqlserver"), "database_name": "app", "size_mb": 1024})

    assert report["ok"] is False and opened == ["app", "app"]
    assert "Communication link failure" in report["gates"][-1]["detail"]
    assert "the log is 1,024 MB (it was 53,000 MB)" in report["gates"][-1]["detail"]
    assert report["facts"]["after"] == {"size_mb": 1024.0} and len(ran) == 1


def test_a_shrink_whose_server_does_not_answer_again_says_it_is_not_known(monkeypatch):
    _lost(monkeypatch, "SHRINKFILE", [_LOG], reconnects=False)

    report = sqlserver_emergency.shrink_log({**_on("sqlserver"), "database_name": "app", "size_mb": 1024})

    assert report["ok"] is False and "whether it shrank is not known" in report["gates"][-1]["detail"]


_BEFORE = [[1, "2026-12-23 22:00:00", 0, "2026-12-23 22:10:00"]]


def test_a_job_that_did_start_under_a_lost_connection_is_not_called_failed(monkeypatch):
    """"Failed" about a job that is running has a person start it again the moment it ends."""
    ran, _opened = _lost(monkeypatch, "sp_start_job", [_BEFORE, [[1, "2026-12-24 09:00:01", 1, None]]])

    report = sqlserver_emergency.start_job({**_on("sqlserver"), "job_name": "Nightly backup"})

    assert report["ok"] is True and "started at 2026-12-24 09:00:01" in report["gates"][-1]["detail"]
    assert "Communication link failure" in report["gates"][-1]["detail"] and len(ran) == 1


@pytest.mark.parametrize(("looks", "reconnects", "said"), [
    ([_BEFORE, _BEFORE], True, "has not started (last run 2026-12-23 22:00:00)"),
    ([_BEFORE], False, "whether it started is not known"),
])
def test_a_job_not_seen_to_start_is_a_failure_that_says_what_was_read(monkeypatch, looks, reconnects, said):
    _lost(monkeypatch, "sp_start_job", looks, reconnects=reconnects)

    report = sqlserver_emergency.start_job({**_on("sqlserver"), "job_name": "Nightly backup"})

    assert report["ok"] is False and said in report["gates"][-1]["detail"]


def test_a_log_that_cannot_shrink_says_what_the_server_waits_for(monkeypatch):
    _lost(monkeypatch, "nothing is lost here", [
        [["app_log", 53000.0, 52000.0, "L:\\app_log.ldf", "REPLICATION", "FULL"]], [[53000.0, 52000.0]]])

    report = sqlserver_emergency.shrink_log({**_on("sqlserver"), "database_name": "app", "size_mb": 1024})

    said = {gate["name"]: gate for gate in report["gates"]}
    assert "log_reuse_wait=REPLICATION" in said["log-file"]["detail"]
    assert said["shrink"]["status"] == "WARN" and "unchanged — the log is still active" in said["shrink"]["detail"]
