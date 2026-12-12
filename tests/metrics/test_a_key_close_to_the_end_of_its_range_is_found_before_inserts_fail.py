"""A key close to the end of its range is found before the inserts that take it fail.

The operator, 2026-12-10: compare dbabrain with the well-known database metrics and build what is
missing. Every engine's list has it and dbabrain had it on none: an int IDENTITY at 2,147,483,647
(SQL Server error 8115), a NOCYCLE sequence at MAXVALUE (Oracle ORA-08004), a PostgreSQL sequence
at its end - or, the one that is easy to miss, an int4 column fed by a bigint sequence, which fails
"integer out of range" while the sequence reads 0.00002 % used. Each fails every INSERT into its
table at once, with the disk half empty and every other metric green. DATABASE_KEY_EXHAUSTION reads
the share of the range used: WARNING at 80 %, CRITICAL at 95 %, one summary row a database.

On the estate the first run found a smallint IDENTITY at 3918 of 32767 on a production SQL Server,
the kind of key this exists for. The collectors are SQL, so these tests hold their text: what the
estate runs proves the rest (2022, 2008 R2, Oracle 23ai, PostgreSQL 18, 2026-12-10).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from conftest import present_copies

ROOT = Path(__file__).resolve().parents[2]
COLLECTORS = ROOT / "dbabrain" / "metrics" / "collectors"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"
FILES = {
    "sqlserver": COLLECTORS / "sqlserver" / "112_sqlserver_key_exhaustion.sql",
    "postgresql": COLLECTORS / "postgresql" / "078_postgresql_key_exhaustion.sql",
    "oracle": COLLECTORS / "oracle" / "114_oracle_key_exhaustion.sql",
}


def _definition(path: Path = CATALOGUE) -> dict:
    metrics = json.loads(path.read_text(encoding="utf-8"))["metrics"]
    return next(m for m in metrics if m["metric_code"] == "DATABASE_KEY_EXHAUSTION")


def _sql(engine: str) -> str:
    return FILES[engine].read_text(encoding="utf-8")


def test_one_metric_reads_the_three_engines_and_each_file_exists():
    variants = {v["db_type"]: v for v in _definition()["variants"]}
    assert set(variants) == set(FILES)
    for engine, path in FILES.items():
        assert variants[engine]["file"] == path.relative_to(COLLECTORS).as_posix() and path.is_file()
    # PostgreSQL catalogs are per database; SQL Server walks its databases from master.
    assert variants["postgresql"].get("per_database") is True
    assert variants["postgresql"]["min_major_version"] == 10, "pg_sequences is PostgreSQL 10"
    assert variants["oracle"]["min_major_version"] == 9, "an 8i is not applicable rather than failing"


def test_the_examples_and_the_data_ship_the_same_definition_as_the_catalogue():
    assert _definition(ROOT / "data" / "metric_definitions.example.json") == _definition()
    for copy in present_copies(ROOT / "data" / "metric_definitions.json"):
        assert _definition(copy) == _definition()


def test_it_runs_at_night_as_the_other_catalog_walks_do():
    window = _definition()["time_window"]
    assert (window["from_hour"], window["to_hour"], window["repeat_interval"]) == (1, 6, 72000)


def test_each_engine_grades_eighty_percent_a_warning_and_ninety_five_critical_as_named_values():
    # The 0.30.0 rule for thresholds: a DECLARE (SQL Server) or a params CTE, never a literal in a CASE.
    for engine in FILES:
        text = _sql(engine)
        for name, value in (("warning_percent", "80"), ("critical_percent", "95"), ("detail_percent", "50")):
            assert any(name in line and re.search(rf"\b{value}\b", line) for line in text.splitlines()), (engine, name)
        assert re.search(r">= [^\n]*critical_percent[^\n]* THEN 'CRITICAL'", text), engine
        assert re.search(r">= [^\n]*warning_percent[^\n]* THEN 'WARNING'", text), engine
        code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("--"))
        assert not re.search(r">= (50|80|95)\b", code), f"{engine}: a threshold written as a literal"


def test_a_database_is_one_finding_and_each_key_from_fifty_percent_is_logging_detail():
    for engine in FILES:
        text = _sql(engine)
        assert ":: keys" in text, engine
        assert "'LOGGING'" in text and re.search(r">= [^\n]*detail_percent", text), engine
        # The summary sorts first, so the row that warns survives the row cap.
        assert "ORDER BY" in text and "sort_rank" in text, engine


def test_a_key_that_wraps_cannot_run_out_and_is_left_out():
    assert "s.is_cycling = 0" in _sql("sqlserver")
    assert "NOT s.cycle" in _sql("postgresql")
    assert "s.cycle_flag = 'N'" in _sql("oracle")


def test_a_postgresql_sequence_is_held_to_the_range_of_the_int_column_it_feeds():
    text = _sql("postgresql")
    # serial (OWNED BY, deptype a) and identity (deptype i) both tie a sequence to its column.
    assert "d.deptype IN ('a', 'i')" in text
    assert "WHEN 'int4' THEN 2147483647" in text and "WHEN 'int2' THEN 32767" in text
    assert "LEAST(seq_limit" in text and "GREATEST(seq_limit" in text


def test_sql_server_reads_each_identity_type_to_its_own_limit_and_sequences_only_from_2012():
    text = _sql("sqlserver")
    for limit in ("255", "32767", "2147483647", "9223372036854775807"):
        assert limit in text
    # 10^38 does not fit a decimal(38, 0): a decimal identity's limit is p nines.
    assert "REPLICATE(''9'', ic.precision)" in text and "POWER(" not in text
    # sys.sequences is 2012 on; last_used_value is 2017 on, so it is never read.
    assert "WHEN @major >= 11 THEN" in text and "last_used_value" not in text
    # A 38-digit range times 100 overflows decimal arithmetic.
    assert "AS float) * 100" in text


def test_a_sql_server_database_the_login_cannot_read_is_one_error_row_not_a_failed_metric():
    text = _sql("sqlserver")
    assert "BEGIN CATCH" in text and "VALUES (@db, 0, 0)" in text
    assert "WHEN d.readable = 0 THEN 'ERROR'" in text
    assert "d.database_id > 4" in text, "the system databases have no keys of the operator's"


def test_oracle_leaves_the_schemas_oracle_maintains_out():
    text = _sql("oracle")
    for owner in ("'SYS'", "'SYSTEM'", "'XDB'", "'MDSYS'"):
        assert owner in text
