"""PostgreSQL's pg_stat_io reads are graded between two stored reads, not on the average since the counters started (2.1.0).

``PERFORMANCE_IO_LATENCY`` on PostgreSQL 16+ (087) divided ``pg_stat_io``'s ``read_time`` and ``write_time`` once:
an average since the counters started, which after weeks neither clears nor catches today. The operator,
2026-12-11: grade I/O latency over an interval, not since the engine started.

So 087 stores its totals and grades nothing (every row LOGGING, its thresholds gone from the catalog), and
``POSTGRES_IO_READ_LATENCY_INTERVAL`` - a ``store`` metric handed 087's newest reads - grades each backend type /
object / context's reads between two of them. Writes are reported, not graded: ``write_time`` is the write into
the kernel's cache, by the checkpointer and the background writer, which nobody waits for. With
``track_io_timing`` off no time was measured, and that is said - never 0 ms. These tests hold each outcome against
``DBABRAIN_STORE_READS`` fixtures - a first read, a pair, a reset, a pair too far apart, a stale newest read, a
level reached once, too few reads, a store that could not answer - and run the metric end to end.
"""
from __future__ import annotations

import dataclasses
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
COLLECTORS = REPO / "dbabrain" / "metrics" / "collectors"
CATALOGS = tuple(present_copies(REPO / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json",
            REPO / "data" / "metric_definitions.json", REPO / "data" / "metric_definitions.example.json"))
CODE = "POSTGRES_IO_READ_LATENCY_INTERVAL"
SOURCE = "PERFORMANCE_IO_LATENCY"


def _load():
    spec = importlib.util.spec_from_file_location("pg_io_reads",
                                                  COLLECTORS / "store" / "postgresql_io_read_latency_interval.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


io_reads = _load()

_BASE = datetime.now(timezone.utc).replace(microsecond=0)


@pytest.fixture(autouse=True)
def _base_is_this_test_s_now():
    """Each test's moments are counted back from when it runs: the end-to-end runs read the store back over the
    metric's window from the clock, and a base taken at import was ten minutes old by the time the whole suite
    reached them (2.1.0's public run)."""
    global _BASE
    _BASE = datetime.now(timezone.utc).replace(microsecond=0)
SINCE = "2026-12-01 00:00:00"
CLIENT = "client backend / relation / normal"
VACUUM = "autovacuum worker / relation / vacuum"
CHECKPOINTER = "checkpointer / relation / normal"
ENV = {"IO_READ_WARN_MS": "20", "IO_READ_CRIT_MS": "50", "IO_MIN_READS": "100", "SUSTAIN_INTERVALS": "2",
       "MAX_PAIR_SECONDS": "2700", "FRESH_READ_SECONDS": "600"}


def _at(minutes_ago: float) -> str:
    return (_BASE - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _row(reads, read_ms, writes=0, write_ms=0, since=SINCE) -> dict:
    return {"reads": str(reads), "io_stall_read_ms": str(read_ms), "writes": str(writes),
            "io_stall_write_ms": str(write_ms), "counters_since": since}


def _handover(*reads, as_of=0) -> dict:
    ids = iter(range(1, 1000))
    body = [{"collected_at": _at(minutes), "items": {item: {"result_id": next(ids), "metric_code": SOURCE, **fields}
                                                    for item, fields in items.items()}}
            for minutes, items in reads]
    return {"state": "ok" if body else "none", "metric_code": SOURCE, "target": "same", "as_of": _at(as_of),
            "reads": body}


def _three(client_ms: tuple[float, float], *, reads_per_interval=2000):
    """Three reads 15 minutes apart: client backends' two intervals at the given ms per read, vacuum fast,
    the checkpointer writing only."""
    newer, older = client_ms
    count = reads_per_interval
    return _handover(
        (1, {CLIENT: _row(50_000 + 2 * count, 100_000 + (older + newer) * count),
             VACUUM: _row(5_000 + 2 * count, 5_000 + 2 * count),
             CHECKPOINTER: _row(0, 0, 9_000, 27_000)}),
        (16, {CLIENT: _row(50_000 + count, 100_000 + older * count),
              VACUUM: _row(5_000 + count, 5_000 + count),
              CHECKPOINTER: _row(0, 0, 6_000, 18_000)}),
        (31, {CLIENT: _row(50_000, 100_000), VACUUM: _row(5_000, 5_000), CHECKPOINTER: _row(0, 0, 3_000, 9_000)}))


def _by_item(rows):
    return {row["metric_item"]: row for row in rows}


# --------------------------------------------------------------------------- the catalog
def test_the_metric_is_declared_in_every_copy_after_its_source_from_16():
    entries = []
    for path in CATALOGS:
        raw = {item["metric_code"]: item for item in json.loads(path.read_text(encoding="utf-8"))["metrics"]}
        entries.append(raw[CODE])
        definitions = {metric.metric_code: metric for metric in load_metric_definitions(path)}
        metric = definitions[CODE]
        assert (raw[CODE]["metric_id"], metric.db_type, metric.collector_type) == (371, "postgresql", "store")
        assert metric.store_reads["metric_code"] == SOURCE and metric.store_reads["target"] == "same"
        assert metric.category == definitions[SOURCE].category == "performance"
        assert {"LOGGING", "OK", "WARNING", "CRITICAL"} <= set(metric.store_reads["statuses"])
    assert all(entry == entries[0] for entry in entries), "the three copies state it alike"


def test_it_runs_where_pg_stat_io_exists_and_not_before_16():
    metric = {m.metric_code: m for m in load_metric_definitions(CATALOGS[0])}[CODE]
    target = MetricTarget(target_id="ACME-192-0-2-30/pg", server_id="ACME-192-0-2-30", ip="192.0.2.30",
                          db_type="postgresql", db_name="postgres", credential_name="", platform="linux")

    def on(major):
        return dataclasses.replace(target, connection_info={"postgresql_major_version": major})
    assert collector._metric_unsupported_reason(metric, on(16)) == ""
    assert collector._metric_unsupported_reason(metric, on(18)) == ""
    assert "pg_stat_io" in collector._metric_unsupported_reason(metric, on(15))
    assert collector._resolve_metric_file_path(metric, on(17)).name == "postgresql_io_read_latency_interval.py"


# --------------------------------------------------------------------------- 087 stores and grades nothing
def test_the_since_start_file_writes_every_row_logging_and_states_no_threshold():
    sql = (COLLECTORS / "postgresql" / "087_postgresql_io_latency.sql").read_text(encoding="utf-8")
    code = re.sub(r"\s+", " ", " ".join(line.split("--", 1)[0] for line in sql.splitlines()))
    assert code.count("CAST('LOGGING' AS varchar(16))") == 2, "the latency rows and the io_timing row"
    assert not re.search(r"'(OK|WARNING|CRITICAL)'", code)
    assert "params" not in code and "min_operations" not in code
    for key in ("', reads='", "', writes='", "', io_stall_read_ms='", "', io_stall_write_ms='",
                "', counters_since='"):
        assert key in code, key
    for path in CATALOGS:
        metric = next(m for m in json.loads(path.read_text(encoding="utf-8"))["metrics"]
                      if m["metric_code"] == SOURCE)
        variant = next(v for v in metric["variants"] if v["name"] == "postgresql_16_plus")
        assert "sql_settings" not in variant, path.name
        assert CODE in metric["note"]


# --------------------------------------------------------------------------- outcomes
def test_client_reads_slow_over_two_intervals_are_a_warning_and_name_every_stored_row():
    rows = _by_item(io_reads.evaluate(_three((25, 25)), ENV))
    assert rows[CLIENT]["status"] == "WARNING" and rows[CLIENT]["metric_value"] == "25.00"
    assert rows[CLIENT]["metric_unit"] == "ms_per_read" and "sustained 2 of 2" in rows[CLIENT]["message"]
    fields = message_fields(rows[CLIENT]["message"])
    assert fields["source_metric"] == SOURCE and len(fields["source_ids"].split("|")) == 3
    assert rows[VACUUM]["status"] == "OK" and rows[VACUUM]["metric_value"] == "1.00"


def test_critical_needs_both_intervals_at_the_critical_line():
    assert _by_item(io_reads.evaluate(_three((70, 55)), ENV))[CLIENT]["status"] == "CRITICAL"
    assert _by_item(io_reads.evaluate(_three((70, 25)), ENV))[CLIENT]["status"] == "WARNING"


def test_writes_are_reported_not_graded():
    row = _by_item(io_reads.evaluate(_three((1, 1)), ENV))[CHECKPOINTER]
    assert row["status"] == "OK" and row["metric_value"] is None
    assert "write_ms=3.00" in row["message"] and "(reported, not graded)" in row["message"]


def test_one_slow_interval_alone_is_a_spike_and_stays_ok():
    row = _by_item(io_reads.evaluate(_three((90, 1)), ENV))[CLIENT]
    assert row["status"] == "OK" and row["metric_value"] == "90.00" and "sustained 1 of 2" in row["message"]


def test_fewer_reads_than_the_floor_are_not_graded_however_slow():
    row = _by_item(io_reads.evaluate(_three((400, 400), reads_per_interval=40), ENV))[CLIENT]
    assert row["status"] == "OK" and "not graded: under 100 reads in the interval" in row["message"]


def test_a_first_read_has_nothing_to_pair():
    rows = io_reads.evaluate(_handover((1, {CLIENT: _row(10, 10)})), ENV)
    assert [(row["metric_item"], row["status"], row["metric_value"]) for row in rows] == [("io", "OK", None)]
    assert "first read" in rows[0]["message"]


def test_io_timing_off_is_said_and_never_read_as_zero_ms():
    handover = _handover((1, {"io_timing": {"reads": None, "io_stall_read_ms": None, "writes": None,
                                            "io_stall_write_ms": None, "counters_since": None}}),
                         (16, {CLIENT: _row(50_000, 100_000)}))
    rows = io_reads.evaluate(handover, ENV)
    assert [(row["metric_item"], row["status"], row["metric_value"]) for row in rows] == [("io", "OK", None)]
    assert "track_io_timing is off" in rows[0]["message"]


def test_a_reset_between_the_reads_is_not_a_figure():
    handover = _handover((1, {CLIENT: _row(40, 40, since="2026-12-11 08:00:00")}),
                         (16, {CLIENT: _row(50_000, 100_000)}))
    rows = io_reads.evaluate(handover, ENV)
    assert [(row["metric_item"], row["status"]) for row in rows] == [("io", "OK")]
    assert "counters restarted" in rows[0]["message"] and "source_ids" not in rows[0]["message"]


def test_a_total_gone_down_with_the_same_start_is_refused_for_that_row():
    handover = _handover((1, {CLIENT: _row(40, 40), VACUUM: _row(6_000, 7_000)}),
                         (16, {CLIENT: _row(50_000, 100_000), VACUUM: _row(5_000, 5_000)}))
    rows = _by_item(io_reads.evaluate(handover, ENV))
    assert rows[CLIENT]["metric_value"] is None and "a total went down" in rows[CLIENT]["message"]
    assert rows[VACUUM]["metric_value"] == "2.00"


def test_a_previous_read_too_long_ago_is_not_graded():
    handover = _handover((1, {CLIENT: _row(60_000, 900_000)}), (61, {CLIENT: _row(50_000, 100_000)}))
    rows = io_reads.evaluate(handover, ENV)
    assert [(row["metric_item"], row["status"]) for row in rows] == [("io", "OK")]
    assert "MAX_PAIR_SECONDS 2700" in rows[0]["message"]


def test_a_stale_newest_read_is_not_graded_again():
    handover = _handover((20, {CLIENT: _row(60_000, 900_000)}), (35, {CLIENT: _row(50_000, 100_000)}))
    rows = io_reads.evaluate(handover, ENV)
    assert [(row["metric_item"], row["status"]) for row in rows] == [("io", "OK")]
    assert "FRESH_READ_SECONDS 600" in rows[0]["message"]


def test_a_store_that_could_not_answer_is_unknown():
    rows = io_reads.evaluate({"state": "store_error", "error": "the store is down", "reads": []}, ENV)
    assert [(row["metric_item"], row["status"]) for row in rows] == [("io", "UNKNOWN")]
    assert "the store is down" in rows[0]["message"]


# --------------------------------------------------------------------------- end to end
TARGET = MetricTarget(target_id="ACME-192-0-2-30/pg", server_id="ACME-192-0-2-30", ip="192.0.2.30",
                      db_type="postgresql", db_name="postgres", credential_name="", platform="linux",
                      connection_info={"postgresql_major_version": 17})


def test_the_metric_runs_end_to_end_on_logging_rows_of_087(tmp_path):
    store = MetricStore(tmp_path / "store.sqlite")
    rows = []
    for minutes, reads, read_ms in ((31, 50_000, 100_000), (16, 52_000, 160_000), (1, 54_000, 220_000)):
        message = (f"backend_type=client backend, object=relation, context=normal, avg_read_latency_ms=2.00, "
                   f"avg_write_latency_ms=0, reads={reads}, writes=0, io_stall_read_ms={read_ms}, "
                   f"io_stall_write_ms=0, fsyncs=0, fsync_ms=0, bytes_read=1, bytes_written=0, "
                   f"counters_since={SINCE}")
        rows.append(MetricResult(target_id=TARGET.target_id, server_id=TARGET.server_id, ip=TARGET.ip,
                                 db_type="postgresql", db_name="postgres", metric_code=SOURCE, metric_item=CLIENT,
                                 metric_value="2.00", metric_unit="ms", status="LOGGING", importance=5,
                                 message=message, collected_at=_at(minutes)))
    store.insert_results(run_id=metric_run(store, 1), results=rows)
    collector._STORE_READER[0] = store
    try:
        definitions = {metric.metric_code: metric for metric in load_metric_definitions(CATALOGS[0])}
        found = collector._collect_metric_batch(target=TARGET, planned=[(definitions[CODE], 3)], secrets={})[0]
    finally:
        collector._STORE_READER[0] = None
    assert [(row.metric_item, row.status, row.metric_value) for row in found] == [(CLIENT, "WARNING", "30.00")]
    assert re.search(r"source_ids=\d+\|\d+\|\d+", found[0].message)
