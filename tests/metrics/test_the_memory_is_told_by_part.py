"""``PERFORMANCE_MEMORY_PARTS``: who holds an instance's memory, on every engine, and whether it goes on taking more.

One object of a SQL Server 2008 R2 held 38 GB of 64, 680 MB more every day since the restart, and no page said so: the pool was
"at target" from the first day, and what of it was data pages was not even read on that release. A total that is full on the
first day cannot show it; who holds it, beside the same read a day ago, does.

What must hold: every supported release has one collector, and the parts it says add up to the whole; it grades nothing; a part
is compared with a read of the same start of the instance or with none; and what was not read, not known or not yet a day old
is not said, never made up.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

from dbabrain.lib.interval_rates import message_fields

ROOT = Path(__file__).resolve().parents[2]
COLLECTORS = ROOT / "dbabrain" / "metrics" / "collectors"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"
CODE = "PERFORMANCE_MEMORY_PARTS"


def _metric(path: Path = CATALOGUE) -> dict:
    return next(one for one in json.loads(path.read_text(encoding="utf-8"))["metrics"] if one["metric_code"] == CODE)


def _code(relative: str) -> str:
    """The SQL without its comments, whitespace collapsed."""
    text = (COLLECTORS / relative).read_text(encoding="utf-8")
    return re.sub(r"\s+", " ", " ".join(line.split("--", 1)[0] for line in text.splitlines()))


FILES = [one["file"] for one in _metric()["variants"] if one.get("file")]
MODERN, OLD = "sqlserver/127_sqlserver_memory_parts.sql", "sqlserver/legacy_2008r2/127_sqlserver_memory_parts.sql"
ORACLE, ORACLE_8I = "oracle/134_oracle_memory_parts.sql", "oracle/legacy_8i/134_oracle_memory_parts.sql"
POSTGRES = "postgresql/093_postgresql_memory_parts.sql"


# -- the collectors ------------------------------------------------------------------------------------------------ #
@pytest.mark.parametrize("db_type, majors", [("sqlserver", (9, 10, 11, 16, 17)), ("oracle", (8, 9, 10, 11, 12, 19, 23)),
                                             ("postgresql", (9, 10, 14, 18)), ("mysql", (5, 8, 11))])
def test_every_release_of_an_engine_has_one_answer(db_type, majors):
    for major in majors:
        fits = [one["name"] for one in _metric()["variants"] if one["db_type"] == db_type
                and one.get("min_major_version", 0) <= major <= one.get("max_major_version", 999)]
        assert len(fits) == 1, (db_type, major, fits)


@pytest.mark.parametrize("relative", FILES)
def test_the_list_grades_nothing_and_says_since_when_the_instance_is_up(relative):
    code = _code(relative)
    assert "'LOGGING'" in code and not re.search(r"'(?:WARNING|CRITICAL|OK)'", code)
    assert "started=" in code and "up_seconds=" in code


@pytest.mark.parametrize("relative", FILES)
def test_the_small_parts_are_one_row_and_are_not_dropped(relative):
    code = _code(relative)
    assert "the rest" in code and "min_part_mb" in code, "parts left out would make the sum a lie"


def test_an_old_sql_server_is_read_from_the_columns_and_counters_it_has():
    old, modern = _code(OLD), _code(MODERN)
    assert "single_pages_kb + c.multi_pages_kb" in old and not re.search(r"\bc\.pages_kb|pages_in_bytes|Free Memory \(KB\)", old)
    assert "'Database pages', 'Free pages'" in old and "* 8" in old, "in pages of 8 KB, by Buffer Manager"
    assert "single_pages_kb" not in modern and "'Free Memory (KB)'" in modern


@pytest.mark.parametrize("relative", [MODERN, OLD])
def test_the_pool_is_counted_once(relative):
    """The clerk of the buffer pool holds the data pages: a row of their own, so not in the clerk's too."""
    assert "WHEN c.type = 'MEMORYCLERK_SQLBUFFERPOOL' THEN 0" in _code(relative)


def test_what_no_clerk_tells_is_said_on_windows_alone():
    """On Linux dm_os_process_memory is not the process's (012): 4.1 GB beside a pool of 21."""
    assert "IF @@VERSION NOT LIKE '% on Linux%' AND @process_kb > @parts_kb" in _code(MODERN)



def test_an_oracle_8i_gets_no_word_it_does_not_know():
    code = _code(ORACLE_8I)
    assert not re.search(r"\b(?:WITH|CASE|JOIN|v\$process_memory)\b", code, re.IGNORECASE)
    assert "session pga memory" in code and "v$process_memory" in _code(ORACLE)


def test_a_postgresql_login_that_may_not_read_the_processes_is_told_so_and_gets_the_rest():
    code = _code(POSTGRES)
    calls = [match.start() for match in re.finditer(r"pg_read_file\(''", code)]
    assert len(calls) == 1 and "query_to_xml(" in code[:calls[0]], "a plain call is refused before a CASE could spare it"
    assert "FROM may WHERE may.files" in code and "'processes', NULL, 'unreadable'" in code and "'shared memory', NULL, 'unreadable'" in code


def test_postgresql_reads_one_file_of_each_process_and_only_its_private_memory():
    code = _code(POSTGRES)
    assert "''/proc/'' || a.pid || ''/status''" in code and "RssAnon" in code, "VmRSS counts the shared pages in every process"


@pytest.mark.parametrize("name", ["metric_definitions.example.json", "metric_definitions.json"])
def test_the_files_of_a_node_carry_it_as_shipped(name):
    path = ROOT / "data" / name
    if not path.exists():
        pytest.skip("this tree has no node's file")
    assert _metric(path) == _metric()


def test_the_reads_handed_over_reach_back_a_day():
    metric = _metric()
    declared, env = metric["store_reads"], metric["collector_env"]
    reach = declared["reads"] * metric["time_window"]["repeat_interval"]
    assert reach >= env["RECENT_SECONDS"] and declared["max_age_seconds"] >= env["RECENT_SECONDS"] + env["RECENT_TOLERANCE_SECONDS"]
    assert env["RECENT_TOLERANCE_SECONDS"] * 2 >= metric["time_window"]["repeat_interval"], "else no read may be near enough"


# -- the older table of the same page ------------------------------------------------------------------------------- #
def test_the_gauges_of_a_2008_r2_say_how_its_pool_is_spent():
    """Four servers of twenty had no row for the data pages, the stolen and the free: the counters have other names there."""
    code = _code("sqlserver/075_sqlserver_memory_gauges.sql")
    for item, counter in (("database_cache_memory_kb", "Database pages"), ("stolen_server_memory_kb", "Stolen pages"), ("free_memory_kb", "Free pages")):
        assert f"('{item}', '{counter}')" in code
    assert "MAX(p.cntr_value) * 8" in code and "WHERE NOT EXISTS (SELECT 1 FROM @rows AS r WHERE r.metric_item = b.metric_item)" in code


# -- the grader ---------------------------------------------------------------------------------------------------- #
_spec = importlib.util.spec_from_file_location("memory_parts", COLLECTORS / "graders" / "memory_parts.py")
parts = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(parts)

ENV = {name: str(value) for name, value in _metric()["collector_env"].items()}
START, NOW = "2026-11-01 08:00:00", "2026-12-28T12:00:00Z"
LEAK = "MEMORYCLERK_SQLOPTIMIZER"


@pytest.mark.parametrize("variant", ["", "legacy_2008r2/"])
def test_the_largest_object_is_named_also_where_it_counts_more_than_its_part_holds(variant):
    """Seen on the day the metric went live: of the one server whose leak it was built for, the part was there and the leaking object was
    not - it counts 57 GB in a part of 38, and a guard against two views that disagree took the name away with the number."""
    sql = (COLLECTORS / "sqlserver" / variant / "127_sqlserver_memory_parts.sql").read_text(encoding="utf-8")
    [join] = re.findall(r"ON t\.clerk = p\.item AND ([^;]+);", sql)
    assert "p.kb" not in join, "no comparison with the part decides whether the object is named"
    assert "CASE WHEN t.mb * 1024 > p.kb THEN ' by its own count" in sql


def _row(item, mb, *, started=START, up=57 * 86400, unit="MB", detail=""):
    return {"metric_item": item, "metric_value": str(mb), "metric_unit": unit, "status": "LOGGING",
            "message": f"started={started}, up_seconds={up}" + (f", detail={detail}" if detail else "")}


def _read(at, items, *, started=START):
    return {"collected_at": at, "items": {item: {"result_id": number, "metric_value": str(mb), "started": started}
                                          for number, (item, mb) in enumerate(items.items(), start=70)}}


def _graded(rows, reads=(), env=None, **handover):
    handed = {"state": "ok" if reads else "none", "metric_code": CODE, "as_of": NOW, "reads": list(reads), **handover}
    return {row["metric_item"]: (row, message_fields(row["message"])) for row in parts.grade({"rows": rows}, handed, ENV if env is None else env)}


def test_a_part_that_takes_the_same_every_day_is_seen_beside_a_cache_that_stands():
    """The case it was written for: 38,760 MB in 57 days, 680 of them since yesterday; the plans have stood for weeks."""
    said = _graded([_row("data pages", 24700), _row(LEAK, 38760, detail="MEMOBJ_INDEXSTATSMGR 38700 MB"), _row("CACHESTORE_SQLCP", 1140)],
                   [_read("2026-12-28T09:00:00Z", {LEAK: 38675}), _read("2026-12-27T12:01:00Z", {"data pages": 25380, LEAK: 38080, "CACHESTORE_SQLCP": 1141})])
    row, fields = said[LEAK]
    assert (fields["rank"], fields["share_pct"], fields["a_day_mb"], fields["last_day_mb"]) == ("1", "60.0", "680.0", "680.0")
    assert fields["detail"] == "MEMOBJ_INDEXSTATSMGR 38700 MB" and row["status"] == "LOGGING" and "optimizer" not in fields["detail"]
    assert said["CACHESTORE_SQLCP"][1]["last_day_mb"] == "-1.0" and said["data pages"][1]["last_day_mb"] == "-680.0"


def test_a_figure_made_of_an_earlier_read_names_the_row_it_was_made_from():
    _row_, fields = _graded([_row(LEAK, 700)], [_read("2026-12-27T12:01:00Z", {LEAK: 20})])[LEAK]
    assert (fields["source_metric"], fields["source_ids"], fields["source_at"]) == (CODE, "70", "2026-12-27T12:01:00Z")


def test_a_read_from_before_the_restart_is_no_yesterday():
    fields = _graded([_row(LEAK, 90, up=7200)], [_read("2026-12-27T12:01:00Z", {LEAK: 38080}, started="2026-09-01 08:00:00")])[LEAK][1]
    assert "last_day_mb" not in fields and "a_day_mb" not in fields, "two hours up: no day to speak of"


def test_a_read_too_far_from_a_day_ago_is_not_taken_for_it():
    fields = _graded([_row(LEAK, 90)], [_read("2026-12-28T09:00:00Z", {LEAK: 80}), _read("2026-12-27T09:00:00Z", {LEAK: 10})])[LEAK][1]
    assert "last_day_mb" not in fields


def test_a_part_that_was_not_listed_a_day_ago_is_new():
    assert _graded([_row(LEAK, 90)], [_read("2026-12-27T12:01:00Z", {"free": 10})])[LEAK][1]["last_day_mb"] == "new"


@pytest.mark.parametrize("item", ["data pages", "free", "SGA: buffer_cache", "shared pool: free memory", "shared: Buffer Blocks"])
def test_what_is_taken_whole_has_no_average_day(item):
    assert "a_day_mb" not in _graded([_row(item, 8192)])[item][1]


@pytest.mark.parametrize("item", ["shared pool: SQLA", "PGA: PL/SQL", "processes: client backend"])
def test_what_grows_by_use_has_one_on_every_engine(item):
    assert _graded([_row(item, 570)])[item][1]["a_day_mb"] == "10.0"


def test_a_part_nobody_described_says_nothing_of_what_it_holds():
    assert "holds" not in _graded([_row("MEMORYCLERK_OF_TOMORROW", 5)])["MEMORYCLERK_OF_TOMORROW"][1]


def test_no_description_holds_a_comma_that_would_end_it():
    assert not [text for text in parts.HOLDS.values() if "," in text or "=" in text]


def test_a_store_that_did_not_answer_is_said_and_the_parts_stand():
    said = _graded([_row(LEAK, 90), _row("memory", 100, unit="summary")], state="store_error", error="timed out, twice")
    assert said["memory"][1]["store_state"].startswith("store_error: timed out") and said[LEAK][1]["rank"] == "1"
    assert said["memory"][1]["parts_mb"] == "90", "the row that sums up is no part"


def test_what_was_not_read_is_left_as_the_collector_said_it():
    row = {"metric_item": "processes", "metric_value": None, "metric_unit": "unreadable", "status": "LOGGING", "message": "no right"}
    assert _graded([_row("shared: Buffer Blocks", 8192), row])["processes"][0] == row


@pytest.mark.parametrize("name", sorted(ENV))
def test_a_setting_that_is_not_stated_is_refused_by_its_name(name):
    with pytest.raises(ValueError, match=name):
        _graded([_row(LEAK, 1)], env={key: value for key, value in ENV.items() if key != name})
