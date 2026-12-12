"""Oracle's counters since startup are graded between two reads, never as they stand (2.1.0).

An Oracle instance counts most of what matters since it started: each datafile's read time on 8i and 9i
(``v$filestat``), the times the PGA overran its target, the time each wait class took, and - in a table that
outlives a restart - each DBMS_JOB's failures since its last success. Graded as it stands, such a count says
what the instance did last month: a disk that went slow today stays OK behind weeks of good reads, one PGA
overrun warns until the next restart, a job that failed again tonight reads like the one that failed last
week. The question is always about the interval between two collections.

Since 2.1.0 that is a ``store`` metric's work (plan audits/20261211_plan_metrics_read_from_the_store.md): the
source stores its totals, the store file is handed the newest reads in ``DBABRAIN_STORE_READS`` and grades
the difference. These tests hold each Oracle one to the rules that make the difference honest - the first
read has nothing to pair, a restart is no figure, a pair too far apart or a stale newest read is not graded,
one slow interval alone is a spike and not a finding, a store that cannot answer says so - and hold that
every graded row names the stored rows it was made from.
"""
from __future__ import annotations

import dataclasses
import importlib.util
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from dbabrain.lib.interval_rates import message_fields
from dbabrain.metrics import collector
from dbabrain.metrics.definitions import load_metric_definitions
from dbabrain.metrics.models import MetricTarget

REPO = Path(__file__).resolve().parents[2]
SHIPPED = REPO / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"
STORE = REPO / "dbabrain" / "metrics" / "collectors" / "store"
ORACLE = REPO / "dbabrain" / "metrics" / "collectors" / "oracle"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, STORE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


io = _load("oracle_file_read_latency_interval")
pga = _load("oracle_pga_over_allocation")
waits = _load("oracle_wait_class_share")
jobs = _load("oracle_dbms_job_failures")

_BASE = datetime.now(timezone.utc).replace(microsecond=0)


@pytest.fixture(autouse=True)
def _base_is_this_test_s_now():
    """Each test's moments are counted back from when it runs: the end-to-end runs read the store back over the
    metric's window from the clock, and a base taken at import was ten minutes old by the time the whole suite
    reached them (2.1.0's public run)."""
    global _BASE
    _BASE = datetime.now(timezone.utc).replace(microsecond=0)
SINCE = "2026-11-01 06:00:00"


def _at(minutes_ago: float) -> str:
    return (_BASE - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _handover(*reads, state="ok", as_of_minutes=0):
    """``reads``: ``(minutes_ago, {item: fields})``, newest first; result ids numbered as they come."""
    ids = iter(range(1, 1000))
    body = []
    for minutes, items in reads:
        body.append({"collected_at": _at(minutes),
                     "items": {item: {"result_id": next(ids), **fields} for item, fields in items.items()}})
    return {"state": state, "as_of": _at(as_of_minutes), "reads": body}


def _cited(row) -> list[str]:
    return message_fields(row["message"])["source_ids"].split("|")


def _definitions():
    return {metric.metric_code: metric for metric in load_metric_definitions(SHIPPED)}


def _entry(code: str) -> dict:
    return next(m for m in json.loads(SHIPPED.read_text(encoding="utf-8"))["metrics"] if m["metric_code"] == code)


# --------------------------------------------------------------------------- the catalog
@pytest.mark.parametrize("code, metric_id, source, category", [
    ("ORACLE_FILE_READ_LATENCY_INTERVAL", 358, "PERFORMANCE_IO_LATENCY", "performance"),
    ("ORACLE_PGA_OVER_ALLOCATION", 359, "ORACLE_PGA_USAGE", "capacity"),
    ("ORACLE_WAIT_CLASS_SHARE", 361, "ORACLE_WAIT_CLASS_TOTALS", "performance"),
    ("ORACLE_DBMS_JOB_FAILURES", 362, "JOB_FAILED", "jobs"),
])
def test_each_oracle_store_metric_is_declared_and_loads_after_its_source(code, metric_id, source, category):
    definitions = _definitions()
    metric = definitions[code]
    assert metric.collector_type == "store" and metric.db_type == "oracle" and metric.category == category
    assert metric.store_reads["metric_code"] == source and metric.store_reads["target"] == "same"
    assert _entry(code)["metric_id"] == metric_id
    assert definitions[source].category == category


def test_the_wait_class_totals_are_stored_raw_from_10g_and_said_absent_before():
    entry = _entry("ORACLE_WAIT_CLASS_TOTALS")
    assert entry["metric_id"] == 360 and entry["collector_type"] == "sql" and entry["report_policy"]["collect_only"]
    variants = {v["name"]: v for v in entry["variants"]}
    assert variants["oracle_10g_plus"]["file"] == "oracle/130_oracle_wait_class_totals.sql"
    assert variants["oracle_pre_10g_unsupported"]["supported"] is False
    sql = (ORACLE / "130_oracle_wait_class_totals.sql").read_text(encoding="utf-8")
    assert "FROM v$system_wait_class w" in sql and "WHERE w.wait_class <> 'Idle'" in sql
    assert "WHERE t.stat_name = 'DB time'" in sql and "counters_since=" in sql
    assert re.findall(r"'(OK|WARNING|CRITICAL|LOGGING)'", sql) == ["LOGGING", "LOGGING"]


def test_the_pga_over_allocation_row_carries_the_startup_it_counts_from():
    for name in ("127_oracle_pga_usage.sql", "127_oracle_pga_usage_9i.sql"):
        sql = (ORACLE / name).read_text(encoding="utf-8")
        assert ("|| ', counters_since=' || (SELECT TO_CHAR(startup_time, 'YYYY-MM-DD HH24:MI:SS') FROM v$instance)"
                in sql), name


def test_the_8i_9i_read_latency_runs_where_the_instance_keeps_no_interval_and_not_from_10g():
    metric = _definitions()["ORACLE_FILE_READ_LATENCY_INTERVAL"]
    target = MetricTarget(target_id="ACME-192-0-2-20/ORCL", server_id="ACME-192-0-2-20", ip="192.0.2.20",
                          db_type="oracle", db_name="ORCL", credential_name="", platform="windows")

    def on(major):
        return dataclasses.replace(target, connection_info={"oracle_major_version": major})
    assert collector._metric_unsupported_reason(metric, on(8)) == ""
    assert collector._metric_unsupported_reason(metric, on(9)) == ""
    assert "v$filemetric" in collector._metric_unsupported_reason(metric, on(19))
    assert collector._resolve_metric_file_path(metric, on(8)).name == "oracle_file_read_latency_interval.py"


def test_the_9i_since_startup_file_stores_its_totals_and_grades_nothing():
    """An average since startup neither clears nor catches today: 358 grades the interval, 019 only stores."""
    sql = (ORACLE / "019_oracle_io_latency.sql").read_text(encoding="utf-8")
    code = " ".join(line.split("--", 1)[0] for line in sql.splitlines())
    assert re.findall(r"'(OK|WARNING|CRITICAL|LOGGING)'", code) == ["LOGGING"]
    for key in ("', reads='", "', writes='", "', io_stall_read_ms='", "', io_stall_write_ms='", "', counters_since='"):
        assert key in code, key
    legacy = (ORACLE / "legacy_8i" / "019_oracle_io_latency.sql").read_text(encoding="utf-8")
    assert re.findall(r"'(WARNING|CRITICAL)'", legacy) == [], "8i's file never graded"
    assert "ORACLE_FILE_READ_LATENCY_INTERVAL" in _entry("PERFORMANCE_IO_LATENCY")["note"]


# --------------------------------------------------------------------------- 8i / 9i datafile read time
IO_ENV = {"IO_READ_WARN_MS": "20", "IO_READ_CRIT_MS": "50", "IO_MIN_READS": "100", "SUSTAIN_INTERVALS": "2",
          "MAX_PAIR_SECONDS": "2700", "FRESH_READ_SECONDS": "600"}
FILE = "D:\\ORADATA\\ORCL\\USERS01.DBF"


def _file(reads, read_ms, writes=10, write_ms=100, since=SINCE, **extra):
    return {FILE: {"reads": str(reads), "io_stall_read_ms": str(read_ms), "writes": str(writes),
                   "io_stall_write_ms": str(write_ms), "counters_since": since, "interval_reads": None, **extra}}


def test_a_first_read_of_the_datafiles_has_nothing_to_pair():
    rows = io.evaluate(_handover((1, _file(1000, 5000))), IO_ENV)
    assert [(r["metric_item"], r["status"], r["metric_value"]) for r in rows] == [("datafiles", "OK", None)]
    assert "first read" in rows[0]["message"]


def test_reads_slow_over_two_intervals_are_critical_and_name_every_stored_row():
    # 1000 reads per interval at 60 ms, after a long fast history (5 ms over 1,000,000 reads).
    handover = _handover((1, _file(1_002_000, 5_120_000)), (16, _file(1_001_000, 5_060_000)),
                         (31, _file(1_000_000, 5_000_000)))
    row = io.evaluate(handover, IO_ENV)[0]
    assert (row["metric_item"], row["status"], row["metric_value"]) == (FILE, "CRITICAL", "60.00")
    assert "sustained 2 of 2" in row["message"] and sorted(_cited(row)) == ["1", "2", "3"]


def test_one_slow_interval_alone_is_a_spike_and_stays_ok():
    handover = _handover((1, _file(1_002_000, 5_065_000)), (16, _file(1_001_000, 5_005_000)),
                         (31, _file(1_000_000, 5_000_000)))
    row = io.evaluate(handover, IO_ENV)[0]
    assert row["status"] == "OK" and row["metric_value"] == "60.00" and "sustained 1 of 2" in row["message"]


def test_an_interval_with_too_few_reads_is_not_graded():
    handover = _handover((1, _file(1_000_050, 5_010_000)), (16, _file(1_000_020, 5_005_000)),
                         (31, _file(1_000_000, 5_000_000)))
    row = io.evaluate(handover, IO_ENV)[0]
    assert row["status"] == "OK" and "not graded: under 100 reads" in row["message"]


def test_a_restart_between_the_reads_is_not_a_figure():
    handover = _handover((1, _file(500, 1000, since="2026-12-11 02:00:00")), (16, _file(1_000_000, 5_000_000)))
    row = io.evaluate(handover, IO_ENV)[0]
    assert row["metric_item"] == "datafiles" and row["metric_value"] is None and "restarted" in row["message"]


def test_reads_with_no_time_kept_are_refused_not_zero_ms():
    # timed_statistics off - the estate's 8i servers: readtim and writetim stay 0.
    row = io.evaluate(_handover((1, _file(1_002_000, 0, write_ms=0)), (16, _file(1_000_000, 0, write_ms=0))), IO_ENV)[0]
    assert row["metric_value"] is None and "timed_statistics is off" in row["message"]


def test_a_previous_read_too_long_ago_is_not_graded():
    row = io.evaluate(_handover((1, _file(1_002_000, 5_120_000)), (61, _file(1_000_000, 5_000_000))), IO_ENV)[0]
    assert row["metric_value"] is None and "MAX_PAIR_SECONDS" in row["message"]


def test_a_stale_newest_read_is_not_graded_again():
    handover = _handover((16, _file(1_002_000, 5_120_000)), (31, _file(1_000_000, 5_000_000)), as_of_minutes=0)
    row = io.evaluate(handover, IO_ENV)[0]
    assert row["metric_value"] is None and "not graded again" in row["message"]


def test_a_store_that_could_not_answer_is_unknown():
    row = io.evaluate({"state": "store_error", "error": "store is down", "reads": []}, IO_ENV)[0]
    assert row["status"] == "UNKNOWN" and "store is down" in row["message"]


def test_a_read_the_instance_graded_on_its_own_interval_is_not_graded_again():
    handover = _handover((1, _file(1_002_000, 5_120_000, interval_reads="300")), (16, _file(1_001_000, 5_060_000)))
    row = io.evaluate(handover, IO_ENV)[0]
    assert row["metric_item"] == "datafiles" and "v$filemetric" in row["message"]


# --------------------------------------------------------------------------- PGA over-allocation
PGA_ENV = {"PGA_OVER_ALLOCATION_WARN_COUNT": "1", "FRESH_READ_SECONDS": "600"}


def _pga(count, since=SINCE):
    return {"over_allocation_count": {"metric_value": str(count), "counters_since": since}}


def test_a_pga_overrun_since_the_last_read_warns_and_names_both_reads():
    row = pga.evaluate(_handover((1, _pga(7)), (6, _pga(5))), PGA_ENV)[0]
    assert (row["status"], row["metric_value"]) == ("WARNING", "2") and sorted(_cited(row)) == ["1", "2"]


def test_an_old_pga_overrun_that_did_not_grow_is_ok():
    row = pga.evaluate(_handover((1, _pga(5)), (6, _pga(5))), PGA_ENV)[0]
    assert (row["status"], row["metric_value"]) == ("OK", "0")


@pytest.mark.parametrize("handover, said", [
    (_handover((1, _pga(5))), "first read"),
    (_handover((1, _pga(1, since="2026-12-11 01:00:00")), (6, _pga(5))), "restarted"),
    (_handover((1, _pga(3)), (6, _pga(5))), "went down"),
    (_handover((20, _pga(9)), (25, _pga(5))), "not graded again"),
])
def test_a_pga_pair_that_cannot_be_read_honestly_is_not_graded(handover, said):
    row = pga.evaluate(handover, PGA_ENV)[0]
    assert row["status"] == "OK" and row["metric_value"] is None and said in row["message"]


def test_a_pga_store_error_is_unknown():
    assert pga.evaluate({"state": "store_error", "error": "x"}, PGA_ENV)[0]["status"] == "UNKNOWN"


# --------------------------------------------------------------------------- wait-class share of DB time
WAIT_ENV = {"WAIT_CLASS_WARN_PCT": "30", "WAIT_CLASS_CRIT_PCT": "50", "WAIT_MIN_DB_TIME_SECONDS": "60",
            "WAIT_CLASSES_GRADED": "Application|Commit|Concurrency|Configuration", "SUSTAIN_INTERVALS": "2",
            "MAX_PAIR_SECONDS": "2700", "FRESH_READ_SECONDS": "600"}


def _waits(db_ms, commit_ms, user_io_ms, since=SINCE):
    return {"db_time": {"metric_value": str(db_ms), "counters_since": since},
            "class:Commit": {"metric_value": str(commit_ms), "counters_since": since},
            "class:User I/O": {"metric_value": str(user_io_ms), "counters_since": since}}


def _by_item(rows):
    return {row["metric_item"]: row for row in rows}


def test_commit_taking_most_of_db_time_over_two_intervals_is_critical_and_user_io_is_only_reported():
    # Each interval: 900 s of DB time, 540 s on commits (60 %), 300 s on User I/O (33 %).
    handover = _handover((1, _waits(10_800_000, 2_080_000, 1_600_000)), (16, _waits(9_900_000, 1_540_000, 1_300_000)),
                         (31, _waits(9_000_000, 1_000_000, 1_000_000)))
    rows = _by_item(waits.evaluate(handover, WAIT_ENV))
    assert (rows["class:Commit"]["status"], rows["class:Commit"]["metric_value"]) == ("CRITICAL", "60.0")
    assert rows["class:User I/O"]["status"] == "OK" and "reported, not graded" in rows["class:User I/O"]["message"]
    assert sorted(_cited(rows["class:Commit"]), key=int) == ["1", "2", "4", "5", "7", "8"]


def test_one_interval_of_commit_waits_alone_stays_ok():
    # The newest interval 60 % on commits, the one before it 3 %.
    handover = _handover((1, _waits(10_800_000, 2_080_000, 1_600_000)), (16, _waits(9_900_000, 1_540_000, 1_300_000)),
                         (31, _waits(9_000_000, 1_510_000, 1_000_000)))
    row = _by_item(waits.evaluate(handover, WAIT_ENV))["class:Commit"]
    assert row["status"] == "OK" and "sustained 1 of 2" in row["message"]


def test_an_idle_instance_s_few_seconds_of_waits_are_not_graded():
    handover = _handover((1, _waits(9_030_000, 1_020_000, 1_000_000)), (16, _waits(9_015_000, 1_010_000, 1_000_000)),
                         (31, _waits(9_000_000, 1_000_000, 1_000_000)))
    row = _by_item(waits.evaluate(handover, WAIT_ENV))["class:Commit"]
    assert row["status"] == "OK" and "under 60s of DB time" in row["message"]


@pytest.mark.parametrize("handover, said", [
    (_handover((1, _waits(9_000_000, 1, 1))), "first read"),
    (_handover((1, _waits(900, 1, 1, since="2026-12-11 01:00:00")), (16, _waits(9_000_000, 1, 1))), "restarted"),
    (_handover((1, _waits(9_000_000, 1, 1)), (61, _waits(8_000_000, 1, 1))), "MAX_PAIR_SECONDS"),
    (_handover((20, _waits(9_000_000, 1, 1)), (35, _waits(8_000_000, 1, 1))), "not graded again"),
    ({"state": "store_error", "error": "store is down"}, "store is down"),
])
def test_a_wait_pair_that_cannot_be_read_honestly_is_one_row_saying_why(handover, said):
    rows = waits.evaluate(handover, WAIT_ENV)
    assert [row["metric_item"] for row in rows] == ["wait_classes"] and said in rows[0]["message"]
    assert rows[0]["status"] == ("UNKNOWN" if handover.get("state") == "store_error" else "OK")


# --------------------------------------------------------------------------- DBMS_JOB failures
JOB_ENV = {"JOB_FAILURES_WARN_COUNT": "1", "JOB_BROKEN_STATUS": "CRITICAL", "FRESH_READ_SECONDS": "600"}


def _jobs(**failing):
    """``job_<n>=(failures, broken)``."""
    return {f"dbms_job:{name[4:]}": {"metric_value": str(count), "broken": broken}
            for name, (count, broken) in failing.items()}


def test_a_job_that_failed_again_since_the_last_read_warns_and_names_both_rows():
    rows = _by_item(jobs.evaluate(_handover((1, _jobs(job_21=(3, "N"))), (16, _jobs(job_21=(1, "N")))), JOB_ENV))
    row = rows["dbms_job:21"]
    assert (row["status"], row["metric_value"]) == ("WARNING", "2") and sorted(_cited(row)) == ["1", "2"]
    assert rows["dbms_jobs"]["status"] == "OK"


def test_a_job_failing_for_the_first_time_was_absent_from_the_read_before():
    rows = _by_item(jobs.evaluate(_handover((1, _jobs(job_7=(1, "N"))), (16, {})), JOB_ENV))
    assert rows["dbms_job:7"]["status"] == "WARNING" and _cited(rows["dbms_job:7"]) == ["1"]


def test_a_job_that_succeeded_and_failed_again_counts_its_new_failures():
    row = _by_item(jobs.evaluate(_handover((1, _jobs(job_4=(2, "N"))), (16, _jobs(job_4=(5, "N")))), JOB_ENV))["dbms_job:4"]
    assert (row["status"], row["metric_value"]) == ("WARNING", "2")


def test_a_job_oracle_broke_after_failing_is_critical():
    row = _by_item(jobs.evaluate(_handover((1, _jobs(job_9=(16, "Y"))), (16, _jobs(job_9=(15, "N")))), JOB_ENV))["dbms_job:9"]
    assert row["status"] == "CRITICAL" and "no longer runs" in row["message"]


def test_a_job_still_failing_without_a_new_failure_is_no_new_row():
    rows = jobs.evaluate(_handover((1, _jobs(job_9=(16, "Y"))), (16, _jobs(job_9=(16, "Y")))), JOB_ENV)
    assert [row["metric_item"] for row in rows] == ["dbms_jobs"] and "0 DBMS_JOB job(s)" in rows[0]["message"]


@pytest.mark.parametrize("handover, said, status", [
    (_handover((1, _jobs(job_1=(1, "N")))), "first read", "OK"),
    (_handover((20, _jobs(job_1=(2, "N"))), (35, {})), "not compared again", "OK"),
    ({"state": "store_error", "error": "store is down"}, "store is down", "UNKNOWN"),
])
def test_a_job_pair_that_cannot_be_compared_is_one_row_saying_why(handover, said, status):
    rows = jobs.evaluate(handover, JOB_ENV)
    assert [(row["metric_item"], row["status"]) for row in rows] == [("dbms_jobs", status)]
    assert said in rows[0]["message"]


def test_every_oracle_store_row_with_a_figure_names_its_sources():
    handovers = [
        (io, _handover((1, _file(1_002_000, 5_120_000)), (16, _file(1_001_000, 5_060_000))), IO_ENV),
        (pga, _handover((1, _pga(7)), (6, _pga(5))), PGA_ENV),
        (waits, _handover((1, _waits(10_800_000, 2_080_000, 1_600_000)), (16, _waits(9_900_000, 1_540_000, 1_300_000))),
         WAIT_ENV),
        (jobs, _handover((1, _jobs(job_21=(3, "N"))), (16, _jobs(job_21=(1, "N")))), JOB_ENV),
    ]
    for module, handover, env in handovers:
        for row in module.evaluate(handover, env):
            assert set(row) == {"metric_item", "metric_value", "metric_unit", "status", "message"}
            if row["metric_value"] is not None:
                assert "source_ids" in message_fields(row["message"]), (module.__name__, row)


def test_the_pga_store_metric_runs_end_to_end_through_metric_batch(tmp_path):
    from conftest import metric_run

    from dbabrain.metrics.models import MetricResult
    from dbabrain.metrics.storage import MetricStore

    target = MetricTarget(target_id="ACME-192-0-2-20/ORCL", server_id="ACME-192-0-2-20", ip="192.0.2.20",
                          db_type="oracle", db_name="ORCL", credential_name="", platform="linux")
    store = MetricStore(tmp_path / "store.sqlite")
    rows = [MetricResult(target_id=target.target_id, server_id=target.server_id, ip=target.ip, db_type="oracle",
                         db_name="ORCL", metric_code="ORACLE_PGA_USAGE", metric_item="over_allocation_count",
                         metric_value=str(count), metric_unit="count", status="LOGGING", importance=1,
                         message=f"over_allocation_count={count}, counters_since={SINCE}, since startup: times",
                         collected_at=_at(minutes))
            for minutes, count in ((6, 5), (0.1, 8))]
    store.insert_results(run_id=metric_run(store, 1), results=rows)
    collector._STORE_READER[0] = store
    try:
        results = collector._collect_metric_batch(
            target=target, planned=[(_definitions()["ORACLE_PGA_OVER_ALLOCATION"], 3)], secrets={})[0]
    finally:
        collector._STORE_READER[0] = None
    assert [(row.metric_item, row.status, row.metric_value) for row in results] == [
        ("over_allocation_count", "WARNING", "3")]
    assert "source_metric=ORACLE_PGA_USAGE" in results[0].message
