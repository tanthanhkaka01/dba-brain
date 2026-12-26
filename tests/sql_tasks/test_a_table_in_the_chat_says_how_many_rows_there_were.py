"""A table in the chat that is not the whole answer says so.

A ``plain`` target fetches up to a thousand rows and the chat is shown the first hundred of each result set. The table was
headed *100 row(s)* either way, so a query that returned 250 read as one that returned 100 - on a phone, by somebody deciding
what to do about it - and the documentation promised every row. No more rows are sent now than then: the line says how many
there were, and what delivers all of them.
"""

from __future__ import annotations

import pytest

from dbabrain.lib.sql_task_catalog import XLSX_MAX_ROWS
from dbabrain.sql_tasks import runner


def _result(*sets):
    """What a run fetched - each set ``(columns, rows, the server had more)`` - as the chat is handed it."""
    return runner.trim_result_for_store({"row_count": 0, "files": [{"result_sets": [
        {"columns": list(columns), "rows": [[f"v{number}"] * len(columns) for number in range(rows)], "truncated": more}
        for columns, rows, more in sets]}]})


def _headings(result) -> list[str]:
    return [line for line in runner.format_result_sets_markdown(result).splitlines() if line.startswith("result set ")]


def test_a_table_that_is_the_whole_answer_says_only_its_rows() -> None:
    assert _headings(_result((["n"], 100, False))) == ["result set 1: 100 row(s)"]
    assert _headings(_result((["n"], 0, False))) == ["result set 1: 0 row(s)"]


def test_a_cut_table_says_how_many_rows_there_were_and_what_delivers_them_all() -> None:
    result = _result((["n"], 250, False))

    (heading,) = _headings(result)

    assert "100 of 250 row(s) shown" in heading and "more than" not in heading
    assert "file output" in heading and str(XLSX_MAX_ROWS) in heading
    assert runner.format_result_sets_markdown(result).count("| v") == 100, "no more rows than before"


@pytest.mark.parametrize("fetched, said", [(1000, "100 of more than 1000 row(s) shown"), (40, "40 of more than 40 row(s) shown")])
def test_a_run_that_stopped_fetching_does_not_say_a_number_it_does_not_know(fetched, said) -> None:
    """``max_rows`` ended the reading, not the result. 1000 would be the target's setting passed off as the answer's size."""
    (heading,) = _headings(_result((["n"], fetched, True)))
    assert said in heading


def test_the_batches_joined_into_one_table_are_counted_together_and_apart_from_the_next_table() -> None:
    """A task run once a batch returns a set a batch, joined into one table. A statement that returned no columns stands
    between two of them, and joins nothing."""
    headings = _headings(_result((["n"], 150, False), ([], 0, False), (["n"], 120, False), (["other"], 3, False)))

    assert len(headings) == 2
    assert "200 of 270 row(s) shown" in headings[0]
    assert headings[1] == "result set 2: 3 row(s)"


def test_the_note_on_columns_is_still_there() -> None:
    (heading,) = _headings(_result((["a", "b", "c", "d", "e", "f", "g", "h", "i"], 101, False)))
    assert "100 of 101 row(s) shown" in heading and heading.endswith("(+1 cols)")
