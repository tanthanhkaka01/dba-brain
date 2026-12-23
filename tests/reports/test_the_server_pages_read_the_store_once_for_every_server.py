"""The server pages read the store's history once, for every server, and say what they said (2.7.0.40).

The operator, 2026-12-22: *building the page took more than 20 minutes*, against about five wanted. Every server's rows lie
mixed in the same seven days of ``metric_results``; read server by server, 78 statements visited the same blocks
again and again and each of 10.6 million rows crossed to the client on its own, message and all: nine minutes of a
build. One statement now answers every server's series, grouped by the store. What must not change is what a page
says, so each rule a row's place in the old answer decided - oldest first, the newest collection's own message, a
collector row, an aggregate in place of 29,000 indexes - is held here.
"""

from __future__ import annotations

import json

import pytest

from dbabrain.db.metric_results import MetricResult
from dbabrain.db.metric_store import MetricStore
from dbabrain.lib import health_model
from dbabrain.reports import server_series

A, B = "SRV-A", "SRV-B"
AS_OF = "2026-08-01T08:00:00Z"


def _row(server: str, code: str, item: str | None, value: str | None, at: str, *, unit: str = "count",
         status: str = "OK", message: str = "") -> MetricResult:
    return MetricResult(target_id=server, server_id=server, ip="192.0.2.1", db_type="sqlserver", db_name="master",
                        metric_code=code, metric_item=item, metric_value=value, metric_unit=unit, status=status,
                        importance=1, message=message, collected_at=at)


@pytest.fixture
def store(tmp_path):
    made = MetricStore(tmp_path / "store.sqlite")
    made.initialize()

    def put(*rows: MetricResult) -> MetricStore:
        run = made.start_run(started_at=AS_OF)
        made.insert_results(run_id=run, results=list(rows))
        return made
    return put


def _read(store: MetricStore, **asked) -> dict:
    fleet = store.fetch_fleet_series(**{"days": 7, "as_of": AS_OF, "summary_only_codes": (), "message_codes": (),
                                        **asked})
    return {(server, one["metric_code"], one["metric_item"]): json.loads(one["samples"])
            for server, held in fleet.items() for one in held}


def _said(store: MetricStore, **asked) -> dict:
    fleet = store.fetch_fleet_series(**{"days": 7, "as_of": AS_OF, "summary_only_codes": (), "message_codes": (),
                                        **asked})
    return {(server, one["metric_code"], one["metric_item"]): (one["metric_unit"], one["message"])
            for server, held in fleet.items() for one in held}


def test_each_server_gets_its_own_rows_oldest_first_whatever_order_they_were_written_in(store):
    read = _read(store(_row(A, "M", "x", "3", "2026-08-01T03:00:00Z"), _row(B, "M", "x", "9", "2026-08-01T02:00:00Z"),
                       _row(A, "M", "x", "1", "2026-08-01T01:00:00Z"), _row(A, "M", "y", "7", "2026-08-01T03:00:00Z")))

    assert [sample[1] for sample in read[A, "M", "x"]] == ["1", "3"]
    assert [sample[1] for sample in read[B, "M", "x"]] == ["9"]
    assert read[A, "M", "x"][0][0] == 1785546000, "the moment is its epoch, UTC"
    assert set(read) == {(A, "M", "x"), (A, "M", "y"), (B, "M", "x")}


def test_a_message_is_given_for_the_newest_collection_and_whole_where_the_figures_are_in_it(store):
    held = store(*[_row(A, code, "x", str(hour), f"2026-08-01T0{hour}:00:00Z", message=f"{code} at {hour}")
                   for code in ("GAUGE", "COUNTER") for hour in (1, 2, 3)])

    read, said = _read(held, message_codes=("COUNTER",)), _said(held, message_codes=("COUNTER",))

    assert said == {(A, "GAUGE", "x"): ("count", "GAUGE at 3"), (A, "COUNTER", "x"): ("count", "COUNTER at 3")}
    assert [sample[3:] for sample in read[A, "GAUGE", "x"]] == [[], [], []]
    assert [sample[3] for sample in read[A, "COUNTER", "x"]] == ["COUNTER at 1", "COUNTER at 2", "COUNTER at 3"]


def test_an_item_gone_from_the_newest_collection_says_nothing_now(store):
    held = store(_row(A, "M", "gone", "1", "2026-08-01T01:00:00Z", message="was slow"),
                 _row(A, "M", "here", "2", "2026-08-01T02:00:00Z", message="is slow"))

    assert _said(held) == {(A, "M", "gone"): (None, None), (A, "M", "here"): ("count", "is slow")}


def test_every_metric_gets_its_message_when_there_are_more_than_one_statement_asks_for(store, monkeypatch):
    from dbabrain.db import metric_store

    monkeypatch.setattr(metric_store, "_MOMENTS_A_STATEMENT", 2)
    held = store(*[_row(A, f"M{number}", "x", "1", f"2026-08-01T0{number}:00:00Z", message=f"said {number}")
                   for number in range(1, 6)])

    assert {code: message for (_server, code, _item), (_unit, message) in _said(held).items()} == {
        f"M{number}": f"said {number}" for number in range(1, 6)}


def test_only_the_aggregate_of_a_huge_inventory_is_read_and_small_ones_keep_their_items(store):
    """``chart_summary_only`` and not ``collect_only``: fragmentation is maintenance work too, and few enough to chart
    per index. One flag for both dropped it out of the server page entirely."""
    at = "2026-08-01T03:00:00Z"
    read = _read(store(_row(A, "MAINTENANCE_INDEX_USAGE", "db.t.ix", "5", at, unit="user_updates"),
                       _row(A, "MAINTENANCE_INDEX_USAGE", "db :: total", "900", at, unit="summary"),
                       _row(A, "MAINTENANCE_INDEX_FRAGMENTATION", "db.t.ix", "96", at, unit="percent")),
                 summary_only_codes=("MAINTENANCE_INDEX_USAGE",))

    assert set(read) == {(A, "MAINTENANCE_INDEX_USAGE", "db :: total"),
                         (A, "MAINTENANCE_INDEX_FRAGMENTATION", "db.t.ix")}


def test_the_newest_collection_of_a_huge_inventory_is_the_newest_one_with_an_aggregate(store):
    """Its later collection without one must not leave the aggregate with no message and off the page."""
    said = _said(store(_row(A, "HUGE", "total", "900", "2026-08-01T03:00:00Z", unit="summary", message="said"),
                       _row(A, "HUGE", "one", "5", "2026-08-01T04:00:00Z", unit="reads")),
                 summary_only_codes=("HUGE",))

    assert said == {(A, "HUGE", "total"): ("summary", "said")}


def test_a_row_outside_the_window_is_not_read(store):
    read = _read(store(_row(A, "M", "x", "old", "2026-07-20T03:00:00Z"), _row(A, "M", "x", "in", "2026-08-01T03:00:00Z"),
                       _row(A, "M", "x", "later", "2026-08-01T09:00:00Z")))

    assert [sample[1] for sample in read[A, "M", "x"]] == ["in"]


def test_a_cleared_condition_takes_its_items_off_the_page(store):
    """The collection that found nothing writes one OK row with no item: the newest thing the metric has."""
    at = [f"2026-08-01T0{hour}:00:00Z" for hour in (1, 2, 3)]
    held = store(*[_row(A, "LOCKS", "spid 7", "9", moment, status="CRITICAL") for moment in at],
                 _row(A, "LOCKS", None, None, "2026-08-01T04:00:00Z", message="SQL returned no rows"))

    series, omitted = server_series.load_server_series(
        server_series.load_fleet_series(held.target, days=7, as_of=AS_OF)[A], days=7)

    assert series == []
    assert [(one["code"], one["dropped"]) for one in omitted] == [("LOCKS", 1)]


def test_a_failing_collector_is_on_the_page_with_what_it_said(store):
    held = store(_row(A, "LOCKS", None, None, "2026-08-01T04:00:00Z", status="ERROR", message="Login failed"))

    series, _omitted = server_series.load_server_series(
        server_series.load_fleet_series(held.target, days=7, as_of=AS_OF)[A], days=7)

    assert [(one["item"], one["status"], one["message"]) for one in series] == [
        (health_model.COLLECTOR_ITEM, "ERROR", "Login failed")]


def test_a_databases_size_is_summed_over_its_files_at_every_collection(store):
    """Read off each row's message, so those messages must come whole, not the newest one's only."""
    held = store(*[_row(A, "STORAGE_DATA_FILE_SPACE", f"file{number}", "50", f"2026-08-01T0{hour}:00:00Z",
                        unit="percent", message=f"database=SALES, size_mb={1024 * number * hour}")
                   for hour in (1, 2, 3) for number in (1, 2)])

    series, _omitted = server_series.load_server_series(
        server_series.load_fleet_series(held.target, days=7, as_of=AS_OF)[A], days=7)

    size, = [one for one in series if one["code"] == "DATABASE_DATA_SIZE"]
    assert [point[1] for point in size["points"]] == [3.0, 6.0, 9.0]


def test_a_databases_size_measured_daily_and_summed_from_its_files_is_one_line_in_the_order_of_time(store):
    """The two were put one after the other: the chart's line ran to the end of the week and back to its start."""
    held = store(*[_row(A, "STORAGE_DATA_FILE_SPACE", "file1", "50", f"2026-08-01T0{hour}:00:00Z", unit="percent",
                        message=f"database=SALES, size_mb={1024 * hour}") for hour in (1, 3, 5)],
                 *[_row(A, "DATABASE_DATA_SIZE", "SALES", str(hour), f"2026-08-01T0{hour}:00:00Z", unit="GB")
                   for hour in (2, 4)])

    series, _omitted = server_series.load_server_series(
        server_series.load_fleet_series(held.target, days=7, as_of=AS_OF)[A], days=7)

    size, = [one for one in series if one["code"] == "DATABASE_DATA_SIZE"]
    assert [point[1] for point in size["points"]] == [1.0, 2.0, 3.0, 4.0, 5.0]
    assert size["last"] == 5.0


def test_a_page_that_cannot_be_written_whole_leaves_the_last_one_in_place(monkeypatch, tmp_path):
    """It was opened for writing first: a reader, or a build stopped midway, was left with half a page."""
    from dbabrain.lib import json_io
    from dbabrain.reports import server_report

    server_report._write(tmp_path, "page.html", "before", stamp="20260801_080000", archive_only=False)

    def stopped(*_args):
        raise OSError("stopped")
    monkeypatch.setattr(json_io.os, "replace", stopped)
    with pytest.raises(OSError):
        server_report._write(tmp_path, "page.html", "after", stamp="20260801_090000", archive_only=False)

    assert (tmp_path / "page.html").read_text(encoding="utf-8") == "before"
    assert not list(tmp_path.glob("*.tmp"))


def test_the_pages_ask_the_store_for_the_history_once_however_many_servers(monkeypatch, tmp_path):
    from dbabrain.reports import server_report

    asked = []
    monkeypatch.setattr(server_report, "load_fleet_series",
                        lambda _source, **window: asked.append(window) or {})
    MetricStore(tmp_path / "store.sqlite").initialize()
    server_report.build_server_pages(
        sqlite_path=tmp_path / "store.sqlite", models=[{"server_id": name, "ip": "192.0.2.1"} for name in (A, B)],
        output_dir=tmp_path, stamp="20260801_080000", snapshot_date="2026-08-01", days=7,
        inventory_href="database-inventory.html")

    assert len(asked) == 1
