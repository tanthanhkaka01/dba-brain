"""The Disk latency tile reads each engine's interval latency metrics, never an average since start, never a fallback.

PERFORMANCE_IO_LATENCY is each file's (or pg_stat_io row's) totals since the counters started, logged and graded by
nobody; on the store's PostgreSQL page the tile took the largest of them and named "autovacuum worker / relation /
normal" its source (ORD 559, 2026-12-16). Each engine has interval metrics its collector grades: PostgreSQL
POSTGRES_IO_READ_LATENCY_INTERVAL, SQL Server PERFORMANCE_IO_LATENCY_INTERVAL and
SQLSERVER_DATA_FILE_READ_LATENCY_INTERVAL, Oracle ORACLE_FILE_READ_LATENCY_INTERVAL. The tile reads those only - the
operator: *dbabrain should not fall back; use it, or say clearly that it is missing; the other engines read theirs
too*.
"""

from __future__ import annotations

import pytest

from dbabrain.reports.server_health import build_areas


def _series(code, item, last, *, status="OK", unit="ms"):
    return {"code": code, "item": item, "label": code, "unit": unit, "status": status, "numeric": last is not None,
            "static": False, "last": last, "lastText": "" if last is None else str(last), "message": "",
            "lastAt": 1760600000, "points": [[1760600000, last, status]]}


def _tile(series, db_type="postgresql"):
    return next(area for area in build_areas(series, db_type=db_type) if area["key"] == "disk_latency")


SINCE_START = _series("PERFORMANCE_IO_LATENCY", "autovacuum worker / relation / normal", 0.08, status="LOGGING")


def test_a_postgresql_tile_reads_its_interval_metric_and_not_the_average_since_start():
    tile = _tile([SINCE_START,
                  _series("POSTGRES_IO_READ_LATENCY_INTERVAL", "client backend / relation / normal", 0.34,
                          unit="ms_per_read")])

    assert (tile["sourceCode"], tile["sourceItem"]) == ("POSTGRES_IO_READ_LATENCY_INTERVAL",
                                                        "client backend / relation / normal")


def test_a_graded_interval_is_what_colours_the_tile():
    tile = _tile([_series("POSTGRES_IO_READ_LATENCY_INTERVAL", "client backend / relation / normal", 0.3,
                          unit="ms_per_read"),
                  _series("POSTGRES_IO_READ_LATENCY_INTERVAL", "client backend / relation / bulkread", 31.0,
                          unit="ms_per_read", status="WARNING")])

    assert tile["status"] == "WARNING" and tile["sourceItem"] == "client backend / relation / bulkread"


@pytest.mark.parametrize("db_type, code", [
    ("sqlserver", "PERFORMANCE_IO_LATENCY_INTERVAL"),
    ("sqlserver", "SQLSERVER_DATA_FILE_READ_LATENCY_INTERVAL"),
    ("oracle", "ORACLE_FILE_READ_LATENCY_INTERVAL"),
])
def test_every_engine_reads_its_own_interval_metric(db_type, code):
    tile = _tile([_series("PERFORMANCE_IO_LATENCY", "data.mdf", 72.95, status="LOGGING"),
                  _series(code, "APPDB:ROWS", 2.3)], db_type=db_type)

    assert tile["sourceCode"] == code and tile["status"] == "OK"


@pytest.mark.parametrize("db_type, missing", [
    ("postgresql", "POSTGRES_IO_READ_LATENCY_INTERVAL"),
    ("sqlserver", "PERFORMANCE_IO_LATENCY_INTERVAL, SQLSERVER_DATA_FILE_READ_LATENCY_INTERVAL"),
    ("oracle", "ORACLE_FILE_READ_LATENCY_INTERVAL"),
])
def test_without_its_interval_rows_the_tile_says_which_are_missing_and_reads_nothing_else(db_type, missing):
    tile = _tile([_series("PERFORMANCE_IO_LATENCY", "data.mdf", 72.95, status="LOGGING")], db_type=db_type)

    assert tile["status"] == "UNKNOWN" and tile["value"] == "not collected"
    assert tile["detail"] == f"no row of {missing} for this server"
    assert tile["sourceCode"] == ""
