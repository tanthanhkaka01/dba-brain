"""A prepared or in-doubt transaction nobody finished is found while it still holds its locks.

The operator, 2026-12-10: compare dbabrain with the well-known database metrics and SRE practice and
build what is missing. A two-phase transaction - PostgreSQL's PREPARE TRANSACTION (XA, a Java EE
transaction manager), Oracle's distributed transaction over a database link - can be left between its
phases when the coordinator or the link fails. It has no session: POSTGRES_LONG_TRANSACTIONS and the
blocking metrics read sessions, so nothing in dbabrain saw it, while it held its locks (Oracle
ORA-01591 for anyone touching its rows) and, on PostgreSQL, the xmin horizon - vacuum removing nothing
newer, bloat and xid age growing toward wraparound. check_postgres' prepared_txns and every Oracle
checklist (dba_2pc_pending) read it. TRANSACTION_PREPARED_IN_DOUBT grades each by its age: WARNING at
5 minutes, CRITICAL at 1 hour, with one summary row always.

The collectors are SQL, so these tests hold their text; PostgreSQL 18 (the store and a lab), the 23ai
lab and an 8i production database ran them (2026-12-11).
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
    "postgresql": COLLECTORS / "postgresql" / "079_postgresql_prepared_transactions.sql",
    "oracle": COLLECTORS / "oracle" / "116_oracle_in_doubt_transactions.sql",
}


def _definition(path: Path = CATALOGUE) -> dict:
    metrics = json.loads(path.read_text(encoding="utf-8"))["metrics"]
    return next(m for m in metrics if m["metric_code"] == "TRANSACTION_PREPARED_IN_DOUBT")


def _sql(engine: str) -> str:
    return FILES[engine].read_text(encoding="utf-8")


def test_one_metric_reads_postgresql_and_every_oracle_and_each_file_exists():
    variants = {v["db_type"]: v for v in _definition()["variants"]}
    assert set(variants) == set(FILES), "SQL Server and MySQL have no variant: not applicable, never an error"
    for engine, path in FILES.items():
        assert variants[engine]["file"] == path.relative_to(COLLECTORS).as_posix() and path.is_file()
    assert variants["oracle"]["min_major_version"] == 0 and "max_major_version" not in variants["oracle"]
    assert not variants["postgresql"].get("per_database"), "pg_prepared_xacts is cluster-wide: read once"


def test_the_examples_and_the_data_ship_the_same_definition_as_the_catalogue():
    assert _definition(ROOT / "data" / "metric_definitions.example.json") == _definition()
    for copy in present_copies(ROOT / "data" / "metric_definitions.json"):
        assert _definition(copy) == _definition()


def test_five_minutes_is_a_warning_and_an_hour_critical_on_both_engines():
    postgres = _sql("postgresql")
    # One a line since 1.552, so sql_settings can state them (metric_definitions.json).
    assert "300 AS warn_seconds," in postgres and "3600 AS critical_seconds" in postgres
    assert "age_seconds >= p.critical_seconds THEN 'CRITICAL'" in postgres
    assert "age_seconds >= p.warn_seconds THEN 'WARNING'" in postgres
    oracle = _sql("oracle")
    assert re.search(r"\* 86400\) - 3600\), -1,", oracle) and re.search(r"\* 86400\) - 300\), -1, 'OK', 'WARNING'", oracle)
    assert "warn_at=300, critical_at=3600" in oracle


def test_an_oracle_transaction_already_forced_holds_nothing_and_is_named_to_purge():
    oracle = _sql("oracle")
    assert "DECODE(LOWER(p.state), 'forced commit', 'OK', 'forced rollback', 'OK'," in oracle
    assert "PURGE_LOST_DB_ENTRY" in oracle and "purge the entry" in oracle


def test_none_at_all_is_one_ok_summary_row_never_no_data():
    assert "'prepared_transactions' AS metric_item" in _sql("postgresql")
    assert "two-phase commit is off, none can exist" in _sql("postgresql")
    assert "'in_doubt_transactions' AS metric_item" in _sql("oracle")
    assert _definition()["empty_result_is_ok"] is False


def test_the_oracle_file_runs_on_8i_no_with_and_no_case():
    statement = "\n".join(line for line in _sql("oracle").splitlines() if not line.lstrip().startswith("--"))
    assert not re.search(r"^\s*WITH\b", statement, re.M | re.I)
    assert not re.search(r"\bCASE\b", statement, re.I), "CASE in SQL is 8.1.6; DECODE runs on every 8i"
    assert "FROM dba_2pc_pending" in statement


def test_each_engine_gets_its_own_sentence_on_what_to_do():
    by_engine = _definition()["report_policy"]["action_by_db_type"]
    assert "COMMIT PREPARED" in by_engine["postgresql"] and "COMMIT FORCE" in by_engine["oracle"]
