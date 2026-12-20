"""A metric result is stored in one status vocabulary, and the store holds it to it.

The operator, 2026-12-10: *the results are not consistent - WARN beside WARNING; look at which are
standard (OK, LOGGING, WARNING, CRITICAL, ERROR ...) and follow them, and put a check constraint on
the metric table.* The live table held 4072 WARN rows of 27 million beside 66697 WARNING: the OS
scripts printed WARN, the SQL collectors WARNING, and the store kept whatever came, so every reader
carried its own aliases and a query for ``status = 'WARNING'`` missed a share of the warnings. The
metric definitions and the severity maps already used six words; the results now do too, and a
CHECK on ``metric_results.status`` refuses anything else.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest

from dbabrain.lib import metric_status
from conftest import shipped_config

ROOT = Path(__file__).resolve().parents[2]
COLLECTORS = ROOT / "dbabrain" / "metrics" / "collectors"


# ---------------------------------------------------------------- the vocabulary


def test_six_statuses_are_stored_and_the_definitions_and_severity_maps_name_the_same_six():
    from dbabrain.lib import severity_map
    from dbabrain.metrics import definitions

    assert metric_status.RESULT_STATUSES == ("OK", "LOGGING", "WARNING", "CRITICAL", "ERROR", "NO_DATA")
    assert definitions.SUPPORTED_ERROR_SEVERITIES == set(metric_status.RESULT_STATUSES)
    assert severity_map.STATUSES == set(metric_status.RESULT_STATUSES)


def test_warn_is_read_as_warning_and_case_and_spaces_do_not_matter():
    assert metric_status.normalize(" warn ") == "WARNING"
    assert metric_status.normalize("Critical") == "CRITICAL"
    # Only the metric knows what its failed collection weighs: UNKNOWN is left for it to grade.
    assert metric_status.normalize("unknown") == "UNKNOWN"
    assert not metric_status.is_stored("WARN") and metric_status.is_stored("WARNING")


def test_every_collector_script_prints_warning_never_warn():
    pattern = re.compile(r"(?<![_A-Za-z$])WARN(?![_A-Za-z])")
    offenders = [path.relative_to(COLLECTORS).as_posix()
                 for path in COLLECTORS.rglob("*") if path.suffix in {".sh", ".ps1", ".vbs", ".sql"}
                 and pattern.search(path.read_text(encoding="utf-8", errors="replace"))]
    assert offenders == [], "the stored word is WARNING - the engine still reads WARN, the scripts never print it"


# ---------------------------------------------------------------- the engine


def _metric(code: str = "OS_CPU_USAGE"):
    from dbabrain.metrics.definitions import load_metric_definitions

    return {m.metric_code: m for m in load_metric_definitions(shipped_config("metric_definitions.json"))}[code]


def _target():
    from dbabrain.metrics.models import MetricTarget

    return MetricTarget(target_id="ACME-192-0-2-50-HOST", server_id="ACME-192-0-2-50-HOST", ip="192.0.2.50",
                        db_type="host", db_name="", credential_name="c", platform="linux",
                        cmd_access={"enabled": True, "method": "ssh", "host": "192.0.2.50"})


def _result(status: str, code: str = "OS_CPU_USAGE", message: str = "cpu=85"):
    from dbabrain.metrics.collector import _row_to_result

    row = {"metric_item": "cpu", "metric_value": "85", "metric_unit": "percent", "status": status, "message": message}
    return _row_to_result(row, _metric(code), _target(), 3, "2026-12-10T14:00:00Z")


def test_a_row_a_script_printed_warn_is_stored_as_warning():
    result = _result("WARN")
    assert result.status == "WARNING" and result.error_type == "CHECK_FAILED"


def test_a_script_that_caught_its_own_failure_is_graded_as_the_metric_grades_a_failed_collection():
    # OS_SERVICE_INVENTORY is LOGGING on every failure (the operator: no alert, logging only); the
    # script's UNKNOWN used to be stored as UNKNOWN, which the readers took for a warning.
    logging_only = _result("UNKNOWN", code="OS_SERVICE_INVENTORY", message="Get-CimInstance failed: access denied")
    assert logging_only.status == "LOGGING"
    warning = _result("UNKNOWN", message="permission denied reading /proc/stat")
    assert warning.status == _metric().execution_error_severity == "WARNING"
    # Filed as the monitoring failing, from its message, as an engine-caught failure is - a finding
    # about the host would be CHECK_FAILED whatever the message said.
    assert warning.error_type == "PERMISSION_DENIED"
    assert _result("WARN", message="permission denied reading /proc/stat").error_type == "CHECK_FAILED"


def test_a_status_nothing_knows_is_kept_as_an_error_with_its_word_never_dropped():
    from dbabrain.metrics.collector import _metric_result

    result = _metric_result(_metric(), _target(), 3, "2026-12-10T14:00:00Z", status="SUPPRESS", message="x")
    assert result.status == "ERROR"
    assert "status SUPPRESS is not a metric status, stored as ERROR" in result.message


# ---------------------------------------------------------------- the store


def _store(tmp_path):
    from dbabrain.db.metric_store import MetricStore

    store = MetricStore(tmp_path / "store.sqlite")
    store.initialize(force=True)
    return store


def _insert(conn, status):
    conn.execute("INSERT INTO metric_results (run_id, metric_code, status, collected_at) "
                 "VALUES (1, 'OS_CPU_USAGE', ?, '2026-12-10T14:00:00Z')", (status,))


def test_a_new_store_refuses_a_status_outside_the_six_and_takes_each_of_them(tmp_path):
    path = tmp_path / "store.sqlite"
    _store(tmp_path)
    with sqlite3.connect(path) as conn:
        for status in metric_status.RESULT_STATUSES:
            _insert(conn, status)
        for bad in ("WARN", "UNKNOWN", "warning"):
            with pytest.raises(sqlite3.IntegrityError, match="ck_metric_results_status"):
                _insert(conn, bad)
        with pytest.raises(sqlite3.IntegrityError, match="NOT NULL"):
            _insert(conn, None)


def test_both_table_definitions_carry_the_check_the_vocabulary_writes():
    from dbabrain.db import metric_store, store_schema

    check = f"CHECK ({metric_status.check_sql()})"
    assert check in metric_store.SCHEMA_SQL
    assert check in re.sub(r"\s+", " ", Path(store_schema.__file__).read_text(encoding="utf-8"))


class _FakePostgres:
    """Answers the migration's catalog reads from a table of statuses, and records what it runs."""

    def __init__(self, statuses: dict, *, constraint: bool = False, lock_fails: bool = False):
        self.statuses, self.constraint, self.lock_fails = dict(statuses), constraint, lock_fails
        self.ran: list[str] = []
        self._rows: list[dict] = []
        self.rowcount = 0

    def execute(self, sql, params=()):
        self.ran.append(sql)
        self._rows = []
        if "FROM pg_constraint" in sql:
            self._rows = [{"present": 1}] if self.constraint else []
        elif "WITH RECURSIVE" in sql:
            self._rows = [{"status": s} for s in sorted(s for s in self.statuses if s is not None)]
        elif "WHERE status IS NULL LIMIT 1" in sql:
            self._rows = [{"present": 1}] if None in self.statuses else []
        elif sql.startswith("SELECT COUNT(*) AS n FROM metric_results"):
            self._rows = [{"n": self.statuses.get(None if "IS NULL" in sql else params[0], 0)}]
        elif sql.startswith("UPDATE metric_results"):
            source = None if "IS NULL" in sql else params[1]
            self.rowcount = self.statuses.get(source, 0)
            self.statuses[params[0]] = self.statuses.get(params[0], 0) + self.statuses.pop(source)
        elif sql.startswith("ALTER TABLE metric_results ADD CONSTRAINT"):
            if self.lock_fails:
                raise RuntimeError("canceling statement due to lock timeout")
            self.constraint = True
        return self

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows


def _fake(statuses, **kwargs):
    return _FakePostgres(statuses, **kwargs)


def test_a_store_holding_old_status_words_is_refused_at_start_and_nothing_is_rewritten():
    """F5 of the 2026-12-17 audit: until 2.3 the start rewrote the old words itself (WARN -> WARNING, none ->
    NO_DATA, any other -> ERROR) before it added the CHECK - a change to stored rows nobody asked for. The operator:
    *the code never changes, drops or deletes by itself*. The start now refuses, naming each word, its rows, what it
    would become and the command that rewrites them; no UPDATE and no ALTER is sent."""
    from dbabrain.db.metric_store import hold_results_to_the_stored_statuses
    from dbabrain.db.store_schema import StoreTableNotAsBuilt

    fake = _fake({"OK": 24358723, "WARNING": 66697, "WARN": 4072, "UNKNOWN": 3, "ok": 1, None: 2})
    with pytest.raises(StoreTableNotAsBuilt) as refused:
        hold_results_to_the_stored_statuses(fake)

    said = str(refused.value)
    for part in ("4072 row(s) WARN -> WARNING", "3 row(s) UNKNOWN -> WARNING", "1 row(s) ok -> OK",
                 "2 row(s) with no status -> NO_DATA", "db.cli metric-statuses"):
        assert part in said, said
    assert not any(sql.startswith(("UPDATE", "ALTER")) for sql in fake.ran)
    assert fake.statuses["WARN"] == 4072


def test_the_operators_command_rewrites_through_the_index_and_the_next_start_holds_the_check():
    from dbabrain.db.metric_store import hold_results_to_the_stored_statuses, rewrite_statuses, status_rewrites

    fake = _fake({"OK": 24358723, "WARNING": 66697, "WARN": 4072, "UNKNOWN": 3, "ok": 1})
    plan = status_rewrites(fake)
    assert not any(sql.startswith("UPDATE") for sql in fake.ran), "the plan only reads"
    assert {(item["from"], item["to"], item["rows"]) for item in plan} == {
        ("WARN", "WARNING", 4072), ("UNKNOWN", "WARNING", 3), ("ok", "OK", 1)}

    done = rewrite_statuses(fake, plan)

    assert {item["from"]: item["changed"] for item in done} == {"WARN": 4072, "UNKNOWN": 3, "ok": 1}
    assert fake.statuses == {"OK": 24358724, "WARNING": 66697 + 4072 + 3}
    # Every rewrite is by one status value - the index, never a scan of the whole table.
    assert all("WHERE status = ?" in sql or "WHERE status IS NULL" in sql
               for sql in fake.ran if sql.startswith("UPDATE"))
    assert hold_results_to_the_stored_statuses(fake) is True
    alter = next(sql for sql in fake.ran if sql.startswith("ALTER TABLE"))
    assert alter.endswith("NOT VALID") and metric_status.check_sql() in alter


def test_a_store_already_held_is_left_alone():
    from dbabrain.db.metric_store import hold_results_to_the_stored_statuses

    fake = _fake({"OK": 1, "WARN": 1}, constraint=True)
    assert hold_results_to_the_stored_statuses(fake) is True
    assert not any(sql.startswith(("UPDATE", "ALTER")) for sql in fake.ran)


def test_a_lock_not_had_in_five_seconds_gives_up_in_its_savepoint_rather_than_stall_collection():
    from dbabrain.db.metric_store import hold_results_to_the_stored_statuses

    fake = _fake({"WARNING": 2}, lock_fails=True)
    assert hold_results_to_the_stored_statuses(fake) is False
    assert "SET LOCAL lock_timeout = '5s'" in fake.ran
    assert fake.ran[-1] == "ROLLBACK TO SAVEPOINT metric_status_check"
