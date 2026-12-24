"""What a build of the pages asks the store for is what it needs, and each answer is read once.

One build read 2.3 million rows: a quarter of a million of them single indexes, for a count that had been made already, and
each row made its own table of the answer's column names. The pages are written from the same rows as before; these tests
hold the store's side of it.
"""

from __future__ import annotations

import pytest
from conftest import metric_run

from dbabrain.db import backend
from dbabrain.db.metric_results import MetricResult
from dbabrain.db.metric_store import MetricStore
from dbabrain.reports import inventory_health

CODE = inventory_health.INDEX_USAGE_CODE


class _Answer:
    """What pg8000 hands back: a description and rows without names."""

    description = (("server_id",), ("held",))

    def __init__(self, *rows) -> None:
        self._rows = [list(row) for row in rows]

    def fetchall(self):
        return self._rows

    def __iter__(self):
        return iter(self._rows)


def test_the_rows_of_one_answer_share_the_places_of_their_columns():
    first, second = backend.PostgresCursor(_Answer(("A", 1), ("B", 2)), None).fetchall()
    assert first._lookup is second._lookup
    assert (first["server_id"], first[1], second["held"], dict(second)) == ("A", 1, 2, {"server_id": "B", "held": 2})
    alone = backend.Row(("x",), (5,))
    assert alone["x"] == 5 and alone._lookup is not first._lookup


def test_the_rows_as_dicts_are_what_each_row_says_by_name():
    rows = (("A", 1), ("B", None))
    assert backend.dict_rows(backend.PostgresCursor(_Answer(*rows), None)) == [
        dict(row) for row in backend.PostgresCursor(_Answer(*rows), None)]


@pytest.fixture
def store(tmp_path):
    made = MetricStore(tmp_path / "store.sqlite")
    made.initialize()
    runs = iter(range(1, 100))

    def put(server: str, at: str, *rows: tuple[str | None, str], code: str = CODE) -> MetricStore:
        made.insert_results(run_id=metric_run(made, next(runs)), results=[MetricResult(
            target_id=server, server_id=server, ip="192.0.2.1", db_type="sqlserver", db_name="APP", metric_code=code, metric_item=item,
            metric_value="1", metric_unit=unit, status="OK", importance=1, message="", collected_at=at) for item, unit in rows])
        return made

    put("A", "2026-12-22T18:00:00Z", ("old :: summary", "summary"), ("APP.dbo.T.IX_0", "user_updates"))
    put("A", "2026-12-23T18:00:00Z", ("all :: summary", "Summary"), ("APP.dbo.T.IX_1", "user_updates"),
        ("APP.dbo.T.IX_1", "user_updates"), ("APP.dbo.T.IX_2", None))
    put("A", "2026-12-23T18:00:00Z", ("C:", "GB"), ("D:", "GB"), code="STORAGE_DISK_FREE_SPACE")
    return put("B", "2026-12-23T19:00:00Z", (None, ""))


@pytest.fixture(autouse=True)
def the_day(monkeypatch):
    monkeypatch.setattr("dbabrain.db.metric_store.cutoff_text", lambda days, as_of=None: "2026-12-17T00:00:00Z")


def test_only_the_aggregates_of_a_metric_are_read_where_only_they_are_used(store):
    codes = [CODE, "STORAGE_DISK_FREE_SPACE"]
    read = {(row["server_id"], row["metric_item"]) for row in
            store.fetch_newest_collections(codes=codes, days=7, summary_only=(CODE,))}
    # The aggregate, the row that says a collection was made, and the other metric whole.
    assert read == {("A", "all :: summary"), ("B", None), ("A", "C:"), ("A", "D:")}
    assert len(store.fetch_newest_collections(codes=codes, days=7)) == 7


def test_the_newest_reading_is_named_with_what_it_holds(store):
    codes = [CODE, "STORAGE_DISK_FREE_SPACE", "NEVER_COLLECTED"]
    assert [(row["server_id"], row["metric_code"], row["collected_at"], row["held"]) for row in
            store.fetch_newest_readings(codes=codes, days=7)] == [
        ("A", CODE, "2026-12-23T18:00:00Z", 4), ("A", "STORAGE_DISK_FREE_SPACE", "2026-12-23T18:00:00Z", 2),
        ("B", CODE, "2026-12-23T19:00:00Z", 1)]
    items = {row["server_id"]: row["held"] for row in store.fetch_newest_readings(codes=[CODE], days=7, count_items=True)}
    assert items == {"A": 3, "B": 0}, "an item once, and a row with none is no item"
    assert store.fetch_newest_readings(codes=[], days=7) == []


def test_the_overlay_counts_every_row_the_collectors_read(store):
    """The page prints how many metric rows stand behind a server; the ones not carried here are still counted."""
    def rows_said(**asked) -> int:
        servers = inventory_health.index_by_server(store.fetch_newest_collections(codes=[CODE, "STORAGE_DISK_FREE_SPACE"], days=7, **asked))
        items = {row["server_id"]: row["held"] for row in store.fetch_newest_readings(codes=[CODE], days=7, count_items=True)}
        return inventory_health.build_inventory_status(servers["A"][1], index_items=items["A"])["metric_rows"]

    assert rows_said(summary_only=(CODE,)) == rows_said() == 5


def test_a_policys_samples_are_asked_for_by_a_statement_that_only_reads(tmp_path, monkeypatch):
    """A connection is handed on to the next question only when it sent nothing but SELECT: a comment before the word had
    each of a run's thirty largest questions open one of its own."""
    from dbabrain.db.sla_store import SlaStore

    asked = []

    class _Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def execute(self, sql, _parameters):
            asked.append(sql)
            return self

        def fetchall(self):
            return []

    sla = SlaStore(tmp_path / "store.sqlite")
    monkeypatch.setattr(sla, "_metric_results_exists", lambda: True)
    monkeypatch.setattr(sla, "connect", _Connection)
    sla.fetch_metric_samples(target_ids=("A",), db_types=(), metric_codes=("X",), window_start="1", window_end="2")
    assert asked[0].split()[0] == "SELECT"
