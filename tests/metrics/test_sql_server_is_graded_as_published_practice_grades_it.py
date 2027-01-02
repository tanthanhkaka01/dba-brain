"""SQL Server is graded the way published practice grades it, and what it did not read is read.

The operator, 2026-12-11: continue 2.1 and do all of what the SQL Server metrics audit
(``audits/20261211_audit_metrics_sqlserver_gap.md``) recommends. Two halves, and both matter:

- a threshold that disagrees with every source pages for nothing (any blocking for 200 ms was
  WARNING, SQL Server holding 75 % of the RAM - Microsoft's own recommendation - was WARNING, a
  pre-sized data file at 10 % used was CRITICAL) or misses the real event (one CPU minute graded,
  nine saturated ones unseen; 9002 and 1105 filed with every severity-17 line), and an operator who
  learns to ignore a metric ignores it on the day it is right;
- ten conditions were not read at all - worker threads running out, schedulers the edition switched
  off, a low-memory signal between two samples, an AG that would not fail over, a forgotten snapshot
  transaction filling tempdb, the days left on a volume, a damaged backup or an unkept certificate
  key, an unsupported build, system databases never backed up.

Every collector stays read-only, runs on every version the estate runs (2008 R2 to 2025: what a
version lacks is looked for first, never an error), reads only what the instance keeps itself in this
one collection - no grading against dbabrain's own stored samples (the operator, 2026-12-11: that
mechanism is designed first) - and states its numbers in metric_definitions.json.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from dbabrain.lib.sql_text import apply_sql_settings
from conftest import present_copies

ROOT = Path(__file__).resolve().parents[2]
COLLECTORS = ROOT / "dbabrain" / "metrics" / "collectors"
SQLSERVER = COLLECTORS / "sqlserver"
COPIES = tuple(present_copies(ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json",
          ROOT / "data" / "metric_definitions.json",
          ROOT / "data" / "metric_definitions.example.json"))

NEW = {
    "PERFORMANCE_WORKER_THREADS": (200, "117_sqlserver_worker_threads.sql"),
    "SQL_SCHEDULERS_OFFLINE": (201, "118_sqlserver_schedulers_offline.sql"),
    "MEMORY_PRESSURE_HISTORY": (202, "119_sqlserver_memory_pressure_history.sql"),
    "STORAGE_VERSION_STORE": (203, "120_sqlserver_version_store.sql"),
    "STORAGE_DAYS_TO_FULL": (204, "121_sqlserver_days_to_full.sql"),
    "BACKUP_INTEGRITY": (205, "122_sqlserver_backup_integrity.sql"),
    "SQL_BUILD_SUPPORT": (206, "123_sqlserver_build_support.sql"),
}

#: Files a SQL Server 2008 R2 instance runs: the new ones that serve every version, and the 2008 R2 folder's.
RUNS_ON_2008R2 = [name for code, (_id, name) in NEW.items() if code != "STORAGE_DAYS_TO_FULL"] + [
    "legacy_2008r2/" + name for name in (
        "003_sqlserver_connections.sql", "005_sqlserver_backup_age.sql", "006_sqlserver_data_file_space.sql",
        "009_sqlserver_blocking_sessions.sql", "012_sqlserver_cpu_memory.sql",
        "017_sqlserver_errorlog_recent_critical.sql", "019_sqlserver_io_latency.sql")]


def _metrics(path: Path = COPIES[0]) -> dict[str, dict]:
    return {m["metric_code"]: m for m in json.loads(path.read_text(encoding="utf-8"))["metrics"]}


def _text(name: str) -> str:
    return (SQLSERVER / name).read_text(encoding="utf-8").replace("\r\n", "\n")


def _code(name: str) -> str:
    """The SQL without its comments, on one line - what the server runs."""
    lines = [line.split("--", 1)[0] for line in _text(name).splitlines()]
    return re.sub(r"\s+", " ", " ".join(lines))


def _without_strings(sql: str) -> str:
    return re.sub(r"N?'(?:[^']|'')*'", "''", sql)


# -- the catalogue ---------------------------------------------------------------------------------

@pytest.mark.parametrize("code", NEW)
def test_each_new_metric_has_its_id_its_file_and_one_definition_in_every_copy(code):
    metric_id, name = NEW[code]
    assert 200 <= metric_id <= 229
    definitions = [_metrics(path)[code] for path in COPIES]
    assert all(d == definitions[0] for d in definitions), "the three copies state it alike"
    metric = definitions[0]
    assert metric["metric_id"] == metric_id and metric["db_type"] == "sqlserver" and metric["collector_type"] == "sql"
    files = [v["file"] for v in metric["variants"] if v.get("supported", True)]
    assert files == [f"sqlserver/{name}"] and (SQLSERVER / name).is_file()
    assert metric["report_policy"]["label"] and metric["report_policy"]["action"] and metric["note"]


def test_no_new_app_or_command_only_existing_categories():
    categories = {m["category"] for m in _metrics().values() if m["metric_code"] not in NEW}
    assert {_metrics()[code]["category"] for code in NEW} <= categories


@pytest.mark.parametrize("code", list(NEW) + ["SYSTEM_CPU_MEMORY", "BACKUP_AGE", "STORAGE_DATA_FILE_SPACE",
                                             "LOCK_BLOCKING_SESSIONS", "AVAILABILITY_DATABASE_HEALTH",
                                             "DATABASE_VLF_COUNT"])
def test_every_number_the_sql_server_files_grade_on_is_stated_and_each_one_takes_a_new_value(code):
    for variant in _metrics()[code]["variants"]:
        if variant.get("db_type") != "sqlserver" or not variant.get("file") or not variant.get("supported", True):
            continue
        text = (COLLECTORS / variant["file"]).read_text(encoding="utf-8")
        settings = variant.get("sql_settings") or {}
        # No numbers: the offline check counts, and 2008 R2 has no Availability Group to estimate.
        assert settings or code == "SQL_SCHEDULERS_OFFLINE" or "legacy_2008r2/011_" in variant["file"], variant["file"]
        moved = apply_sql_settings(text, {name: value + 1 for name, value in settings.items()})
        for name, value in settings.items():
            assert re.search(rf"DECLARE @{name} \w+ = {value + 1};", moved), (variant["file"], name)


# -- every version, read-only ----------------------------------------------------------------------

@pytest.mark.parametrize("name", RUNS_ON_2008R2)
def test_a_file_a_2008_r2_instance_runs_uses_nothing_2008_r2_lacks(name):
    code = _without_strings(_code(name)).upper()
    for keyword in ("CONCAT(", "IIF(", "TRY_CAST(", "TRY_CONVERT(", "FORMAT(", "STRING_AGG(", "TOTAL_PAGE_COUNT"):
        assert keyword not in code, f"{name}: {keyword}"


@pytest.mark.parametrize("name", [name for _id, name in NEW.values()])
def test_a_new_collector_changes_nothing_on_the_instance(name):
    code = _without_strings(_code(name)).upper()
    for statement in ("ALTER ", "UPDATE ", "DELETE ", "DROP ", "TRUNCATE ", "BACKUP ", "RESTORE ", "DBCC ",
                      "KILL ", "SP_CONFIGURE", "XP_CMDSHELL", "CREATE TABLE", "GRANT ", "MERGE "):
        assert statement not in code, f"{name}: {statement.strip()}"


# -- gap 1 and (d) 1: SYSTEM_CPU_MEMORY ------------------------------------------------------------

@pytest.mark.parametrize("name", ["012_sqlserver_cpu_memory.sql", "legacy_2008r2/012_sqlserver_cpu_memory.sql"])
def test_cpu_is_graded_on_the_average_of_the_scheduler_monitors_own_last_minutes(name):
    code = _code(name)
    assert "SELECT TOP (@cpu_window_minutes)" in code and "RING_BUFFER_SCHEDULER_MONITOR" in code
    assert "AVG(100.0 - v.SystemIdle)" in code
    assert "WHEN cpu.system_cpu_avg >= @cpu_critical_pct THEN 'CRITICAL'" in code
    assert "WHEN cpu.system_cpu_avg >= @cpu_warning_pct THEN 'WARNING'" in code
    assert "100 - cpu.SystemIdle >= 9" not in code, "the newest minute alone grades nothing"
    for field in ("system_cpu_used_pct=", "system_cpu_avg_pct=", "system_cpu_min_pct=", "system_cpu_max_pct=",
                  "cpu_window_minutes=", "cpu_samples="):
        assert field in code


@pytest.mark.parametrize("name", ["012_sqlserver_cpu_memory.sql", "legacy_2008r2/012_sqlserver_cpu_memory.sql"])
def test_sql_server_holding_most_of_the_ram_is_recorded_and_only_pressure_pages(name):
    code = _code(name)
    assert "WHEN mem.sql_memory_pct >= @sql_memory_logging_pct THEN 'LOGGING'" in code
    assert "sql_memory_pct >= 75 THEN 'WARNING'" not in code
    assert "WHEN mem.process_physical_memory_low = 1 THEN 'CRITICAL'" in code


# -- gap 2, 3, 5 ------------------------------------------------------------------------------------

def test_worker_threads_are_graded_on_the_lower_of_two_reads_before_threadpool_starts():
    code = _code("117_sqlserver_worker_threads.sql")
    assert "WAITFOR DELAY @sample_delay;" in code and "max_workers_count" in code
    assert "SUM(current_workers_count)" in code and "status = 'VISIBLE ONLINE'" in code
    assert "SET @workers_low = CASE WHEN @workers_2 < @workers_1 THEN @workers_2 ELSE @workers_1 END;" in code
    assert "WHEN @used_pct >= @workers_critical_pct THEN 'CRITICAL'" in code
    assert "WHEN @used_pct >= @workers_warning_pct THEN 'WARNING'" in code
    assert _metrics()["PERFORMANCE_WORKER_THREADS"]["variants"][0]["sql_settings"] == \
        {"workers_warning_pct": 60, "workers_critical_pct": 90}


def test_the_runnable_queue_is_recorded_because_no_source_gives_it_a_number():
    code = _code("117_sqlserver_worker_threads.sql")
    runnable = code[code.index("'runnable_queue'"):]
    assert "CAST('OK' AS varchar(16))" in runnable and "graded=no" in runnable


def test_schedulers_and_memory_nodes_the_engine_does_not_use_are_a_warning():
    code = _code("118_sqlserver_schedulers_offline.sql")
    assert "status = 'VISIBLE OFFLINE'" in code and "node_state_desc LIKE '%OFFLINE%'" in code
    assert code.count("node_state_desc <> 'ONLINE DAC'") == 2, "the admin connection's node is the engine's own"
    assert code.count("THEN 'WARNING' ELSE 'OK' END") == 2 and "'CRITICAL'" not in code
    assert "SERVERPROPERTY('Edition')" in code, "the usual cause is the edition's core limit"


def test_a_low_memory_signal_between_two_samples_is_read_from_the_instances_own_ring_buffer():
    code = _code("119_sqlserver_memory_pressure_history.sql")
    assert "N'RING_BUFFER_RESOURCE_MONITOR'" in code
    assert "notification IN ('RESOURCE_MEMPHYSICAL_LOW', 'RESOURCE_MEMVIRTUAL_LOW')" in code
    assert "raised_by_os=" in code and "raised_by_engine=" in code
    assert "window_seen=partly" in code, "a window older than the ring buffer reaches says so"
    assert "dm_os_memory_health_history" not in code, "2025 only; the ring buffer answers everywhere"


def test_a_low_memory_signal_is_graded_by_who_raised_it():
    """2.2 (1.595): the OS's signal is a shortage; the engine's alone is one only at its target. A 264 GB
    instance at 54 % of its target logged 76 engine notifications in 4 hours - caches trimmed - and every one
    was a WARNING of low memory, with 177 GB free on the host."""
    code = _code("119_sqlserver_memory_pressure_history.sql")
    grading = code[code.index("SELECT @low_status = CASE"):code.index("@graded_on = CASE")]
    assert grading.index("WHEN ISNULL(@low, 0) = 0 THEN 'OK'") < grading.index(
        "WHEN ISNULL(@low_system, 0) > 0 THEN 'WARNING'") < grading.index(
        "WHEN @total_pct >= @engine_at_target_pct THEN 'WARNING'") < grading.index("ELSE 'LOGGING' END")
    assert "DECLARE @engine_at_target_pct int = 95;" in code
    assert code.index("SET @total_pct =") < code.index("SELECT @low_status"), "the target is read before the grade"
    assert "', graded_on=' + @graded_on" in code


def test_total_below_target_is_noted_only_after_warm_up_and_never_pages():
    code = _code("119_sqlserver_memory_pressure_history.sql")
    assert "WHEN @uptime_hours < @warmup_hours THEN 'OK'" in code
    assert "WHEN @total_pct < @total_below_target_pct THEN 'LOGGING'" in code
    target = code[code.index("'total_vs_target'"):]
    assert "'WARNING'" not in target and "'CRITICAL'" not in target


# -- gap 4 and (d) 11: system databases ------------------------------------------------------------

@pytest.mark.parametrize("name", ["005_sqlserver_backup_age.sql", "legacy_2008r2/005_sqlserver_backup_age.sql"])
def test_master_model_and_msdb_are_aged_on_their_own_number_and_tempdb_never(name):
    code = _code(name)
    assert "OR (@include_system_databases = 1 AND d.database_id IN (1, 3, 4))" in code
    assert ("WHEN d.database_id <= 4 AND DATEDIFF(hour, lb.last_backup_finish_date, GETDATE()) "
            ">= @system_warning_hours THEN 'WARNING' WHEN d.database_id <= 4 THEN 'OK'") in code
    assert code.index("WHEN d.database_id <= 4 THEN 'OK'") < code.index("@critical_hours THEN 'CRITICAL'"), \
        "a system database never reaches the user databases' CRITICAL"


def test_the_sla_does_not_already_judge_the_system_databases_backups():
    """Checked before building gap 4: BACKUP_LAST_RESULT, which the SLA's backup_rpo reads, leaves them out."""
    assert "WHERE d.database_id > 4" in _code("022_sqlserver_last_backup_result.sql")


# -- gap 6: the AG's own numbers -------------------------------------------------------------------

def test_an_ag_is_graded_on_its_rpo_rto_failover_readiness_replicas_and_quorum():
    code = _code("011_sqlserver_ag_database_health.sql")
    assert "DATEDIFF(second, drs.last_commit_time, pri.last_commit_time) >= @rpo_warning_seconds THEN 'WARNING'" in code
    assert "drs.redo_queue_size / NULLIF(drs.redo_rate, 0) >= @rto_warning_seconds THEN 'WARNING'" in code
    assert ("AND ar.availability_mode = 1 AND ar.failover_mode = 0 AND drcs.is_failover_ready = 0 "
            "THEN 'WARNING'") in code
    assert "CASE WHEN ars.connected_state_desc = 'DISCONNECTED' THEN 'CRITICAL' ELSE 'OK' END" in code
    assert "WHEN COALESCE(c.quorum_state_desc, '') <> 'NORMAL_QUORUM' THEN 'WARNING'" in code
    assert "IF EXISTS (SELECT 1 FROM sys.availability_groups)" in code
    assert code.index("@rpo_warning_seconds THEN") < code.index("WHEN drs.synchronization_health_desc = 'HEALTHY' THEN 'OK'")


# -- gap 7, 8, 9, 10 --------------------------------------------------------------------------------

def test_the_snapshot_transaction_that_holds_the_version_store_is_named_and_graded():
    code = _code("120_sqlserver_version_store.sql")
    assert "FROM sys.dm_tran_active_snapshot_database_transactions AS t" in code
    assert "WHEN t.elapsed_time_seconds >= @snapshot_critical_seconds THEN 'CRITICAL'" in code
    assert "client_ip=" in code and "login=" in code
    assert "FROM tempdb.sys.database_files" in code, "dm_db_file_space_usage.total_page_count is 2012+"


def test_the_persistent_version_store_is_read_only_where_its_view_exists():
    code = _code("120_sqlserver_version_store.sql")
    assert "IF OBJECT_ID('sys.dm_tran_persistent_version_store_stats') IS NOT NULL" in code
    assert "EXEC sys.sp_executesql N'" in code and "BEGIN CATCH" in code
    assert "d.is_accelerated_database_recovery_on = 1" in code


def test_days_to_full_comes_from_the_instances_own_backup_history_of_the_database_there_now():
    code = _code("121_sqlserver_days_to_full.sql")
    assert "FROM msdb.dbo.backupset AS bs" in code and "WHERE bs.type = 'D'" in code
    assert "AND bs.database_guid = rs.database_guid" in code
    assert "CROSS APPLY sys.dm_os_volume_stats(mf.database_id, mf.file_id) AS v" in code
    assert "f.available_mb / f.mb_per_day < @critical_days THEN 'CRITICAL'" in code
    assert "without_rate=" in code and "free space inside the files not counted" in code
    legacy = [v for v in _metrics()["STORAGE_DAYS_TO_FULL"]["variants"] if v.get("max_major_version") == 10]
    assert legacy and legacy[0]["supported"] is False and legacy[0]["unsupported_reason"]


def test_a_damaged_backup_pages_a_backup_without_checksums_is_noted_and_an_unkept_key_warns():
    code = _code("122_sqlserver_backup_integrity.sql")
    assert "AND bs.is_damaged = 1" in code and "'CRITICAL'" in code
    no_checksum = code[code.index("'no_checksum :: '"):]
    assert "'LOGGING'" in no_checksum[:200]
    assert "WHERE c.pvt_key_last_backup_date IS NULL" in code
    assert "FROM sys.all_columns WHERE object_id = OBJECT_ID('sys.certificates')" in code, "2012+ column"
    assert "msdb.sys.all_columns" in code, "backupset.encryptor_thumbprint is 2014+"
    assert "'summary'" in code, "a clean instance reads OK, not NO_DATA"


def test_an_engine_that_never_had_an_update_is_said():
    """14.0.1000.169, the build of the installation media of 2017, was OK: from that version there is no service pack to be below."""
    code = _code("123_sqlserver_build_support.sql")
    assert "@major >= 14 AND @level = 'RTM' AND SERVERPROPERTY('ProductUpdateReference') IS NULL" in code
    assert code.index("@warning_days_before_end THEN 'LOGGING'") < code.index("WHEN @never_updated = 1 THEN 'LOGGING'") < code.index("ELSE 'OK'")
    assert ", finding=never updated" in code


@pytest.mark.parametrize("name", ["016_sqlserver_backup_job_status.sql", "legacy_2008r2/016_sqlserver_backup_job_status.sql"])
def test_a_backup_job_is_told_by_what_its_steps_do(name):
    """"UpdateIsFull" stood as one server's backup job, and three jobs called "Back Up Database" of another were not found."""
    code = _code(name)
    jobs = code[code.index("backup_jobs AS"):code.index("latest_run AS")]
    assert "s.command LIKE '%BACKUP DATABASE%' OR s.command LIKE '%BACKUP LOG%'" in jobs and "s.command LIKE '%EXEC%BACKUP%'" in jobs
    assert "NOT LIKE '%DISK%=%''NUL''%'" in jobs, "a log backed up to nowhere is no backup"
    assert "j.name LIKE '%FULL%'" not in code and "j.name LIKE '%LOG%'" not in code
    assert "s.subsystem = 'SSIS' AND j.name LIKE '%backup%'" in jobs, "a maintenance plan's step does not say what it does"


def test_a_version_past_its_support_is_found_from_dates_the_json_states():
    settings = _metrics()["SQL_BUILD_SUPPORT"]["variants"][0]["sql_settings"]
    assert settings["end_of_support_13"] == 20260714 and settings["end_of_support_11"] == 20220712
    assert settings["end_of_support_17"] == 20360106, "Microsoft Lifecycle, SQL Server 2025: the extended end date"
    code = _code("123_sqlserver_build_support.sql")
    assert "WHEN @end > 0 AND @days_left < 0 THEN 'WARNING'" in code
    assert "WHEN @floor > 0 AND @build < @floor THEN 'WARNING'" in code
    assert "not stated (sql_settings end_of_support_" in code


# -- (d) 3, 4, 5, 7, 8, 9, 10, 12 -------------------------------------------------------------------

@pytest.mark.parametrize("name", ["009_sqlserver_blocking_sessions.sql", "legacy_2008r2/009_sqlserver_blocking_sessions.sql"])
def test_blocking_pages_on_how_long_it_lasted_and_a_short_queue_is_recorded(name):
    code = _code(name)
    assert ("WHEN h.blocked_sessions >= @blocking_critical_sessions AND h.max_wait_seconds >= "
            "@blocking_warning_seconds THEN 'CRITICAL'") in code
    assert "WHEN h.max_wait_seconds >= @blocking_warning_seconds THEN 'WARNING'" in code
    assert "WHEN h.blocked_sessions > 0 THEN 'LOGGING'" in code
    assert "WHEN h.blocked_sessions >= 10 THEN 'CRITICAL'" not in code


@pytest.mark.parametrize("name", ["003_sqlserver_connections.sql", "legacy_2008r2/003_sqlserver_connections.sql"])
def test_one_blocking_event_pages_once_not_also_on_the_connections_row(name):
    server_row = _code(name).split("UNION ALL")[0]
    assert "WHEN st.blocked_sessions > 0 THEN 'LOGGING'" in server_row


@pytest.mark.parametrize("name", ["006_sqlserver_data_file_space.sql", "legacy_2008r2/006_sqlserver_data_file_space.sql"])
def test_a_data_file_is_graded_by_its_filegroups_space_when_no_file_of_it_can_grow(name):
    code = _code(name)
    assert "WHEN mf.max_size = 0 OR mf.growth = 0 THEN 0" in code
    assert "MAX(can_grow) AS fg_can_grow" in code
    assert "WHEN g.fg_can_grow = 0 AND x.fg_used_pct >= @fg_critical_pct THEN ''CRITICAL''" in code
    assert "WHEN g.fg_can_grow = 0 AND x.fg_used_pct >= @fg_warning_pct THEN ''WARNING''" in code
    assert "WHEN mf.max_size = 0 THEN ''CRITICAL''" not in code, "a pre-sized file at 10 % used pages no more"
    assert "@fg_warning_pct = @fg_warning_pct, @fg_critical_pct = @fg_critical_pct;" in code
    assert "filegroup=" in code and "tablespace=" not in code, "the Oracle-only size reader keys on tablespace"


def test_the_engines_own_statistics_threshold_replaces_a_fixed_fifth():
    code = _code("062_sqlserver_statistics_age.sql")
    assert "SQRT(1000.0 * sp.rows)" in code and "500 + 0.20 * sp.rows" in code
    assert "compatibility_level FROM sys.databases WHERE database_id = DB_ID()) >= 130" in code
    assert "(sp.rows * 0.20)" not in code


def test_fragmentation_and_vlfs_follow_microsoft_not_a_fixed_alarm():
    assert "THEN 'LOGGING' ELSE 'OK' END AS varchar(16)) AS status" in _code("061_sqlserver_index_fragmentation.sql")
    vlf = _code("067_sqlserver_vlf_count.sql")
    assert "DECLARE @vlf_critical_count int = 100000;" in vlf and "vlf_count >= 10000 THEN" not in vlf


@pytest.mark.parametrize("name", ["017_sqlserver_errorlog_recent_critical.sql",
                                  "legacy_2008r2/017_sqlserver_errorlog_recent_critical.sql"])
def test_a_full_log_or_filegroup_in_the_error_log_is_critical_not_another_severity_17(name):
    code = _code(name)
    for kind in ("ERROR_9002_LOG_FULL", "ERROR_1105_FILEGROUP_FULL"):
        assert f"('{kind}')" in code, "in @critical_types"
    assert code.index("N'%Error: 9002,%'") < code.index("N'%Severity: 17%' THEN")
    assert code.index("N'%Error: 1105,%'") < code.index("N'%Severity: 17%' THEN")


def test_the_memory_setting_alarm_says_which_rule_it_applied():
    assert "', rule=the OS keeps the larger of '" in _code("114_sqlserver_memory_config.sql")
