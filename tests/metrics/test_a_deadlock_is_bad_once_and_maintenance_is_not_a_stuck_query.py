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
from datetime import datetime, timedelta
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
    assert variant.sql_settings == {"deadlock_status_window_seconds": 150, "deadlock_critical_24h": 5, "folder_files_max": 2000}

    sql = apply_sql_settings((COLLECTORS / variant.file).read_text(encoding="utf-8"),
                             {"deadlock_status_window_seconds": 300, "deadlock_critical_24h": 9})

    assert "DECLARE @deadlock_status_window_seconds int = 300;" in sql
    assert "DECLARE @deadlock_critical_24h int = 9;" in sql


# -- which files are read (2.10.0.49) ---------------------------------------------------------------- #
def test_a_file_begun_before_the_day_is_read_alone():
    """13 files, a gigabyte of a month and a half, were read whole each 150 seconds for a day that lay in one: 8 s, and 0.4 since."""
    code = _code("sqlserver/015_sqlserver_deadlock_recent.sql")
    alone = code.index("< @since BEGIN INSERT INTO @files (path) VALUES (@file); SET @files_read = 'the current one';")
    assert alone < code.index("sys.dm_os_enumerate_filesystem(@folder"), "asked first: it needs no right and lists nothing"


@pytest.mark.parametrize(("filetime", "begun"), [(134429115280130000, "2026-12-28 06:05:28"), (134427080688570000, "2026-12-25 21:34:28")])
def test_a_files_name_says_when_it_was_begun(filetime, begun):
    """Two files of two servers, held to the time the file system gave each: a name is 100 ns from 1601."""
    code = _code("sqlserver/015_sqlserver_deadlock_recent.sql")
    [(second, per_day, per_second, per_day_again, origin)] = re.findall(
        r"DATEADD\((second), @begun_filetime % (\d+) / (\d+), DATEADD\(day, @begun_filetime / (\d+), CAST\('([\d-]+)' AS datetime2\)\)\) < @since", code)
    assert second == "second" and per_day == per_day_again
    read = datetime.fromisoformat(origin) + timedelta(days=filetime // int(per_day), seconds=filetime % int(per_day) // int(per_second))
    assert read.strftime("%Y-%m-%d %H:%M:%S") == begun


def test_a_folder_of_many_files_is_not_walked_through():
    """59,000 text files beside the logs of one server: to list its folder took 25 s, to read every event file 2."""
    code = _code("sqlserver/015_sqlserver_deadlock_recent.sql")
    counted, listed = code.index("SELECT TOP (@most) is_directory"), code.index("SELECT full_filesystem_path, last_write_time")
    assert counted < code.index("IF @beside < @folder_files_max") < listed


def test_where_the_files_cannot_be_chosen_all_are_read_and_the_message_says_so():
    code = _code("sqlserver/015_sqlserver_deadlock_recent.sql")
    assert "BEGIN CATCH DELETE FROM @files; END CATCH; IF NOT EXISTS (SELECT 1 FROM @files) BEGIN INSERT INTO @files (path) VALUES (@folder + N'system_health*.xel'); SET @files_read = 'all'; END;" in code
    assert "', files_read=' + @files_read" in code


def test_the_file_being_written_to_is_read_whatever_its_time_says():
    assert "OR path = @file" in _code("sqlserver/015_sqlserver_deadlock_recent.sql")


def test_each_file_is_read_by_a_variable_so_that_the_reader_leaves_out_the_other_events():
    """Joined by CROSS APPLY, one file took 21 s where this takes 0.4."""
    code = _code("sqlserver/015_sqlserver_deadlock_recent.sql")
    assert "CROSS APPLY sys.fn_xe_file_target_read_file" not in code
    assert "FROM sys.fn_xe_file_target_read_file(@path, NULL, NULL, NULL) AS f WHERE f.object_name = N'xml_deadlock_report'" in code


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
