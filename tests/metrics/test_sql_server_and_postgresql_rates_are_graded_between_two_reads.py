"""SQL Server's log writes and PostgreSQL's workload are graded between two reads, not on one (2.1.0).

The totals behind these questions were already stored every 15 minutes and graded by nobody: a total read
once is an average over the whole uptime, where a bad afternoon last month keeps a figure red and a storm
today is diluted by every good hour before it. PERFORMANCE_LOG_BY_DATABASE kept each database's log writes
and their stall; PERFORMANCE_WORKLOAD_COUNTERS kept PostgreSQL's blocks, transactions, rollbacks, deadlocks,
temp files and session outcomes; POSTGRES_CHECKPOINT_PRESSURE kept the timed and requested checkpoints. The
audits of 2026-12-11 held them against the published lines (Microsoft's 10 - 15 ms for I/O waits held over
two collections; pgwatch's 98 % cache hit and 10 % rollbacks; the 40 / 70 % requested-checkpoint rule
approved in 1.145 and applied nowhere).

Since 2.1.0 each is a ``store`` metric that is handed those reads (plan
audits/20261211_plan_metrics_read_from_the_store.md) and grades the interval in its own file. These tests
hold every outcome of each file against fixtures of ``DBABRAIN_STORE_READS``: a first read with nothing to
pair, a pair graded and naming the rows it used, a reset refused, a pair too far apart refused, a newest
read that is not this pass's left alone, a level reached once is not sustained, a store that could not
answer is UNKNOWN; and that the shipped catalog declares each and the engine runs one end to end.
"""
from __future__ import annotations

import importlib.util
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from conftest import metric_run

from dbabrain.lib.interval_rates import message_fields
from dbabrain.metrics import collector
from dbabrain.metrics.definitions import load_metric_definitions
from dbabrain.metrics.models import MetricResult, MetricTarget
from dbabrain.metrics.storage import MetricStore
from conftest import present_copies

REPO = Path(__file__).resolve().parents[2]
STORE = REPO / "dbabrain" / "metrics" / "collectors" / "store"
PG = REPO / "dbabrain" / "metrics" / "collectors" / "postgresql"
CATALOGS = tuple(present_copies(REPO / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json",
            REPO / "data" / "metric_definitions.json"))


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, STORE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


log_write = _load("sqlserver_log_write_interval")
workload = _load("postgresql_workload_interval")
checkpoint = _load("postgresql_checkpoint_interval")

#: One "now" for the module, so a stored moment and the hand-over's as_of never cross a second apart.
_BASE = datetime.now(timezone.utc).replace(microsecond=0)


@pytest.fixture(autouse=True)
def _base_is_this_test_s_now():
    """Each test's moments are counted back from when it runs: the end-to-end runs read the store back over the
    metric's window from the clock, and a base taken at import was ten minutes old by the time the whole suite
    reached them (2.1.0's public run)."""
    global _BASE
    _BASE = datetime.now(timezone.utc).replace(microsecond=0)
SINCE = "2026-12-01 00:00:00"


def _at(minutes_ago: float) -> str:
    return (_BASE - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _handover(source: str, reads: list[tuple[float, dict[str, dict]]], *, as_of: float = 0) -> dict:
    """``reads``: ``[(minutes_ago, {item: fields})]`` newest first; each item gets a fresh result_id."""
    ids = iter(range(1, 1000))
    body = []
    for minutes, items in reads:
        body.append({"collected_at": _at(minutes), "items": {
            item: {"result_id": next(ids), "metric_code": source, **fields} for item, fields in items.items()}})
    return {"state": "ok" if body else "none", "metric_code": source, "target": "same", "as_of": _at(as_of),
            "reads": body}


def _cited_ids(row: dict) -> list[str]:
    return message_fields(row["message"])["source_ids"].split("|")


ERROR = {"state": "store_error", "error": "the store is down", "reads": []}


# --------------------------------------------------------------------------- the catalog
def test_the_shipped_catalogs_declare_each_store_metric_after_its_source():
    expected = {"PERFORMANCE_LOG_WRITE_INTERVAL": (348, "sqlserver", "PERFORMANCE_LOG_BY_DATABASE"),
                "POSTGRES_WORKLOAD_INTERVAL": (349, "postgresql", "PERFORMANCE_WORKLOAD_COUNTERS"),
                "POSTGRES_CHECKPOINT_INTERVAL": (350, "postgresql", "POSTGRES_CHECKPOINT_PRESSURE"),
                "POSTGRES_IDENTITY_CHANGE": (351, "postgresql", "POSTGRES_IDENTITY_ROLE"),
                "POSTGRES_SETTINGS_CHANGE": (352, "postgresql", "SQL_CONFIGURATION")}
    for path in CATALOGS:
        definitions = {metric.metric_code: metric for metric in load_metric_definitions(path)}
        raw = {item["metric_code"]: item for item in json.loads(path.read_text(encoding="utf-8"))["metrics"]}
        for code, (metric_id, db_type, source) in expected.items():
            metric = definitions[code]
            assert (raw[code]["metric_id"], metric.db_type, metric.collector_type) == (metric_id, db_type, "store")
            assert metric.store_reads["metric_code"] == source and metric.store_reads["target"] == "same"
            assert metric.category == definitions[source].category, code


# --------------------------------------------------------------------------- SQL Server: log writes
LOG_ENV = {"LOG_WRITE_WARN_MS": "10", "LOG_WRITE_CRIT_MS": "50", "LOG_MIN_WRITES": "100", "SUSTAIN_INTERVALS": "2",
           "MAX_PAIR_SECONDS": "2700", "FRESH_READ_SECONDS": "600"}


def _log(*reads, since=SINCE, as_of=0):
    """``reads``: ``(minutes_ago, {database: (writes, stall_ms)})`` newest first."""
    return _handover("PERFORMANCE_LOG_BY_DATABASE", [
        (minutes, {name: {"log_writes": str(writes), "log_write_stall_ms": str(stall), "counters_since": since}
                   for name, (writes, stall) in databases.items()}) for minutes, databases in reads], as_of=as_of)


def _by_item(rows):
    return {row["metric_item"]: row for row in rows}


def test_log_writes_slow_over_two_intervals_are_graded_per_database_and_name_their_rows():
    rows = _by_item(log_write.evaluate(_log((1, {"Sales": (3000, 36000), "Quiet": (3000, 3000)}),
                                            (16, {"Sales": (2000, 24000), "Quiet": (2000, 2000)}),
                                            (31, {"Sales": (1000, 12000), "Quiet": (1000, 1000)})), LOG_ENV))
    assert rows["Sales"]["status"] == "WARNING" and rows["Sales"]["metric_value"] == "12.00"
    assert "sustained 2 of 2" in rows["Sales"]["message"]
    assert rows["Quiet"]["status"] == "OK" and rows["Quiet"]["metric_value"] == "1.00"
    fields = message_fields(rows["Sales"]["message"])
    assert fields["source_metric"] == "PERFORMANCE_LOG_BY_DATABASE" and len(_cited_ids(rows["Sales"])) == 3
    assert {row["metric_unit"] for row in rows.values()} == {"ms"}


def test_one_slow_interval_alone_is_not_sustained_and_stays_ok():
    rows = _by_item(log_write.evaluate(_log((1, {"Sales": (3000, 61000)}), (16, {"Sales": (2000, 2000)}),
                                            (31, {"Sales": (1000, 1000)})), LOG_ENV))
    assert rows["Sales"]["status"] == "OK" and rows["Sales"]["metric_value"] == "59.00"
    assert "sustained 1 of 2" in rows["Sales"]["message"]


def test_fewer_writes_than_the_floor_are_not_graded_however_slow():
    rows = _by_item(log_write.evaluate(_log((1, {"Idle": (20, 2000)}), (16, {"Idle": (10, 1000)}),
                                            (31, {"Idle": (0, 0)})), LOG_ENV))
    assert rows["Idle"]["status"] == "OK" and "enough_writes=no" in rows["Idle"]["message"]


def test_critical_needs_both_intervals_at_the_critical_line():
    rows = _by_item(log_write.evaluate(_log((1, {"Sales": (3000, 160000)}), (16, {"Sales": (2000, 100000)}),
                                            (31, {"Sales": (1000, 40000)})), LOG_ENV))
    assert rows["Sales"]["status"] == "CRITICAL"


def test_an_engine_restart_between_the_reads_is_a_reset_not_a_figure():
    handover = _log((1, {"Sales": (10, 100)}), since="2026-12-11 00:00:00")
    handover["reads"] += _log((16, {"Sales": (5000, 9000)}))["reads"]
    row = _by_item(log_write.evaluate(handover, LOG_ENV))["instance"]
    assert row["metric_value"] is None and "restarted" in row["message"]


def test_a_database_whose_totals_went_down_is_refused_alone():
    rows = _by_item(log_write.evaluate(_log((1, {"Sales": (3000, 36000), "Restored": (5, 5)}),
                                            (16, {"Sales": (2000, 24000), "Restored": (900, 900)}),
                                            (31, {"Sales": (1000, 12000), "Restored": (800, 800)})), LOG_ENV))
    assert rows["Restored"]["metric_value"] is None and "went down" in rows["Restored"]["message"]
    assert rows["Sales"]["status"] == "WARNING"


def test_a_new_database_has_nothing_to_pair_yet():
    rows = _by_item(log_write.evaluate(_log((1, {"New": (100, 100)}), (16, {"Old": (10, 10)})), LOG_ENV))
    assert rows["New"]["metric_value"] is None and "first read of this database" in rows["New"]["message"]


@pytest.mark.parametrize("handover, said", [
    (_log((1, {"Sales": (10, 10)})), "first read"),
    (_log(), "first read"),
    (_log((1, {"Sales": (3000, 3000)}), (61, {"Sales": (1000, 1000)})), "not graded (MAX_PAIR_SECONDS"),
    (_log((12, {"Sales": (3000, 3000)}), (27, {"Sales": (1000, 1000)})), "not graded again"),
])
def test_a_first_read_a_pair_too_far_apart_and_a_stale_newest_read_grade_nothing(handover, said):
    rows = log_write.evaluate(handover, LOG_ENV)
    assert len(rows) == 1 and rows[0]["status"] == "OK" and rows[0]["metric_value"] is None
    assert said in rows[0]["message"]


def test_a_store_that_could_not_answer_is_unknown_for_the_log_writes():
    row = log_write.evaluate(ERROR, LOG_ENV)[0]
    assert row["status"] == "UNKNOWN" and "the store is down" in row["message"]


# --------------------------------------------------------------------------- PostgreSQL: workload rates
WORK_ENV = {"CACHE_HIT_WARN_PCT": "98", "CACHE_MIN_LOOKUPS": "10000", "ROLLBACK_WARN_PCT": "10",
            "ROLLBACK_MIN_TRANSACTIONS": "100", "DEADLOCKS_WARN_COUNT": "1", "SESSIONS_FATAL_WARN_COUNT": "1",
            "SUSTAIN_INTERVALS": "2", "MAX_PAIR_SECONDS": "2700", "FRESH_READ_SECONDS": "600"}


def _work(*reads, since=SINCE, as_of=0):
    """``reads``: ``(minutes_ago, {item: total})`` newest first."""
    return _handover("PERFORMANCE_WORKLOAD_COUNTERS", [
        (minutes, {item: {"metric_value": str(value), "counters_since": since} for item, value in totals.items()})
        for minutes, totals in reads], as_of=as_of)


def _totals(step: int, *, reads_per_step=100, rollbacks_per_step=5, deadlocks=0, fatal=0, temp=0) -> dict:
    return {"page_lookups": 100000 * step, "page_reads": reads_per_step * step, "transactions": 1000 * step,
            "transactions_rolled_back": rollbacks_per_step * step, "deadlocks": deadlocks, "sessions_fatal": fatal,
            "temp_files": temp, "temp_bytes": temp * 1024, "sessions_killed": 0, "sessions_abandoned": 0}


def test_a_healthy_interval_reads_each_rate_ok_and_names_its_rows():
    rows = _by_item(workload.evaluate(_work((1, _totals(3)), (16, _totals(2)), (31, _totals(1))), WORK_ENV))
    assert rows["cache_hit"]["metric_value"] == "99.90" and rows["cache_hit"]["status"] == "OK"
    assert rows["rollback_share"]["metric_value"] == "0.50" and rows["rollback_share"]["status"] == "OK"
    assert rows["deadlocks"]["status"] == "OK" and rows["temp_files"]["status"] == "LOGGING"
    assert rows["sessions_killed"]["status"] == "LOGGING"
    assert message_fields(rows["cache_hit"]["message"])["source_metric"] == "PERFORMANCE_WORKLOAD_COUNTERS"
    assert len(_cited_ids(rows["cache_hit"])) == 6, "page_reads and page_lookups of three reads"


def test_a_cache_hit_below_the_line_for_two_intervals_is_a_warning_and_for_one_is_not():
    sustained = _by_item(workload.evaluate(_work((1, _totals(3, reads_per_step=5000)), (16, _totals(2, reads_per_step=5000)),
                                                 (31, _totals(1, reads_per_step=5000))), WORK_ENV))
    assert sustained["cache_hit"]["status"] == "WARNING" and sustained["cache_hit"]["metric_value"] == "95.00"
    once = _work((1, {**_totals(3), "page_reads": 5200}), (16, _totals(2)), (31, _totals(1)))
    assert _by_item(workload.evaluate(once, WORK_ENV))["cache_hit"]["status"] == "OK"


def test_rollbacks_above_the_line_for_two_intervals_are_a_warning():
    rows = _by_item(workload.evaluate(_work((1, _totals(3, rollbacks_per_step=200)), (16, _totals(2, rollbacks_per_step=200)),
                                            (31, _totals(1, rollbacks_per_step=200))), WORK_ENV))
    assert rows["rollback_share"]["status"] == "WARNING" and rows["rollback_share"]["metric_value"] == "20.00"


def test_a_deadlock_or_a_fatal_session_end_in_the_interval_is_a_warning_at_once():
    rows = _by_item(workload.evaluate(_work((1, _totals(2, deadlocks=3, fatal=1)), (16, _totals(1))), WORK_ENV))
    assert (rows["deadlocks"]["metric_value"], rows["deadlocks"]["status"]) == ("3", "WARNING")
    assert rows["sessions_fatal"]["status"] == "WARNING"
    assert rows["cache_hit"]["status"] == "OK", "one interval of a rate is never sustained"


def test_temp_files_are_told_with_their_bytes_and_not_graded():
    rows = _by_item(workload.evaluate(_work((1, _totals(2, temp=4)), (16, _totals(1))), WORK_ENV))
    assert rows["temp_files"]["metric_value"] == "4" and "temp_bytes_in_interval=4096" in rows["temp_files"]["message"]


def test_a_version_without_session_outcomes_gives_no_row_for_them():
    older = {key: value for key, value in _totals(1).items() if not key.startswith("sessions_")}
    newer = {key: value for key, value in _totals(2).items() if not key.startswith("sessions_")}
    rows = _by_item(workload.evaluate(_work((1, newer), (16, older)), WORK_ENV))
    assert not any(item.startswith("sessions_") for item in rows)


@pytest.mark.parametrize("handover, said", [
    (_work((1, _totals(1))), "first read"),
    (_work((1, _totals(1)), since="2026-12-11 00:00:00"), "first read"),
    (_work((1, _totals(2)), (61, _totals(1))), "MAX_PAIR_SECONDS"),
    (_work((12, _totals(2)), (27, _totals(1))), "not graded again"),
    (_work((1, _totals(1)), (16, _totals(2))), "went down"),
])
def test_a_first_read_a_reset_a_far_pair_and_a_stale_read_grade_no_workload_rate(handover, said):
    rows = workload.evaluate(handover, WORK_ENV)
    assert [row["metric_item"] for row in rows] == ["workload"] and rows[0]["metric_value"] is None
    assert said in rows[0]["message"]


def test_a_stats_reset_between_the_reads_is_refused():
    handover = _work((1, _totals(1)), since="2026-12-11 00:00:00")
    handover["reads"] += _work((16, _totals(5)))["reads"]
    row = workload.evaluate(handover, WORK_ENV)[0]
    assert row["metric_item"] == "workload" and "counters reset" in row["message"]


def test_a_store_that_could_not_answer_is_unknown_for_the_workload():
    assert workload.evaluate(ERROR, WORK_ENV)[0]["status"] == "UNKNOWN"


# --------------------------------------------------------------------------- PostgreSQL: requested checkpoints
CHECK_ENV = {"CHECKPOINT_REQ_WARN_PCT": "40", "CHECKPOINT_REQ_CRIT_PCT": "70", "CHECKPOINT_MIN_COUNT": "3",
             "SUSTAIN_INTERVALS": "2", "MAX_PAIR_SECONDS": "2700", "FRESH_READ_SECONDS": "600"}


def _checkpoints(*reads, since=SINCE, as_of=0):
    """``reads``: ``(minutes_ago, timed, requested)`` newest first."""
    return _handover("POSTGRES_CHECKPOINT_PRESSURE", [
        (minutes, {"checkpoint_pressure": {"checkpoints_timed": str(timed), "checkpoints_req": str(requested),
                                           "counters_since": since}}) for minutes, timed, requested in reads],
        as_of=as_of)


def _one(rows):
    assert len(rows) == 1 and rows[0]["metric_item"] == "checkpoint_requested_share"
    return rows[0]


def test_requested_checkpoints_over_two_intervals_are_graded_and_name_their_rows():
    row = _one(checkpoint.evaluate(_checkpoints((1, 102, 16), (16, 101, 8), (31, 100, 0)), CHECK_ENV))
    assert row["status"] == "CRITICAL" and row["metric_value"] == "88.9"
    assert "sustained 2 of 2" in row["message"] and len(_cited_ids(row)) == 3


def test_one_interval_of_requested_checkpoints_is_not_sustained():
    row = _one(checkpoint.evaluate(_checkpoints((1, 102, 8), (16, 100, 0), (31, 97, 0)), CHECK_ENV))
    assert row["status"] == "OK" and row["metric_value"] == "80.0" and "sustained 1 of 2" in row["message"]


def test_fewer_checkpoints_than_the_floor_are_not_graded():
    row = _one(checkpoint.evaluate(_checkpoints((1, 100, 4), (16, 100, 2), (31, 100, 0)), CHECK_ENV))
    assert row["status"] == "OK" and row["metric_value"] == "100.0"


@pytest.mark.parametrize("handover, said", [
    (_checkpoints((1, 10, 1)), "first read"),
    (_checkpoints((1, 5, 0), (16, 100, 0)), "went down"),
    (_checkpoints((1, 103, 0), (61, 100, 0)), "MAX_PAIR_SECONDS"),
    (_checkpoints((12, 103, 0), (27, 100, 0)), "not graded again"),
])
def test_a_first_read_a_reset_a_far_pair_and_a_stale_read_grade_no_checkpoint_share(handover, said):
    row = _one(checkpoint.evaluate(handover, CHECK_ENV))
    assert row["status"] == "OK" and row["metric_value"] is None and said in row["message"]


def test_a_reset_marker_that_moved_is_refused_and_a_store_error_is_unknown():
    handover = _checkpoints((1, 1, 0), since="2026-12-11 00:00:00")
    handover["reads"] += _checkpoints((16, 100, 0))["reads"]
    assert "counters reset" in _one(checkpoint.evaluate(handover, CHECK_ENV))["message"]
    assert _one(checkpoint.evaluate(ERROR, CHECK_ENV))["status"] == "UNKNOWN"


def test_the_checkpoint_source_writes_counters_since_as_a_field_of_its_own():
    # The message ended "counters_since=<t> | cumulative since ...", so the parser read the note as the moment.
    for name in ("073_postgresql_checkpoint_pressure_17_plus.sql", "074_postgresql_checkpoint_pressure_pre_17.sql"):
        text = (PG / name).read_text(encoding="utf-8")
        assert "|| ', counters_since=' || s.counters_since\n        || ', note=" in text, name
        assert "' | cumulative" not in text, name


# --------------------------------------------------------------------------- the engine runs one end to end
SQL_TARGET = MetricTarget(target_id="ACME-192-0-2-20/MSSQL", server_id="ACME-192-0-2-20", ip="192.0.2.20",
                          db_type="sqlserver", db_name="master", credential_name="", platform="windows")


def test_the_log_write_metric_runs_end_to_end_through_metric_batch(tmp_path):
    store = MetricStore(tmp_path / "store.sqlite")
    rows = []
    for minutes, writes, stall in ((31, 1000, 12000), (16, 2000, 24000), (1, 3000, 36000)):
        message = (f"value=1, unit=bytes, counters_since={SINCE}, log_writes={writes}, "
                   f"log_write_stall_ms={stall}, source=dm_os_performance_counters+dm_io_virtual_file_stats")
        rows.append(MetricResult(target_id=SQL_TARGET.target_id, server_id=SQL_TARGET.server_id, ip=SQL_TARGET.ip,
                                 db_type="sqlserver", db_name="master", metric_code="PERFORMANCE_LOG_BY_DATABASE",
                                 metric_item="Sales", metric_value="1", metric_unit="bytes", status="OK",
                                 importance=1, message=message, collected_at=_at(minutes)))
    store.insert_results(run_id=metric_run(store, 1), results=rows)
    collector._STORE_READER[0] = store
    try:
        definitions = {metric.metric_code: metric for metric in load_metric_definitions(CATALOGS[0])}
        found = collector._collect_metric_batch(target=SQL_TARGET,
                                                planned=[(definitions["PERFORMANCE_LOG_WRITE_INTERVAL"], 3)],
                                                secrets={})[0]
    finally:
        collector._STORE_READER[0] = None
    assert [(row.metric_item, row.status, row.metric_value) for row in found] == [("Sales", "WARNING", "12.00")]
    assert re.search(r"source_ids=\d+\|\d+\|\d+", found[0].message)
