"""SQL Server's data-file reads are graded between two stored reads, not on the average since the engine started (2.1.0).

``PERFORMANCE_IO_LATENCY`` (019) divided ``sys.dm_io_virtual_file_stats`` once: an average since the engine
started. Months deep, it neither clears nor catches today - a data file read 72.95 ms on it eight days after a
restart while the same counters differenced read 2.3 ms over the last hour, and another average sat at 12.84 ms
while single 15-minute intervals reached 1736 ms. The operator, 2026-12-11: grade I/O latency over an interval,
not since the engine started.

So 019 stores its totals and grades nothing (every row LOGGING, its thresholds gone from the catalog), and
``SQLSERVER_DATA_FILE_READ_LATENCY_INTERVAL`` - a ``store`` metric handed 019's newest reads - grades each data
file's reads between two of them. Log files are not graded here: ``PERFORMANCE_LOG_WRITE_INTERVAL`` grades their
writes, and telling one slow log twice is noise. Data writes are reported, not graded: checkpoint bursts nobody
waits for. These tests hold each outcome against ``DBABRAIN_STORE_READS`` fixtures - a first read, a pair, a
restart, a file whose totals went down, a pair too far apart, a stale newest read, a level reached once, too few
reads, a store that could not answer - and run the metric end to end on a store holding LOGGING rows.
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
COLLECTORS = REPO / "dbabrain" / "metrics" / "collectors"
CATALOGS = tuple(present_copies(REPO / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json",
            REPO / "data" / "metric_definitions.json", REPO / "data" / "metric_definitions.example.json"))
CODE = "SQLSERVER_DATA_FILE_READ_LATENCY_INTERVAL"
SOURCE = "PERFORMANCE_IO_LATENCY"


def _load():
    spec = importlib.util.spec_from_file_location("data_file_reads",
                                                  COLLECTORS / "store" / "sqlserver_data_file_read_latency_interval.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


reads_metric = _load()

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
SALES = "Sales / ROWS / E:\\Data\\Sales.mdf"
STOCK = "Stock / ROWS / E:\\Data\\Stock.mdf"
SALES_LOG = "Sales / LOG / F:\\Log\\Sales_log.ldf"
ENV = {"IO_READ_WARN_MS": "20", "IO_READ_CRIT_MS": "50", "IO_MIN_READS": "100", "SUSTAIN_INTERVALS": "2",
       "MAX_PAIR_SECONDS": "2700", "FRESH_READ_SECONDS": "600"}


def _at(minutes_ago: float) -> str:
    return (_BASE - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _file(reads, read_ms, writes=500, write_ms=500, *, file_type="ROWS", since=SINCE) -> dict:
    return {"reads": str(reads), "io_stall_read_ms": str(read_ms), "writes": str(writes),
            "io_stall_write_ms": str(write_ms), "counters_since": since, "file_type": file_type}


def _handover(*reads, as_of=0, state="ok") -> dict:
    """``reads``: ``(minutes_ago, {item: fields})`` newest first; each item gets the next result_id."""
    ids = iter(range(1, 1000))
    body = [{"collected_at": _at(minutes), "items": {item: {"result_id": next(ids), "metric_code": SOURCE, **fields}
                                                    for item, fields in items.items()}}
            for minutes, items in reads]
    return {"state": state if body or state != "ok" else "none", "metric_code": SOURCE, "target": "same",
            "as_of": _at(as_of), "reads": body}


def _three(sales_ms_per_read: tuple[float, float], *, reads_per_interval=1000, log_ms=200):
    """Three reads 15 minutes apart; Sales' two intervals at the given ms per read, Stock fast, a slow log."""
    newer_ms, older_ms = sales_ms_per_read
    total = reads_per_interval
    return _handover(
        (1, {SALES: _file(10_000 + 2 * total, 50_000 + (older_ms + newer_ms) * total, 1500, 90_000),
             STOCK: _file(10_000 + 2 * total, 20_000 + 2 * total),
             SALES_LOG: _file(100, 100, 3000, 3000 * log_ms, file_type="LOG")}),
        (16, {SALES: _file(10_000 + total, 50_000 + older_ms * total, 1000, 40_000),
              STOCK: _file(10_000 + total, 20_000 + total),
              SALES_LOG: _file(100, 100, 2000, 2000 * log_ms, file_type="LOG")}),
        (31, {SALES: _file(10_000, 50_000, 500, 500), STOCK: _file(10_000, 20_000),
              SALES_LOG: _file(100, 100, 1000, 1000 * log_ms, file_type="LOG")}))


def _by_item(rows):
    return {row["metric_item"]: row for row in rows}


# --------------------------------------------------------------------------- the catalog
def test_the_metric_is_declared_in_every_copy_after_its_source_and_reads_raw_totals():
    entries = []
    for path in CATALOGS:
        raw = {item["metric_code"]: item for item in json.loads(path.read_text(encoding="utf-8"))["metrics"]}
        entries.append(raw[CODE])
        definitions = {metric.metric_code: metric for metric in load_metric_definitions(path)}
        metric = definitions[CODE]
        assert (raw[CODE]["metric_id"], metric.db_type, metric.collector_type) == (370, "sqlserver", "store")
        assert metric.store_reads["metric_code"] == SOURCE and metric.store_reads["target"] == "same"
        assert metric.category == definitions[SOURCE].category == "performance"
        assert {"reads", "io_stall_read_ms", "counters_since", "file_type"} <= set(metric.store_reads["fields"])
        # Rows stored before 2.1.0 were graded: the first pass after the upgrade still pairs with them.
        assert {"LOGGING", "OK", "WARNING", "CRITICAL"} <= set(metric.store_reads["statuses"])
    assert all(entry == entries[0] for entry in entries), "the three copies state it alike"
    assert entries[0]["collector_env"] == {"IO_READ_WARN_MS": 20, "IO_READ_CRIT_MS": 50, "IO_MIN_READS": 100,
                                           "SUSTAIN_INTERVALS": 2, "MAX_PAIR_SECONDS": 2700,
                                           "FRESH_READ_SECONDS": 600}


# --------------------------------------------------------------------------- 019 stores and grades nothing
def _sql(name: str) -> str:
    return (COLLECTORS / "sqlserver" / name).read_text(encoding="utf-8").replace("\r\n", "\n")


def _code(name: str) -> str:
    lines = [line.split("--", 1)[0] for line in _sql(name).splitlines()]
    return re.sub(r"\s+", " ", " ".join(lines))


def test_the_since_start_file_writes_every_row_logging_and_declares_no_threshold():
    for name in ("019_sqlserver_io_latency.sql", "legacy_2008r2/019_sqlserver_io_latency.sql"):
        code = _code(name)
        assert "CAST('LOGGING' AS varchar(16)) AS status" in code, name
        assert not re.search(r"'(WARNING|CRITICAL)'", code), name
        assert "DECLARE" not in code, name
        for key in ("', reads='", "', writes='", "', io_stall_read_ms='", "', io_stall_write_ms='",
                    "', counters_since='", "', file_type='"):
            assert key in code, (name, key)


def test_the_since_start_variants_state_no_sql_settings_in_any_copy():
    for path in CATALOGS:
        metric = next(m for m in json.loads(path.read_text(encoding="utf-8"))["metrics"]
                      if m["metric_code"] == SOURCE)
        for variant in metric["variants"]:
            if variant.get("db_type") == "sqlserver":
                assert "sql_settings" not in variant, (path.name, variant["name"])
        assert CODE in metric["note"] and "PERFORMANCE_LOG_WRITE_INTERVAL" in metric["note"]


# --------------------------------------------------------------------------- outcomes
def test_a_data_file_read_slowly_over_two_intervals_is_a_warning_and_names_every_stored_row():
    rows = _by_item(reads_metric.evaluate(_three((30, 30)), ENV))
    assert rows[SALES]["status"] == "WARNING" and rows[SALES]["metric_value"] == "30.00"
    assert rows[SALES]["metric_unit"] == "ms_per_read"
    assert "sustained 2 of 2" in rows[SALES]["message"]
    fields = message_fields(rows[SALES]["message"])
    assert fields["source_metric"] == SOURCE and len(fields["source_ids"].split("|")) == 3
    assert len(fields["source_at"].split("|")) == 3
    assert rows[STOCK]["status"] == "OK" and rows[STOCK]["metric_value"] == "1.00"


def test_writes_are_reported_and_a_log_file_is_left_to_the_log_write_metric():
    rows = _by_item(reads_metric.evaluate(_three((5, 5)), ENV))
    assert SALES_LOG not in rows, "a slow log is PERFORMANCE_LOG_WRITE_INTERVAL's, never told twice"
    # 500 writes at 100 ms each in the interval: reported, not graded (checkpoint bursts).
    assert rows[SALES]["status"] == "OK" and "write_ms=100.00" in rows[SALES]["message"]
    assert "(reported, not graded)" in rows[SALES]["message"]


def test_critical_needs_both_intervals_at_the_critical_line():
    assert _by_item(reads_metric.evaluate(_three((60, 60)), ENV))[SALES]["status"] == "CRITICAL"
    assert _by_item(reads_metric.evaluate(_three((60, 30)), ENV))[SALES]["status"] == "WARNING"


def test_one_slow_interval_alone_is_a_spike_and_stays_ok():
    row = _by_item(reads_metric.evaluate(_three((80, 2)), ENV))[SALES]
    assert row["status"] == "OK" and row["metric_value"] == "80.00"
    assert "sustained 1 of 2" in row["message"]


def test_fewer_reads_than_the_floor_are_not_graded_however_slow():
    row = _by_item(reads_metric.evaluate(_three((300, 300), reads_per_interval=50), ENV))[SALES]
    assert row["status"] == "OK" and row["metric_value"] == "300.00"
    assert "not graded: under 100 reads in the interval" in row["message"]


def test_a_first_read_has_nothing_to_pair():
    rows = reads_metric.evaluate(_handover((1, {SALES: _file(10, 10)})), ENV)
    assert [(row["metric_item"], row["status"], row["metric_value"]) for row in rows] == [("data_files", "OK", None)]
    assert "first read" in rows[0]["message"]
    rows = reads_metric.evaluate(_handover(), ENV)
    assert "first read" in rows[0]["message"]


def test_an_engine_restart_between_the_reads_is_not_a_figure():
    handover = _handover((1, {SALES: _file(50, 50, since="2026-12-11 08:00:00")}),
                         (16, {SALES: _file(90_000, 9_000_000)}))
    rows = reads_metric.evaluate(handover, ENV)
    assert [(row["metric_item"], row["status"]) for row in rows] == [("data_files", "OK")]
    assert "engine restarted" in rows[0]["message"] and "source_ids" not in rows[0]["message"]


def test_a_file_whose_totals_went_down_is_refused_alone():
    handover = _handover((1, {SALES: _file(100, 100), STOCK: _file(12_000, 60_000)}),
                         (16, {SALES: _file(90_000, 9_000_000), STOCK: _file(11_000, 30_000)}))
    rows = _by_item(reads_metric.evaluate(handover, ENV))
    assert rows[SALES]["status"] == "OK" and rows[SALES]["metric_value"] is None
    assert "totals went down" in rows[SALES]["message"]
    assert rows[STOCK]["metric_value"] == "30.00"


def test_a_previous_read_too_long_ago_is_not_graded():
    handover = _handover((1, {SALES: _file(12_000, 400_000)}), (61, {SALES: _file(10_000, 50_000)}))
    rows = reads_metric.evaluate(handover, ENV)
    assert [(row["metric_item"], row["status"]) for row in rows] == [("data_files", "OK")]
    assert "MAX_PAIR_SECONDS 2700" in rows[0]["message"]


def test_a_stale_newest_read_is_not_graded_again():
    handover = _handover((20, {SALES: _file(12_000, 400_000)}), (35, {SALES: _file(10_000, 50_000)}))
    rows = reads_metric.evaluate(handover, ENV)
    assert [(row["metric_item"], row["status"]) for row in rows] == [("data_files", "OK")]
    assert "FRESH_READ_SECONDS 600" in rows[0]["message"]


def test_a_store_that_could_not_answer_is_unknown():
    rows = reads_metric.evaluate({"state": "store_error", "error": "the store is down", "reads": []}, ENV)
    assert [(row["metric_item"], row["status"]) for row in rows] == [("data_files", "UNKNOWN")]
    assert "the store is down" in rows[0]["message"]


def test_a_read_holding_only_log_files_says_so():
    handover = _handover((1, {SALES_LOG: _file(1, 1, 3000, 600_000, file_type="LOG")}),
                         (16, {SALES_LOG: _file(1, 1, 2000, 400_000, file_type="LOG")}))
    rows = reads_metric.evaluate(handover, ENV)
    assert [(row["metric_item"], row["status"]) for row in rows] == [("data_files", "OK")]
    assert "no data file" in rows[0]["message"] and "PERFORMANCE_LOG_WRITE_INTERVAL" in rows[0]["message"]


# --------------------------------------------------------------------------- end to end
TARGET = MetricTarget(target_id="ACME-192-0-2-20/MSSQL", server_id="ACME-192-0-2-20", ip="192.0.2.20",
                      db_type="sqlserver", db_name="master", credential_name="", platform="windows")


def test_the_metric_runs_end_to_end_on_logging_rows_of_019(tmp_path):
    store = MetricStore(tmp_path / "store.sqlite")
    rows = []
    for minutes, reads, stall in ((31, 10_000, 50_000), (16, 11_000, 80_000), (1, 12_000, 110_000)):
        # 019's own message shape, as stored since 2.1.0: LOGGING, the raw totals in the message.
        message = (f"database=Sales, file_type=ROWS, avg_read_latency_ms=5.00, avg_write_latency_ms=1.00, "
                   f"reads={reads}, writes=500, io_stall_read_ms={stall}, io_stall_write_ms=500, "
                   f"bytes_read=1, bytes_written=1, counters_since={SINCE}, sample_enough=YES, "
                   f"file=E:\\Data\\Sales.mdf")
        rows.append(MetricResult(target_id=TARGET.target_id, server_id=TARGET.server_id, ip=TARGET.ip,
                                 db_type="sqlserver", db_name="master", metric_code=SOURCE, metric_item=SALES,
                                 metric_value="5.00", metric_unit="ms", status="LOGGING", importance=5,
                                 message=message, collected_at=_at(minutes)))
    store.insert_results(run_id=metric_run(store, 1), results=rows)
    collector._STORE_READER[0] = store
    try:
        definitions = {metric.metric_code: metric for metric in load_metric_definitions(CATALOGS[0])}
        found = collector._collect_metric_batch(target=TARGET, planned=[(definitions[CODE], 3)], secrets={})[0]
    finally:
        collector._STORE_READER[0] = None
    assert [(row.metric_item, row.status, row.metric_value) for row in found] == [(SALES, "WARNING", "30.00")]
    assert re.search(r"source_ids=\d+\|\d+\|\d+", found[0].message)
