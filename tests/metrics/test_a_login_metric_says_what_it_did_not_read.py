"""A count of failed logins that was not read is no zero, and a warning is for what somebody has to act on.

``SECURITY_FAILED_LOGINS`` answered OK where its login may not read the error log - on four production SQL Servers nobody would have known
of a password being guessed - and never said whether the instance writes a failed login down at all. ``SECURITY_LOGIN_HEALTH`` was WARNING on
twenty of twenty, every night, for sessions, passwords and sysadmins that are the same for months.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from dbabrain.reports.inventory_health import build_security_health, parse_kv
from dbabrain.reports.server_sections import _security_rows

SQLSERVER = Path(__file__).resolve().parents[2] / "dbabrain" / "metrics" / "collectors" / "sqlserver"


def _code(name):
    text = (SQLSERVER / name).read_text(encoding="utf-8")
    return re.sub(r"\s+", " ", " ".join(line.split("--", 1)[0] for line in text.splitlines()))


FAILED, HEALTH = _code("060_sqlserver_failed_logins.sql"), _code("063_sqlserver_login_health.sql")


def test_an_error_log_that_was_not_read_is_not_ok():
    branch = FAILED[FAILED.index("IF @ok = 0"):FAILED.index("ELSE IF @audit IN (0, 1)")]
    assert "'unknown'" in branch and "'unreadable'" in branch and "'LOGGING'" in branch and "'OK'" not in branch


@pytest.mark.parametrize("name", ["017_sqlserver_errorlog_recent_critical.sql", "legacy_2008r2/017_sqlserver_errorlog_recent_critical.sql",
                                  "060_sqlserver_failed_logins.sql", "063_sqlserver_login_health.sql", "116_sqlserver_instance_restart.sql"])
def test_the_error_log_is_read_by_the_procedure_the_role_opens(name):
    """securityadmin opens sp_readerrorlog and not xp_readerrorlog beneath it: of two servers whose login has the role nobody watched the log. The
    extended one stays the way where its EXECUTE was granted - it reads a window of a log of a million lines."""
    code = _code(name)
    can = "HAS_PERMS_BY_NAME(N'master.sys.xp_readerrorlog', N'OBJECT', N'EXECUTE') = 1"
    assert can in code and code.count("xp_readerrorlog ") == code.count("master.sys.sp_readerrorlog "), "each read has both ways"
    assert code.index(can) < code.index("sp_readerrorlog ")


def test_the_advice_is_for_a_right_the_login_lacks():
    branch = FAILED[FAILED.index("IF @ok = 0"):FAILED.index("ELSE IF @audit IN (0, 1)")]
    assert "WHEN IS_SRVROLEMEMBER('securityadmin') = 1 OR IS_SRVROLEMEMBER('sysadmin') = 1 THEN N', which has the right to read it: '" in branch
    assert "grant securityadmin" in branch and "EXECUTE on xp_readerrorlog" not in branch


def test_the_agents_jobs_are_listed_without_the_one_table_that_is_refused():
    code = _code("053_sqlserver_agent_job_inventory.sql")
    asked = code[code.index("IF HAS_PERMS_BY_NAME(N'msdb.dbo.sysjobservers', N'OBJECT', N'SELECT') = 1"):code.index("SELECT j.name")]
    assert "FROM msdb.dbo.sysjobservers" in asked and "FROM msdb.dbo.sysjobhistory AS h" in asked and "@outcome_from = 'sysjobhistory'" in asked
    assert "sysjobservers" not in code[code.index("SELECT j.name"):] and "', last_outcome_from=' + @outcome_from" in code


def test_the_jobs_that_run_now_are_asked_of_the_procedure_the_role_runs():
    """syssessions was refused to two servers' login, and with it the whole metric at every read: a job that hangs was not seen, nor when the next runs."""
    [path] = SQLSERVER.glob("056_*.sql")
    code = _code(path.name)
    direct, asked = code[code.index("BEGIN TRY"):code.index("END CATCH")].split(" ELSE BEGIN ", 1)
    assert "HAS_PERMS_BY_NAME(N'msdb.dbo.syssessions', N'OBJECT', N'SELECT') = 1" in direct and "EXEC msdb.dbo.sp_help_jobactivity" in asked
    after = code[code.index("WITH metric_data AS"):]
    assert "'running jobs', 'not read', 'unreadable', 'LOGGING'" in after and "syssessions" not in after and "msdb.dbo.sysjobschedules" in after


@pytest.mark.parametrize("name", ["056_sqlserver_agent_job_runtime.sql", "053_sqlserver_agent_job_inventory.sql"])
def test_the_next_run_of_a_job_is_the_agents_own(name):
    """sysjobschedules is brought up to date every 20 minutes: at 17:50 it said 17:40 of a job that runs every ten."""
    code = _code(name)
    assert code.count("next_scheduled_run_date >= GETDATE()") == 2, "of the activity, and of the procedure for a login refused it"
    if name.startswith("056"):
        assert "NOT EXISTS (SELECT 1 FROM #next AS a WHERE a.job_id = j.job_id)" in code and "GROUP BY n.job_name" in code, "the schedule only where the activity says nothing"
    else:
        assert "', next_run=' + ISNULL(CONVERT(varchar(8), nx.next_run, 112)" in code and "ISNULL(sc.next_run_text + @schedule_note, 'none')" in code


def test_an_instance_that_writes_no_failed_login_down_says_so_instead_of_zero():
    branch = FAILED[FAILED.index("ELSE IF @audit IN (0, 1)"):FAILED.index("WITH parsed AS")]
    assert "'not audited'" in branch and "'unreadable'" in branch and "'OK'" not in branch
    assert "N'AuditLevel', @audit OUTPUT" in FAILED and "N', login_auditing=' + @audited" in FAILED


def test_where_the_failed_logins_came_from_is_taken_from_the_one_read_of_the_log():
    """sa had failed 295 times and the page left the reader to open the log. Reading it takes most of a minute on a server with a long one."""
    assert FAILED.count("EXEC sys.xp_readerrorlog") == 1
    rows = FAILED[FAILED.index("CAST('from:' + r.login_name"):]
    assert "'LOGGING'" in rows and "'WARNING'" not in rows, "the login's own row grades it"
    for fact in ("login=", ", address=", ", times=", ", unknown_names=", ", last=", ", reason="):
        assert f"N'{fact}'" in rows, fact
    assert "r.place <= 50" in rows and "CAST('from:(the others)'" in rows and "HAVING COUNT(*) > 0" in rows, "a cap that says so"


def test_a_name_no_login_has_is_counted_and_never_shown():
    """It may be a password, typed in the field of the name."""
    assert "THEN '(a name no login has)'" in FAILED and "COUNT(DISTINCT CASE WHEN nobody = 1 THEN said_name END) AS names" in FAILED
    shown = FAILED[FAILED.rindex("SELECT metric_item, metric_value, metric_unit, status, message FROM ("):]
    assert "said_name" not in shown and "LogText" not in shown
    assert "a.cnt >= 20 AND a.nobody = 0" in shown, "the total has its own grade: many typing errors are no login being tried"


REFUSED = FAILED[FAILED.index("CREATE TABLE #refused"):FAILED.index("IF @ok = 0")]


def test_a_line_that_names_a_client_and_is_no_successful_login_is_a_refusal():
    """By kind, not by a list of error numbers: an address sent one engine 41 broken packets, tried no login, and was said nowhere."""
    assert "WHERE c.at_ > 0 AND e.ProcessInfo = N'Logon' AND e.LogText NOT LIKE '%Login succeeded%'" in REFUSED
    assert "THEN 'failed login' ELSE 'refused connection' END AS kind" in REFUSED and not re.search(r"\b1[78]\d{3}\b", REFUSED)
    assert "'refusals', 'LOGGING'," in REFUSED and "'WARNING'" not in REFUSED, "shown, and nobody is alerted"


def test_a_name_no_login_has_is_in_no_row_of_a_refusal():
    assert "w.nobody = 0 AND w.who <> N''" in REFUSED and "COUNT(DISTINCT CASE WHEN r.nobody = 1 THEN r.who END) AS names" in REFUSED
    assert REFUSED.count("w.who FROM #refused") == 1, "no other place writes a name"


def test_the_log_is_read_as_far_back_as_the_window_and_with_both_its_ends():
    """2008 R2 answers the whole log where one end is left out: 41 seconds of a log of 286 MB, and one with both. And a restart begins a new log:
    what came before it inside the window was lost."""
    assert "EXEC sys.xp_readerrorlog @log, 1, N'CLIENT:', @second, @since, @until;" in FAILED
    assert "SELECT @oldest = ISNULL(MAX(archive), 0) FROM @logs WHERE last_write >= @since;" in FAILED and "WHILE @log <= @oldest" in FAILED
    metric = next(one for one in json.loads((SQLSERVER.parents[1] / "catalogue" / "metric_definitions.json").read_text(encoding="utf-8"))["metrics"]
                  if one["metric_code"] == "SECURITY_FAILED_LOGINS")
    window, hours = metric["time_window"], metric["variants"][0]["sql_settings"]["window_hours"]
    assert f"DECLARE @window_hours int = {hours};" in FAILED, "a setting of the metric, the same as the file's own"
    assert hours >= 24 + window["to_hour"] - window["from_hour"], "two nights' reads may be that far apart"


def test_a_read_says_how_much_of_its_window_the_logs_still_hold():
    """Seven logs were kept and the seventh began within the window: what came before it is nowhere, and is not nobody."""
    assert "covers_seconds=' + CAST(DATEDIFF(second, @whole_since, @now)" in FAILED
    assert "last_write FROM @logs WHERE archive = @oldest AND archive > 0 AND archive = (SELECT MAX(archive) FROM @logs)" in FAILED
    assert "IF @older <> N'' SELECT @whole_since = ISNULL(MIN(LogDate), @now) FROM #el;" in FAILED


def test_an_instance_that_writes_successes_too_is_not_asked_for_all_of_them():
    assert "IF @audit IN (0, 2) INSERT INTO @searches (place, second) SELECT 1, NULL;" in FAILED
    assert "SELECT 1, N'failed' UNION ALL SELECT 2, N'closed'" in FAILED and "lines_read=those that say failed or closed" in FAILED, "and it is said"


def test_only_a_login_being_tried_makes_the_health_summary_a_warning():
    status = HEALTH[HEALTH.index("CAST(CASE WHEN EXISTS (SELECT 1 FROM #login WHERE kind"):HEALTH.index("CAST(N'failed='")]
    assert re.findall(r"kind = '([A-Z_]+)'", status) == ["FAILED_LOGIN"] and "THEN 'WARNING' WHEN EXISTS (SELECT 1 FROM #login) OR @unread <> N'' THEN 'LOGGING' ELSE 'OK'" in status


def test_a_signal_whose_source_was_not_read_is_not_counted_as_none():
    assert "BEGIN CATCH END CATCH" not in HEALTH
    for name in ("long_session", "password_old", "failed", "dormant"):
        assert f"SET @unread = @unread + N'|{name}|'" in HEALTH and f"@unread LIKE N'%|{name}|%' THEN N'not read'" in HEALTH


def test_the_page_reads_every_part_of_the_summary():
    """It is parted by commas: with spaces the page took the line for one value and printed 180 days whatever the file used."""
    said = re.search(r"CAST\(N'failed='.*?AS varchar\(1000\)\) AS message", HEALTH).group(0)
    assert re.findall(r"N', ([a-z_]+)='", said) == ["long_session", "password_old", "threshold", "dormant", "sysadmin"]
    assert parse_kv("failed=0, long_session=1, password_old=13, threshold=90, dormant=0, sysadmin=5")["threshold"] == "90"


def _security(value, message, status="LOGGING"):
    row = {"metric_code": "SECURITY_FAILED_LOGINS", "metric_item": "failed_logins :: 24h", "metric_value": value, "status": status, "message": message, "collected_at": "2026-12-25T01:00:00Z"}
    return build_security_health({("SECURITY_FAILED_LOGINS", "failed_logins :: 24h"): row})


def test_the_server_page_says_that_failed_logins_were_not_read_and_why():
    unread = _security("unknown", "error log not readable by the monitor login")
    assert unread["failed_logins_24h"] is None
    rows = dict(_security_rows({"collected": True, "failed24h": None, "failed24hUnread": unread["failed_logins_24h_unread"]}))
    assert rows["Failed logins (24 h)"] == "unknown: error log not readable by the monitor login"
    assert _security("0", "distinct_logins=0", "OK")["failed_logins_24h_unread"] == ""
