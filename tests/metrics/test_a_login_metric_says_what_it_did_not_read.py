"""A count of failed logins that was not read is no zero, and a warning is for what somebody has to act on.

``SECURITY_FAILED_LOGINS`` answered OK where its login may not read the error log - on four production SQL Servers nobody would have known
of a password being guessed - and never said whether the instance writes a failed login down at all. ``SECURITY_LOGIN_HEALTH`` was WARNING on
twenty of twenty, every night, for sessions, passwords and sysadmins that are the same for months.
"""

from __future__ import annotations

import re
from pathlib import Path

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


def test_an_instance_that_writes_no_failed_login_down_says_so_instead_of_zero():
    branch = FAILED[FAILED.index("ELSE IF @audit IN (0, 1)"):FAILED.index("WITH recent AS")]
    assert "'not audited'" in branch and "'unreadable'" in branch and "'OK'" not in branch
    assert "N'AuditLevel', @audit OUTPUT" in FAILED and "N', login_auditing=' + @audited" in FAILED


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
