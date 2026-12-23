"""A query whose column is a time span is answered, not refused after it ran (2.7.0.61).

``max(ended_at - started_at)`` is an INTERVAL on PostgreSQL and a ``timedelta`` in Python. ``read-store`` handed its rows
over as the driver gave them: the query ran, the answer was refused as *no JSON value*, and the reader was told to call
the node's admin about a reference and a code that disagree. ``run-select`` made every value text, but with Python's own
spelling, in which three hours back is ``-1 day, 21:00:00``. Both now go through one rule, ``lib.coerce.json_safe``.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

import pytest

from dbabrain.common import sql_run
from dbabrain.db import cli as db_cli
from dbabrain.lib import coerce, result_format, xlsx_export

SPAN = timedelta(days=1, hours=2, minutes=3, seconds=4, microseconds=500000)


class _Cursor:
    def __init__(self, rows, names=()):
        self.rows, self.description = rows, [(name,) for name in names]

    def fetchall(self):
        return self.rows

    def fetchmany(self, size):
        return self.rows[:size]


class _Store:
    """The runtime store as PostgreSQL answers it: the types of ``pg8000``, which SQLite never returns."""

    is_sqlite = False

    def __init__(self, names, row):
        self.names, self.row = names, row

    def connect(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def rollback(self):
        pass

    def execute(self, sql, _parameters=()):
        return _Cursor([])

    def execute_one(self, _sql):
        return _Cursor([self.row], self.names)


def _read_store(monkeypatch, capsys, names, row):
    monkeypatch.setattr(db_cli, "_active_target", lambda args: (None, _Store(names, row)))
    monkeypatch.setattr(db_cli, "_store_read_settings", lambda: (500, 30, ()))
    code = db_cli.main(["store-query", json.dumps({"sql": "SELECT max(ended_at - started_at) AS longest FROM job_runs"})])
    return code, json.loads(capsys.readouterr().out)


def test_a_column_that_is_a_time_span_is_answered(monkeypatch, capsys):
    code, answer = _read_store(monkeypatch, capsys, ["longest"], (SPAN,))
    assert code == 0 and answer["success"], answer
    assert answer["data"]["rows"] == [["1 day 02:03:04.5"]]


def test_a_list_of_spans_and_the_drivers_other_types_are_answered_with_it(monkeypatch, capsys):
    code, answer = _read_store(monkeypatch, capsys, ["a", "b", "c", "d", "e", "f"], (
        [timedelta(hours=1), None], UUID(int=1), Decimal("1.50"), date(2026, 12, 22), 7, True))
    assert code == 0 and answer["success"], answer
    assert answer["data"]["rows"] == [[["01:00:00", None], "00000000-0000-0000-0000-000000000001", "1.50",
                                       "2026-12-22", 7, True]]


@pytest.mark.parametrize("span, text", [
    (timedelta(0), "00:00:00"), (timedelta(hours=-3), "-03:00:00"), (timedelta(days=2), "2 days"),
    (timedelta(days=-1, hours=-2), "-1 days -02:00:00"), (timedelta(microseconds=1), "00:00:00.000001"),
    (timedelta(days=400, seconds=59), "400 days 00:00:59")])
def test_a_span_reads_as_postgresql_prints_it(span, text):
    assert coerce.span_text(span) == text


def test_run_select_its_text_and_its_workbook_say_the_same_span():
    result = {"columns": ["took"], "rows": [[SPAN]], "result_sets": [{"columns": ["took"], "rows": [[SPAN]]}]}
    safe = sql_run.json_safe_result(result)
    assert safe["rows"] == [["1 day 02:03:04.5"]] == safe["result_sets"][0]["rows"]
    assert "1 day 02:03:04.5" in result_format.render_result(result, fmt="txt")[0]
    assert "1 day 02:03:04.5" in xlsx_export._cell_xml("A1", SPAN)[0]


def test_a_moment_is_said_as_it_was():
    moment = datetime(2026, 12, 22, 1, 2, 3, tzinfo=timezone.utc)
    assert coerce.json_safe({"at": moment, "n": None}) == {"at": "2026-12-22 01:02:03+00:00", "n": None}
