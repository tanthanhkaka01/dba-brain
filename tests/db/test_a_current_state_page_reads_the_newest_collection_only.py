"""A page of what is true now reads each metric's newest collection, not the week behind it (2.5.0.9).

The fleet page asked the store for seven days of every health metric and kept the newest collection in Python: 4.2 million
rows, five minutes and 6 GB of the worker's memory for the few thousand rows drawn (measured 2026-12-19, after the operator
asked why the pages were an hour old). The store answers the newest collection itself now, and the page is the same.
"""

from __future__ import annotations

import sqlite3

import pytest

from dbabrain.db.metric_store import MetricStore
from dbabrain.lib import chain_coordinates
from dbabrain.reports.inventory_health import index_by_server

AT = "2026-12-19T00:00:00Z"
COLUMNS = ("server_id", "ip", "metric_code", "metric_item", "metric_value", "status", "collected_at")
ROWS = [
    ("A", "192.0.2.1", "DISK", "C:", "90", "OK", "2026-12-18T10:00:00Z"),
    ("A", "192.0.2.1", "DISK", "X:", "10", "OK", "2026-12-18T10:00:00Z"),        # unmounted since: not in the newest
    ("A", "192.0.2.1", "DISK", "C:", "96", "CRITICAL", "2026-12-18T11:00:00Z"),
    ("A", "192.0.2.1", "DISK", "D:", "50", "OK", "2026-12-18T11:00:00Z"),
    ("A", "192.0.2.1", "JOB", None, None, "OK", "2026-12-18T09:00:00Z"),
    ("B", "192.0.2.2", "DISK", "/", "40", "OK", "2026-12-15T00:00:00Z"),
    ("B", "192.0.2.2", "DISK", "/", "41", "OK", "2026-12-19T05:00:00Z"),         # after the moment asked for
    ("B", "192.0.2.2", "OTHER", "x", "1", "OK", "2026-12-18T11:00:00Z"),         # not asked for
    ("C", "192.0.2.3", "DISK", "/", "1", "OK", "2026-11-01T00:00:00Z"),          # older than the window
    (None, "192.0.2.4", "DISK", "C:", "1", "OK", "2026-12-18T08:00:00Z"),
    (None, "192.0.2.4", "DISK", "C:", "2", "OK", "2026-12-18T09:00:00Z"),
    ("", "192.0.2.5", "JOB", "j", "3", "OK", "2026-12-18T09:00:00Z"),
]


@pytest.fixture
def store(tmp_path):
    path = tmp_path / "store.sqlite"
    MetricStore(path).initialize()
    conn = sqlite3.connect(path)
    needed = [row for row in conn.execute("PRAGMA table_info(metric_results)") if row[3] and row[4] is None and not row[5]]
    others = [(name, 0 if "INT" in kind.upper() else "x") for _id, name, kind, *_rest in needed if name not in COLUMNS]
    names = [*COLUMNS, *(name for name, _value in others)]
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.executemany(f"INSERT INTO metric_results ({', '.join(names)}) VALUES ({', '.join('?' for _ in names)})",
                     [(*row, *(value for _name, value in others)) for row in ROWS])
    conn.commit()
    conn.close()
    return MetricStore(path)


def _page(rows):
    return {server: (ip, {key: row["metric_value"] for key, row in code_map.items()})
            for server, (ip, code_map) in index_by_server(rows).items()}


def test_the_page_is_the_one_the_whole_window_gave(store):
    whole = store.fetch_health_metrics(codes=["DISK", "JOB"], days=7, as_of=AT)
    newest = store.fetch_newest_collections(codes=["DISK", "JOB"], days=7, as_of=AT)

    assert len(newest) < len(whole)
    assert _page(newest) == _page(whole)
    assert _page(newest)["A"] == ("192.0.2.1", {("DISK", "C:"): "96", ("DISK", "D:"): "50", ("JOB", None): None})
    assert set(_page(newest)) == {"A", "B", "192.0.2.4", "192.0.2.5"}


def test_the_newest_is_the_newest_up_to_the_moment_asked_for(store):
    def b(**kwargs):
        return [row["metric_value"] for row in store.fetch_newest_collections(codes=["DISK"], **kwargs) if row["server_id"] == "B"]

    assert b(days=7, as_of=AT) == ["40"] and b(days=1, as_of=AT) == []
    assert b(days=7, as_of="2026-12-19T06:00:00Z") == ["41"]


def test_no_metric_asked_for_reads_nothing(store):
    assert store.fetch_newest_collections(codes=[], days=7) == []


def test_a_rows_coordinates_are_parsed_once_and_never_mixed_with_an_equal_value_of_another_type():
    chain_coordinates._of_values.cache_clear()
    row = dict.fromkeys(chain_coordinates.COLUMNS, "100")

    assert chain_coordinates.of(row) is chain_coordinates.of(dict(row))
    assert chain_coordinates.of({"chain_first": 1}).first == 1
    assert chain_coordinates.of({"chain_first": True}).first is None, "True == 1, and is no LSN"
