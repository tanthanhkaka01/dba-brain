"""``DATABASE_FILE_INVENTORY``: the physical files of an instance, on every engine, in one form, and one database costs no other.

No metric said where a file is. The two that measure files name them by their logical name, and on two servers they said
nothing at all: one ``USE`` of a database the login may not enter is error 916, which ends the batch of every other.

What must hold: every supported release of an engine has a collector; each says the facts the page prints, the path last; the
list grades nothing and is not cut at the 500 rows of the others; and a database that cannot be entered costs its own figures.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
COLLECTORS = ROOT / "dbabrain" / "metrics" / "collectors"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"
CODE = "DATABASE_FILE_INVENTORY"


def _metric(path: Path = CATALOGUE) -> dict:
    return next(one for one in json.loads(path.read_text(encoding="utf-8"))["metrics"] if one["metric_code"] == CODE)


def _code(relative: str) -> str:
    """The SQL without its comments, whitespace collapsed."""
    text = re.sub(r"/\*.*?\*/", " ", (COLLECTORS / relative).read_text(encoding="utf-8"), flags=re.DOTALL)
    return re.sub(r"\s+", " ", " ".join(line.split("--", 1)[0] for line in text.splitlines()))


FILES = [one["file"] for one in _metric()["variants"] if one.get("file")]


@pytest.mark.parametrize("db_type, majors", [("sqlserver", (9, 10, 11, 16, 17)), ("oracle", (8, 9, 10, 11, 12, 19, 23)),
                                             ("postgresql", (10, 14, 18))])
def test_every_release_of_an_engine_has_one_collector(db_type, majors):
    for major in majors:
        fits = [one["name"] for one in _metric()["variants"] if one["db_type"] == db_type
                and one.get("min_major_version", 0) <= major <= one.get("max_major_version", 999)]
        assert len(fits) == 1, (db_type, major, fits)


@pytest.mark.parametrize("relative", FILES)
def test_a_collector_says_what_the_page_prints_and_the_path_last(relative):
    code = _code(relative)
    for fact in ("kind=", "growth=", "max_mb=", "size_mb="):
        assert fact in code, fact
    ends = [piece.split(" FROM ", 1)[0] for piece in code.split("path=")[1:]]  # to the end of the message, one a SELECT
    assert ends and not [end for end in ends if " | " in end], "nothing after the path"


@pytest.mark.parametrize("relative", FILES)
def test_the_list_grades_nothing(relative):
    code = _code(relative)
    assert "'LOGGING'" in code
    assert not re.search(r"'(?:WARNING|CRITICAL|OK)'", code)


def test_the_list_is_not_cut_and_draws_no_chart():
    metric = _metric()
    assert metric["max_rows"] >= 5000, "a list cut short says that a file is not there"
    assert metric["report_policy"]["chart_summary_only"] is True


@pytest.mark.parametrize("name", ["metric_definitions.example.json", "metric_definitions.json"])
def test_the_files_of_a_node_carry_it_as_shipped(name):
    path = ROOT / "data" / name
    if not path.exists():
        pytest.skip("this tree has no node's file")
    assert {**_metric(path), "note": ""} == {**_metric(), "note": ""}


# -- one database costs no other ------------------------------------------------------------------ #
def test_a_sql_server_lists_its_files_before_it_enters_any_database():
    code = _code("sqlserver/124_sqlserver_database_files.sql")
    assert code.index("FROM sys.master_files") < code.index("USE ")
    inside = code[code.index("WHILE @@FETCH_STATUS"):]
    assert inside.index("BEGIN TRY EXEC (@sql); END TRY") < inside.index("ERROR_MESSAGE()"), "each entered by itself, its error its own"


SPACE = ["sqlserver/006_sqlserver_data_file_space.sql", "sqlserver/007_sqlserver_log_space.sql",
         "sqlserver/legacy_2008r2/006_sqlserver_data_file_space.sql"]


@pytest.mark.parametrize("relative", SPACE)
def test_a_space_metric_enters_only_what_the_login_may_and_names_the_rest(relative):
    code = _code(relative)
    batch = code[code.index("USE ' + QUOTENAME"):]
    assert "AND HAS_DBACCESS(d.name) = 1" in batch
    left_out = batch[batch.index("AND HAS_DBACCESS(d.name) = 1"):]
    assert "not_read=the login may not enter this database" in left_out and "ISNULL(HAS_DBACCESS(d.name), 0) = 0" in left_out
    assert "NULL, 'pct', 'LOGGING'" in left_out, "no figure, and no grade made of its absence"


def test_the_log_space_of_an_old_server_is_read_without_entering_a_database():
    assert "USE " not in _code("sqlserver/legacy_2008r2/007_sqlserver_log_space.sql")
