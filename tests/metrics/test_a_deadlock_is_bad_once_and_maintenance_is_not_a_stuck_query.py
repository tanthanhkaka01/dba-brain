"""A deadlock is bad in the collections that first see it; the engine's maintenance is not a stuck query (1.525).

Read on one production SQL Server's SLA page on 2026-12-10 (the incident behind S3 of the plan): its blocking SLO
read 48 % - 606 bad samples in a day, 586 of them LOCK_DEADLOCK_RECENT, which graded the rolling 24-hour count and so
kept every collection CRITICAL for a day after one deadlock. Its 40 deadlocks were 586 bad samples beside 20 of real
blocking. And its long-running query SLO was at risk on ten samples that were all one nightly DBCC.

So the deadlock metric keeps the day's count as its value and its message, and judges its status on the deadlocks
new in its own interval - stated in the catalogue as ``sql_settings``, the file's DECLAREs holding the same numbers
for a run by hand. And QUERY_LONG_RUNNING reports DBCC, BACKUP and RESTORE on an item of their own at LOGGING:
seen on the page, not counted against the queries.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from dbabrain.lib.sql_text import apply_sql_settings
from dbabrain.metrics.definitions import load_metric_definitions

PACKAGE = Path(__file__).resolve().parents[2] / "dbabrain" / "metrics"
COLLECTORS = PACKAGE / "collectors"
#: The catalogue the package ships, not this checkout's data/: a node's own file takes the settings when its
#: code does (a node still on the older SQL file would refuse a setting the file does not declare).
CATALOGUE = PACKAGE / "catalogue" / "metric_definitions.json"
LONG_RUNNING = ("sqlserver/004_sqlserver_long_running_queries.sql",
                "sqlserver/legacy_2008r2/004_sqlserver_long_running_queries.sql")


def _code(relative: str) -> str:
    text = (COLLECTORS / relative).read_text(encoding="utf-8")
    return re.sub(r"\s+", " ", " ".join(line.split("--", 1)[0] for line in text.splitlines()))


def _variant(code: str, name: str):
    metric = next(item for item in load_metric_definitions(CATALOGUE)
                  if item.metric_code == code)
    return next(variant for variant in metric.variants if variant.name == name)


def test_a_sql_server_deadlock_is_judged_on_the_interval_and_counted_over_the_day():
    code = _code("sqlserver/015_sqlserver_deadlock_recent.sql")

    assert "DECLARE @recent_since datetime2 = DATEADD(second, -@deadlock_status_window_seconds, SYSUTCDATETIME());" in code
    assert "WHEN @recent > 0 THEN 'WARNING' ELSE 'OK'" in code
    assert "CAST(deadlock_count_24h AS varchar(32)) AS metric_value" in code, "the day's count stays the value"
    assert "'deadlocks_24h=', deadlock_count_24h" in code


def test_an_old_deadlock_alone_no_longer_makes_a_collection_bad():
    code = _code("sqlserver/015_sqlserver_deadlock_recent.sql")

    assert "WHEN deadlock_count_24h > 0 THEN" not in code
    assert "WHEN deadlock_count_24h >= 5 THEN" not in code


def test_the_shipped_catalogue_states_the_interval_and_the_file_declares_it():
    variant = _variant("LOCK_DEADLOCK_RECENT", "sqlserver_modern_2012_plus")
    assert variant.sql_settings == {"deadlock_status_window_seconds": 150, "deadlock_critical_24h": 5}

    sql = apply_sql_settings((COLLECTORS / variant.file).read_text(encoding="utf-8"),
                             {"deadlock_status_window_seconds": 300, "deadlock_critical_24h": 9})

    assert "DECLARE @deadlock_status_window_seconds int = 300;" in sql
    assert "DECLARE @deadlock_critical_24h int = 9;" in sql


@pytest.mark.parametrize("relative", LONG_RUNNING)
def test_the_engine_s_maintenance_is_its_own_item_at_logging(relative):
    code = _code(relative)

    assert ("CASE WHEN r.command LIKE 'DBCC%' OR r.command LIKE 'BACKUP%' OR r.command LIKE 'RESTORE%' "
            "THEN 1 ELSE 0 END AS is_maintenance") in code
    assert "WHEN is_maintenance = 1 THEN 'maintenance | ' + database_name ELSE database_name END" in code
    assert "CASE WHEN is_maintenance = 1 THEN 'LOGGING'" in code
    assert "GROUP BY database_name, is_maintenance" in code


@pytest.mark.parametrize("relative", LONG_RUNNING)
def test_a_server_running_only_maintenance_still_says_no_user_request_is_long(relative):
    code = _code(relative)

    assert "WHERE NOT EXISTS ( SELECT 1 FROM long_requests WHERE is_maintenance = 0 )" in code


#: The two waits of sp_server_diagnostics: asleep between two samples, and at work on one.
HEALTH_CHECK = {"SP_SERVER_DIAGNOSTICS_SLEEP", "PREEMPTIVE_SP_SERVER_DIAGNOSTICS"}
LONG_WAITING = ("sqlserver/026_long_waiting_or_rollback_requests.sql",
                "sqlserver/legacy_2008r2/026_long_waiting_or_rollback_requests.sql")


@pytest.mark.parametrize("relative", LONG_RUNNING + LONG_WAITING)
def test_the_clusters_own_health_check_is_no_stuck_query_asleep_or_at_work(relative):
    """A failover cluster keeps sp_server_diagnostics running for as long as the instance is up. Only its sleeping wait was
    left out, so each time it was read at work it was a CRITICAL query of 2147483 seconds: six in two weeks, on three
    servers, none of them anything to act on. Every list that names one of its waits names both."""
    lists = re.findall(r"wait_type(?:, '')?\)? (?:NOT )?IN \(([^)]*)\)", _code(relative))

    named = [set(re.findall(r"'([A-Z_]+)'", one)) for one in lists if "SERVER_DIAGNOSTICS" in one]
    assert named and all(HEALTH_CHECK <= one for one in named), named
    assert "= 'SP_SERVER_DIAGNOSTICS_SLEEP'" not in _code(relative)


@pytest.mark.parametrize("relative", LONG_RUNNING)
def test_only_the_health_check_is_left_out_not_every_execute_in_master(relative):
    assert ("AND NOT ( COALESCE(DB_NAME(r.database_id), 'server') = 'master' AND r.command = 'EXECUTE' "
            "AND ISNULL(r.wait_type, '') IN ('SP_SERVER_DIAGNOSTICS_SLEEP', 'PREEMPTIVE_SP_SERVER_DIAGNOSTICS') )") in _code(relative)
