"""What a metric could not read is told, by name and with why, and is never a zero.

The statement a maintenance metric runs in each database stood in a TRY whose CATCH was empty, and the summary counted what had come back. The
heap metric asked its question in a way no version takes (2561): 505 reads of 26 servers in a month, every one *heaps_scanned=0* and OK, while one
database held 161 GB of heaps. The index metric left two databases of one server out - at compatibility level 80 a function as an argument is a syntax
error - and the page said *Fragmented (69)*. The statistics metric said 0 and OK of a server with 12,293 stale ones: the view it reads came with 2008 R2
SP2. A DBA who reads OK does not go and look.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
COLLECTORS = ROOT / "dbabrain" / "metrics" / "collectors"


def _code(name: str) -> str:
    text = (COLLECTORS / "sqlserver" / name).read_text(encoding="utf-8")
    return re.sub(r"\s+", " ", " ".join(line.split("--", 1)[0] for line in text.splitlines()))


INDEXES, STATISTICS = _code("061_sqlserver_index_fragmentation.sql"), _code("062_sqlserver_statistics_age.sql")
HEAPS, VLF, USAGE = _code("066_sqlserver_heap_fragmentation.sql"), _code("067_sqlserver_vlf_count.sql"), _code("068_sqlserver_index_usage.sql")
CERTIFICATES = _code("059_sqlserver_certificate_expiry.sql")


def test_no_collector_swallows_an_error_without_a_word():
    silent = [path.relative_to(COLLECTORS).as_posix() for path in sorted(COLLECTORS.rglob("*.sql"))
              if re.search(r"BEGIN CATCH\s*;?\s*END CATCH", re.sub(r"--[^\n]*", "", path.read_text(encoding="utf-8")), re.I)]
    assert silent == []


@pytest.mark.parametrize("code", [INDEXES, STATISTICS, HEAPS, VLF, USAGE, CERTIFICATES], ids=["indexes", "statistics", "heaps", "vlf", "usage", "certificates"])
def test_a_database_that_was_not_read_is_a_row_with_its_name_and_why(code):
    row = code[code.index("SELECT CAST('not_read:' + d.db_name AS varchar(400))"):]
    assert row.startswith("SELECT CAST('not_read:' + d.db_name AS varchar(400)), 'not read', 'unreadable', 'LOGGING', CAST(N'db=' + d.db_name + N' | why=' + REPLACE(d.why")
    assert "UPDATE #db SET why = N'error ' + CAST(ERROR_NUMBER() AS nvarchar(12)) + N': ' + LEFT(ERROR_MESSAGE(), 300)" in code


@pytest.mark.parametrize("code", [INDEXES, STATISTICS, HEAPS, VLF, USAGE, CERTIFICATES], ids=["indexes", "statistics", "heaps", "vlf", "usage", "certificates"])
def test_a_database_the_login_may_not_enter_is_not_left_out_of_the_list(code):
    assert "CASE WHEN HAS_DBACCESS(d.name) = 1 THEN NULL ELSE N'this login may not use it" in code
    assert "AND HAS_DBACCESS(d.name) = 1" not in code, "that is how a database vanished from the count of them"


@pytest.mark.parametrize("code, item", [(INDEXES, "index_fragmentation :: summary"), (STATISTICS, "statistics_age :: summary"),
                                        (HEAPS, "heap_fragmentation :: summary"), (CERTIFICATES, "certificates :: summary")])
def test_a_summary_is_ok_only_where_every_database_was_read(code, item):
    summary = code[code.index(f"CAST('{item}' AS varchar(400))"):]
    grade = summary[:summary.index("AS status")]
    assert re.search(r"(@unread|#db WHERE why IS NOT NULL)", grade[:grade.rindex("ELSE 'OK'")]), "an unread one is asked for before OK is said"
    assert "databases_read=' + CAST(@databases - @unread AS nvarchar(12)) + N' of ' + CAST(@databases AS nvarchar(12))" in summary


def test_a_heap_is_asked_for_by_its_own_number():
    assert "sys.dm_db_index_physical_stats(@id, @object, 0, NULL, 'SAMPLED')" in HEAPS
    for code in (HEAPS, INDEXES):
        assert "NULL, 0, NULL," not in code.replace("@object, 0, NULL,", ""), "every heap of a database at once: 2561 on every version"


def test_no_function_stands_as_an_argument_where_level_80_reads_it():
    for code in (HEAPS, INDEXES):
        assert "dm_db_index_physical_stats(DB_ID()" not in code
        assert not re.search(r"N'USE ' \+ QUOTENAME\(@db\) \+ N'; (INSERT|SELECT)", code), "compiled in the database it runs in, and named in three parts"
    assert "UPDATE #frag SET stats_updated = STATS_DATE(object_id, index_id) WHERE db_id = @id" in INDEXES, "STATS_DATE answers for the current database alone"


def test_statistics_are_read_from_the_older_views_where_the_newer_one_is_not_there():
    assert "WHERE name = 'dm_db_stats_properties'" in STATISTICS
    newer, older = STATISTICS.split("IF @has_properties = 1 AND (SELECT compatibility_level FROM sys.databases WHERE database_id = @id) > 80", 1)[1].split(" ELSE SET @sql", 1)
    assert "CROSS APPLY sys.dm_db_stats_properties" in newer
    older = older[:older.index("BEGIN TRY")]
    assert "sys.sysindexes" in older and "x.rowmodctr > 500 + 0.20 * r.row_count" in older and "APPLY" not in older


def test_the_heaps_are_read_the_largest_first_within_a_time_and_the_rest_are_named():
    assert "FROM #todo ORDER BY pages DESC" in HEAPS
    assert "DATEDIFF(second, @started, GETDATE()) >= @budget_seconds" in HEAPS and "@pages / 100 > @max_sample_pages" in HEAPS
    assert "SELECT CAST('not_read:' + t.db_name + N'\\' + t.schema_name + N'.' + t.table_name AS varchar(400)), 'not read', 'unreadable', 'LOGGING'" in HEAPS
    assert "SET LOCK_TIMEOUT 15000;" in HEAPS, "a table held by a lock is one table not read, not a night without an answer"


def test_a_sample_whose_forwarded_records_were_not_multiplied_is():
    """SQL Server 2008 R2, read whole and by sample on the same day: 34,217 pages and 49,224 forwarded records, against 34,300 and 512. Pages and rows of a
    sample come times a hundred there and the forwarded records do not, so 14 % read as 0.1 % and no large heap ever reached the limit. 2017 multiplies
    all three (11,683 against 13,700): a sample is known by its whole hundreds, and what is a whole hundred already is let be."""
    assert ("SUM(ISNULL(ips.forwarded_record_count, 0) * CASE WHEN t.all_pages >= 10000 AND ips.page_count % 100 = 0 AND ips.record_count % 100 = 0 "
            "AND (@major <= 10 OR ips.forwarded_record_count % 100 <> 0) THEN 100 ELSE 1 END)") in HEAPS


def test_no_collector_divides_behind_a_test_that_keeps_no_order():
    """"rows > 0 AND x / rows" is no guard: SQL Server works out either side first. A heap of 36.5 GB without a row ended the whole metric in 8134 on the
    three servers that have such a heap. The divisor is made safe by itself, or the share worked out once in a CASE."""
    found = []
    for path in sorted((COLLECTORS / "sqlserver").rglob("*.sql")):
        text = re.sub(r"--[^\n]*", "", path.read_text(encoding="utf-8"))
        for match in re.finditer(r"([\w.]+)\s*(?:>|<>)\s*0\s+AND\s[^;]{0,90}?/\s*\(?\1\b", text):
            before = text[max(0, match.start() - 5):match.start()]
            if not re.search(r"WHEN\s*$", before):          # WHEN ... THEN is worked out in its order
                found.append(f"{path.name}: {match.group(0)[:70]}")
    assert found == []


def test_a_heap_without_a_row_is_listed_with_its_size():
    assert "OR h.record_count = 0" in HEAPS and "note=it holds no row, and keeps its pages until it is rebuilt" in HEAPS
    assert "without_a_row=" in HEAPS and "forwarded_pct = CASE WHEN record_count > 0 THEN CAST(forwarded * 100.0 / NULLIF(record_count, 0)" in HEAPS


def test_a_count_of_changes_near_two_to_the_31_is_not_known():
    """2,147,473,121 changes of a table updated 95 times stood as the most modified of its database."""
    assert "CASE WHEN x.rowmodctr >= 2000000000 OR x.rowmodctr < 0 THEN NULL" in STATISTICS
    assert "(x.rowmodctr < 2000000000 AND x.rowmodctr > 500 + 0.20 * r.row_count)" in STATISTICS and "N'not known')" in STATISTICS


def test_the_rows_of_a_heap_are_the_engines_own_count():
    """A sample of a table with few rows on many pages was 55 % off; the catalog knows them exactly."""
    assert "SUM(p.row_count) FROM" in HEAPS and "SUM(ips.page_count), MAX(t.row_count)," in HEAPS


def test_the_heaps_time_is_below_the_metrics_own_and_that_below_the_passs():
    metric = next(row for row in json.loads((ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json").read_text(encoding="utf-8"))["metrics"]
                  if row["metric_code"] == "MAINTENANCE_HEAP_FRAGMENTATION")
    commands = json.loads((ROOT / "dbabrain" / "jobs" / "catalogue" / "app_commands.json").read_text(encoding="utf-8"))
    rows = commands if isinstance(commands, list) else next(value for value in commands.values() if isinstance(value, list))
    whole_pass = next(row for row in rows if row["app_command_id"] == "APP-METRICS")["time_window"]["timeout"]
    budget = int(re.search(r"@budget_seconds int = (\d+)", HEAPS).group(1))
    assert budget + 120 < metric["time_window"]["timeout"] < whole_pass, "past its timeout the whole answer of a metric is lost"
