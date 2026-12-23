"""A failed RMAN step says the command RMAN was running and the lines that give the cause (2.5.0, 2.2.0.6).

Run 21724's duplicate (2026-12-16) failed, and its step 11 carried the last 800 characters of RMAN's output: cut in
the middle of a datafile path, ending *RMAN-00567: Recovery Manager could not print some error messages*, with no
ORA- line. Read whole, the restore and the recovery had finished and ``Alter clone database open resetlogs``
failed; the cause was in the client trace RMAN named, or in the target's alert log - and nothing read either. An
operator reading that message learnt that it failed, not why, and had to log on to the target to find out.

Now the failure names the command RMAN was running when it stopped, and the ORA- / RMAN- lines that give the cause:
from the output when it has them, else from the client trace it names, else from the alert log the instance writes
(where ``v$diag_info`` says), only what was written since the step started. When none says, it says where it
looked - never the cut tail alone.
"""

from __future__ import annotations

import pytest

import dbabrain.common.restorestep.oracle as ora
from dbabrain.common.restorestep import RestoreStepError

TRACE = "/opt/oracle/diag/clients/user_oracle/RMAN_1108285418_116/trace/ora_rman_1328_0.trc"
DIAG = "/opt/oracle/diag/rdbms/free/FREE/trace"
STARTED = f"{ora._STARTED}2026-12-17T00:10:00Z\n"

#: Run 21724's output, as its step 11 carried it - the cause is not in it.
CUT = ("oracle/oradata/FREE/6295CD753D8A20B3E0636612A8C0398A/datafile/o1_mf_undo_5_ol588fcp_.dbf\n"
       "datafile 17 switched to datafile copy\n"
       "input datafile copy RECID=10 STAMP=1252161444 file name=/opt/oracle/oradata/FREE/o1_mf_users_ol588cqs_.dbf\n"
       "\ncontents of Memory Script:\n{\n   Alter clone database open resetlogs;\n}\nexecuting Memory Script\n\n"
       f"RMAN Client Diagnostic Trace file : {TRACE}\n"
       "RMAN-00571: ===========================================================\n"
       "RMAN-00569: =============== ERROR MESSAGE STACK FOLLOWS ===============\n"
       "RMAN-00571: ===========================================================\n"
       "RMAN-00567: Recovery Manager could not print some error messages\n\nRecovery Manager complete.\n")

#: The same failure, printed whole.
WHOLE = ("\ncontents of Memory Script:\n{\n   Alter clone database open resetlogs;\n}\nexecuting Memory Script\n\n"
         "RMAN-00571: ===========================================================\n"
         "RMAN-00569: =============== ERROR MESSAGE STACK FOLLOWS ===============\n"
         "RMAN-00571: ===========================================================\n"
         "RMAN-03002: failure of Duplicate Db command at 12/17/2026 00:12:34\n"
         "RMAN-05501: aborting duplication of target database\n"
         "RMAN-11003: failure during parse/execution of SQL statement: Alter clone database open resetlogs\n"
         "ORA-00603: ORACLE server session terminated by fatal error\n"
         "ORA-01092: ORACLE instance terminated. Disconnection forced\n")

TRACE_TEXT = ("*** 2026-12-17T00:12:30.101+00:00\nkrmicd: reading the stack\n"
              "RMAN-03002: failure of Duplicate Db command at 12/17/2026 00:12:34\n"
              "ORA-00603: ORACLE server session terminated by fatal error\n"
              "ORA-00603: ORACLE server session terminated by fatal error\n")

ALERT = ("2026-12-16T23:00:00.000000+00:00\nORA-01110: an older failure, before this step\n"
         "2026-12-17T00:12:33.000000+00:00\nAlter database open resetlogs\n"
         "ORA-00392: log 1 of thread 1 is being cleared, operation not allowed\n")


@pytest.fixture
def duplicate(monkeypatch):
    """One duplicate onto the host itself, RMAN answering ``output``; what each read of the target answers is
    ``answers`` (the trace, the Diag Trace question, the alert log). Every command run is in ``calls``."""
    from tests.conftest import OracleInstance

    calls: list[str] = []
    answers: dict[str, dict] = {}
    instance = OracleInstance("FREE")

    def fake_run(host, command, **kw):
        # Each command as the host reads it: a script delivered as base64 is decoded into it.
        calls.append(f"{command}\n{instance._script(command)}")
        if f"tail -n {ora._READ_LINES} " in command:
            return answers.get("alert" if "alert_FREE.log" in command else "trace",
                               {"exit_code": 1, "stdout": "", "stderr": "tail: cannot open"})
        if "rman auxiliary" in command:
            return {"exit_code": 1, "stdout": answers["rman"], "stderr": ""}
        if "v$diag_info" in instance._script(command):
            return answers.get("diag", {"exit_code": 0, "stdout": f"{DIAG}\n", "stderr": ""})
        return instance.reply(command) or {"exit_code": 0, "stdout": "", "stderr": ""}

    monkeypatch.setattr(ora, "run", fake_run)
    monkeypatch.setattr(ora, "_target_holds", lambda *a, **k: {"read": True, "empty": True, "what": "empty",
                                                                    "replaced": False})

    def go(output: str, **read) -> str:
        answers.update({"rman": output, **read})
        with pytest.raises(RestoreStepError) as failed:
            ora.apply("full", {"host": {"runtime": "linux", "host": "h", "username": "oracle", "password": "x"},
                               "oracle_sid": "FREE", "oracle_home": "/u01/home", "backup_location": "/stage",
                               "timeout_seconds": 600, "mode": "duplicate"}, [])
        return str(failed.value)

    go.calls = calls
    return go


def _ok(text: str) -> dict:
    return {"exit_code": 0, "stdout": text, "stderr": ""}


# --------------------------------------------------------------------------- #
# Right: the cause, where it was written
# --------------------------------------------------------------------------- #
def test_an_output_with_its_ora_lines_says_them_and_the_command_rman_was_running(duplicate):
    said = duplicate(STARTED + WHOLE)

    assert said == ("oracle duplicate failed: RMAN was running: Alter clone database open resetlogs; - the cause, "
                    "from its output: RMAN-03002: failure of Duplicate Db command at 12/17/2026 00:12:34 | "
                    "RMAN-05501: aborting duplication of target database | RMAN-11003: failure during "
                    "parse/execution of SQL statement: Alter clone database open resetlogs | ORA-00603: ORACLE "
                    "server session terminated by fatal error | ORA-01092: ORACLE instance terminated. "
                    "Disconnection forced")
    assert not [c for c in duplicate.calls if "tail -n" in c], "the output said why: nothing else is read"


def test_an_rman_00567_output_says_the_lines_of_the_trace_it_names(duplicate):
    said = duplicate(STARTED + CUT, trace=_ok(TRACE_TEXT))

    assert said == (f"oracle duplicate failed: RMAN was running: Alter clone database open resetlogs; - the cause, "
                    f"from the client trace {TRACE}: RMAN-03002: failure of Duplicate Db command at 12/17/2026 "
                    "00:12:34 | ORA-00603: ORACLE server session terminated by fatal error")


def test_a_trace_without_the_cause_sends_it_to_the_alert_log_since_the_step_started(duplicate):
    said = duplicate(STARTED + CUT, trace=_ok("*** nothing but trace lines\n"), alert=_ok(ALERT))

    assert said == (f"oracle duplicate failed: RMAN was running: Alter clone database open resetlogs; - the cause, "
                    f"from the alert log {DIAG}/alert_FREE.log: ORA-00392: log 1 of thread 1 is being cleared, "
                    "operation not allowed")
    assert "ORA-01110" not in said, "an alert log line from before the step is not this failure's"


def test_the_alert_log_is_the_one_the_instance_names(duplicate):
    duplicate(STARTED + CUT, trace=_ok(""), alert=_ok(ALERT))

    assert [c for c in duplicate.calls if f"{DIAG}/alert_FREE.log" in c], "read where v$diag_info says"


def test_an_rman_step_starts_by_printing_the_hosts_clock_and_a_sqlplus_step_does_not(duplicate):
    duplicate(STARTED + WHOLE)

    rman = [c for c in duplicate.calls if "rman auxiliary" in c]
    nomount = [c for c in duplicate.calls if "STARTUP NOMOUNT" in c]
    assert rman and all(ora._STARTED_COMMAND in c for c in rman)
    assert nomount and not [c for c in nomount if ora._STARTED_COMMAND in c]


# --------------------------------------------------------------------------- #
# Wrong: the cut tail alone
# --------------------------------------------------------------------------- #
def test_an_rman_00567_output_is_never_said_as_its_cut_tail_alone(duplicate):
    said = duplicate(STARTED + CUT, trace=_ok(TRACE_TEXT))

    assert "o1_mf_undo" not in said and "RMAN-00567" not in said
    assert "Alter clone database open resetlogs" in said


def test_when_no_line_says_why_it_says_where_it_looked(duplicate):
    from datetime import datetime, timezone

    from dbabrain.lib.timezone import format_display

    said = duplicate(STARTED + CUT, trace=_ok(""), alert=_ok("2026-12-17T00:12:33.000000+00:00\nnothing\n"))

    # The step's start in the one format a person reads (52cce9f4, 2026-12-19: ``format_display``, the display zone
    # with its offset - no longer a UTC stamp of the step's own).
    since = format_display(datetime(2026, 12, 17, 0, 10, tzinfo=timezone.utc))
    assert said.startswith("oracle duplicate failed: RMAN was running: Alter clone database open resetlogs; - no line "
                           "says why: its output has only RMAN's banner (RMAN-00567, RMAN-00569, RMAN-00571); "
                           f"the client trace {TRACE} has none; the alert log {DIAG}/alert_FREE.log has none since "
                           f"{since}. RMAN's output ends: ")


def test_a_trace_or_an_alert_log_that_cannot_be_read_is_said_and_hides_nothing(duplicate):
    said = duplicate(STARTED + CUT, diag=_ok("ORA-01034: ORACLE not available\n"))

    assert f"the client trace {TRACE} could not be read - exit 1: tail: cannot open" in said
    assert ("the alert log was not read: the instance named no Diag Trace (v$diag_info) - "
            "ORA-01034: ORACLE not available") in said


def test_without_the_start_the_alert_log_is_not_read_and_that_is_said(duplicate):
    said = duplicate(CUT, trace=_ok(""))

    assert "the alert log was not read: when the step started on the host is not known" in said
    assert not [c for c in duplicate.calls if "v$diag_info" in c]


# --------------------------------------------------------------------------- #
# The readings
# --------------------------------------------------------------------------- #
def test_rmans_banner_is_never_a_cause_and_a_line_is_said_once():
    assert ora.cause_lines(CUT) == []
    assert ora.cause_lines(TRACE_TEXT) == ["RMAN-03002: failure of Duplicate Db command at 12/17/2026 00:12:34",
                                           "ORA-00603: ORACLE server session terminated by fatal error"]


def test_the_command_is_the_last_memory_script_else_the_one_rman_03002_names():
    assert ora.rman_command(CUT) == "Alter clone database open resetlogs;"
    assert ora.rman_command("RMAN-03002: failure of Duplicate Db command at 12/17/2026") == "Duplicate Db command"
    assert ora.rman_command("Recovery Manager complete.") == ""
