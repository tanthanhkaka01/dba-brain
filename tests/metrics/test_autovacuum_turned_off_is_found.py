"""PostgreSQL autovacuum turned off - for the cluster, its statistics, or a table - is found.

The operator, 2026-12-10: compare dbabrain with the well-known DB metrics and SRE practice and build
what is missing. Every PostgreSQL checklist asks it first when a table bloats, a plan goes bad or the
xid age climbs: is autovacuum on, does it see anything (track_counts), and has some table been set
autovacuum_enabled = false - "for a load", then forgotten. POSTGRES_VACUUM_HEALTH read the dead rows
that result; nothing read the switch.

POSTGRES_AUTOVACUUM_DISABLED reads it in each database. Checked on the lab (2026-12-11) inside a
transaction rolled back: a table set autovacuum_enabled = off and one set toast.autovacuum_enabled =
false were both named, WARNING, with the database's row counting two; the store and the lab clean.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from conftest import present_copies

ROOT = Path(__file__).resolve().parents[2]
SQL = ROOT / "dbabrain" / "metrics" / "collectors" / "postgresql" / "081_postgresql_autovacuum_disabled.sql"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"


def _definition(path: Path = CATALOGUE) -> dict:
    return next(m for m in json.loads(path.read_text(encoding="utf-8"))["metrics"]
                if m["metric_code"] == "POSTGRES_AUTOVACUUM_DISABLED")


def _sql() -> str:
    statement = "\n".join(line for line in SQL.read_text(encoding="utf-8").splitlines()
                          if not line.lstrip().startswith("--"))
    return re.sub(r"\s+", " ", statement)


def test_it_runs_in_every_database_of_a_postgresql_cluster():
    assert _definition()["variants"] == [
        {"db_type": "postgresql", "min_major_version": 9, "name": "postgresql_per_database",
         "file": "postgresql/081_postgresql_autovacuum_disabled.sql", "per_database": True}]
    assert SQL.is_file()
    assert _definition(ROOT / "data" / "metric_definitions.example.json") == _definition()
    for copy in present_copies(ROOT / "data" / "metric_definitions.json"):
        assert _definition(copy) == _definition()


def test_each_database_says_it_was_read_and_warns_when_autovacuum_or_its_statistics_are_off():
    sql = _sql()
    assert "current_database() || ' :: autovacuum' AS metric_item" in sql, "one row a database, always"
    assert ("CASE WHEN st.autovacuum = 'off' OR st.track_counts = 'off' OR (SELECT count(*) FROM disabled) > 0 "
            "THEN 'WARNING' ELSE 'OK' END") in sql


def test_a_table_or_its_toast_table_set_autovacuum_off_is_named_in_any_spelling():
    sql = _sql()
    assert sql.count("lower(o.option_value) IN ('false', 'off', 'no', '0', 'f', 'n')") == 2, "table and TOAST"
    assert "pg_options_to_table(c.reloptions)" in sql and "pg_options_to_table(t.reloptions)" in sql
    assert "LEFT JOIN pg_class AS t ON t.oid = c.reltoastrelid" in sql
    assert "c.relkind IN ('r', 'm', 'p')" in sql, "tables, materialized views, partitioned tables"


def test_the_tables_are_listed_oldest_xid_age_first_and_capped():
    sql = _sql()
    assert "ORDER BY d.xid_age DESC LIMIT 50" in sql
    assert "'dead_rows', 'WARNING'" in sql
