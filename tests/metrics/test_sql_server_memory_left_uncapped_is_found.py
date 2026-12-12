"""SQL Server's max server memory left uncapped, or set past what the OS needs, is found.

The operator, 2026-12-10: compare dbabrain with the well-known DB metrics and SRE practice and build
what is missing. Max server memory is the first line of every SQL Server checklist: at its default
2147483647 MB, or close to the RAM, the buffer pool grows until the OS pages and everything else on the
host starves. The inventory report printed "uncapped"; nothing graded it.

SQL_MEMORY_CONFIG grades it against the RAM. Its first runs (2026-12-11, 15 instances) found three
production instances uncapped and a dev instance capped at 50000 MB on 24 GB of RAM; and two faults of
its own, fixed: ISNULL took a nvarchar(1)'s length and printed "n/a" as "n", and SQL Server on Linux
names its engine service MSSQLSERVER, not "SQL Server (...)".
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from conftest import present_copies

ROOT = Path(__file__).resolve().parents[2]
SQL = ROOT / "dbabrain" / "metrics" / "collectors" / "sqlserver" / "114_sqlserver_memory_config.sql"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"


def _definition(path: Path = CATALOGUE) -> dict:
    return next(m for m in json.loads(path.read_text(encoding="utf-8"))["metrics"]
                if m["metric_code"] == "SQL_MEMORY_CONFIG")


def _sql() -> str:
    statement = "\n".join(line.split("--")[0] for line in SQL.read_text(encoding="utf-8").splitlines())
    return re.sub(r"\s+", " ", statement)


def test_it_reads_every_sql_server_in_one_file():
    assert _definition()["variants"] == [
        {"db_type": "sqlserver", "min_major_version": 0, "name": "sqlserver_all",
         "file": "sqlserver/114_sqlserver_memory_config.sql",
         "sql_settings": {"min_os_mb": 2048, "min_os_percent": 10}}]
    assert SQL.is_file()
    assert _definition(ROOT / "data" / "metric_definitions.example.json") == _definition()
    for copy in present_copies(ROOT / "data" / "metric_definitions.json"):
        assert _definition(copy) == _definition()


def test_the_os_keeps_the_larger_of_2_gb_and_a_tenth_of_the_ram():
    sql = _sql()
    assert "DECLARE @min_os_mb int = 2048;" in sql and "DECLARE @min_os_percent int = 10;" in sql
    assert ("SET @needed_mb = CASE WHEN @physical_mb * @min_os_percent / 100 > @min_os_mb "
            "THEN @physical_mb * @min_os_percent / 100 ELSE @min_os_mb END;") in sql


def test_uncapped_or_capped_past_the_ram_reads_as_nothing_left_and_is_a_warning():
    sql = _sql()
    assert "SET @left_mb = CASE WHEN @max_mb >= @physical_mb THEN 0 ELSE @physical_mb - @max_mb END;" in sql
    assert "CASE WHEN @left_mb < @needed_mb THEN 'WARNING' ELSE 'OK' END" in sql
    assert "CASE WHEN @max_mb >= 2147483647 THEN 'uncapped'" in sql
    assert "'CRITICAL'" not in sql


def test_the_memory_model_and_instant_file_initialization_are_reported_on_every_version():
    sql = _sql()
    assert sql.count("BEGIN TRY EXEC sp_executesql") == 2, "newer columns through dynamic SQL"
    assert "DECLARE @model nvarchar(64) = NULL, @ifi nvarchar(64) = NULL;" in sql, "ISNULL keeps the first type"
    assert "servicename = N''MSSQLSERVER''" in sql, "SQL Server on Linux"
    assert sql.count("(reported, not graded)") == 2
    assert "CONCAT(" not in sql.upper() and "IIF(" not in sql.upper(), "2008 R2"
