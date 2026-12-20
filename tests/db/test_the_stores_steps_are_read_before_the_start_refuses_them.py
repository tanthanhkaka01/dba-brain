"""What a new version's start would refuse is read before the old one is stopped (2.5.0.8).

2026-12-19: 2.90.03 was switched onto the worker while the backup catalog still held two rules the version had changed. The
start refuses such a rule and names the operator's command - rightly - but it did so after the old container was gone, and
every backup failed for 13 minutes. ``db store-steps`` asks the same questions read only; ``deploy-code`` runs it first.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest
from test_a_stored_rule_is_changed_by_the_operators_command_never_by_the_start import FILE_TYPES, _Catalog, _run

from dbabrain.db import backup_catalog, envelope_generations, store_steps

NULLS = "SELECT is_nullable FROM information_schema.columns"


class _Store(_Catalog):
    """The catalog's fake, with the columns still NOT NULL and the metric status words a store holds."""

    def __init__(self, constraints=None, *, not_null=(), statuses=(), refuse_add=False):
        super().__init__(constraints or {}, refuse_add=refuse_add)
        self.not_null, self.statuses = set(not_null), list(statuses)

    def execute(self, sql, params=()):
        relaxed = re.match(r"ALTER TABLE (\w+) ALTER COLUMN (\w+) DROP NOT NULL$", sql)
        if relaxed:
            self.sent.append(sql)
            self.not_null.discard(relaxed.groups())
            return _Rows([])
        if NULLS in sql:
            return _Rows([{"is_nullable": "NO" if tuple(params) in self.not_null else "YES"}])
        return super().execute(sql, params)


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


OLD = {("backup_files", "ck_backup_files_file_type"): "CHECK (file_type IN ('BAK'))"}
RELAXED_NAME, RELAXED_AT = next(iter(backup_catalog.relaxed_names().items()))


@pytest.fixture(autouse=True)
def _metrics(monkeypatch):
    """``metric_results`` as a store has it: no status CHECK yet, the words the fake store names."""
    monkeypatch.setattr(store_steps.archive_keys, "table_exists", lambda conn, table, *, backend: True)
    monkeypatch.setattr(store_steps.metric_store, "status_rewrites",
                        lambda conn: [{"from": word, "to": "WARNING", "rows": 3} for word in conn.statuses])
    monkeypatch.setattr(store_steps.metric_store, "rewrite_statuses",
                        lambda conn, rewrites: conn.statuses.clear() or rewrites)


def test_a_store_ready_for_the_version_has_no_step(monkeypatch, capsys):
    code, answer = _run(monkeypatch, capsys, _Store(), "store-steps")

    assert (code, answer["data"]["steps"]) == (0, []) and "nothing to do" in answer["message"]


def test_each_rule_the_start_would_refuse_is_named_with_its_command_and_nothing_is_changed(monkeypatch, capsys):
    store = _Store(OLD, not_null=[RELAXED_AT], statuses=["WARN"])

    code, answer = _run(monkeypatch, capsys, store, "store-steps")

    assert code == 3 and answer["data"]["applied"] is False
    assert [step["command"] for step in answer["data"]["steps"]] == [
        "db widen-catalog-check --name ck_backup_files_file_type --apply",
        f"db widen-catalog-check --name {RELAXED_NAME} --apply", "db metric-statuses --apply"]
    assert "3 row(s) WARN -> WARNING" in answer["message"]
    assert store.committed == OLD and store.not_null == {RELAXED_AT} and store.statuses == ["WARN"]


def test_apply_takes_every_step_and_reads_that_none_is_left(monkeypatch, capsys):
    store = _Store(OLD, not_null=[RELAXED_AT], statuses=["WARN"])

    code, answer = _run(monkeypatch, capsys, store, "store-steps", "--apply")

    assert code == 0 and len(answer["data"]["taken"]) == 3 and answer["data"]["steps"] == []
    assert store.committed[("backup_files", "ck_backup_files_file_type")] == f"CHECK ({FILE_TYPES})"
    assert not store.not_null and not store.statuses


def test_a_version_one_check_is_one_step_not_two(monkeypatch, capsys):
    store = _Store({("backup_files", "backup_files_file_type_check"): "CHECK (file_type IN ('BAK'))", **OLD})

    _code, answer = _run(monkeypatch, capsys, store, "store-steps")

    assert [step["command"] for step in answer["data"]["steps"]] == [
        "db widen-catalog-check --name backup_files_file_type_check --apply"]


def test_a_step_for_a_hand_refuses_the_whole_apply_before_the_first_change(monkeypatch, capsys):
    table, unique = envelope_generations.SCHEMA_ONE_UNIQUES[0]
    store = _Store(OLD)
    monkeypatch.setattr(envelope_generations, "holds_constraint", lambda conn, backend, held, name: held == table)

    code, answer = _run(monkeypatch, capsys, store, "store-steps", "--apply")

    assert code == 3 and answer["success"] is False
    assert "nothing changed" in str(answer["error"]) + answer["message"] and unique in str(answer)
    assert store.committed == OLD


def test_a_step_that_fails_is_rolled_back_and_what_is_left_is_named(monkeypatch, capsys):
    store = _Store(OLD, refuse_add=True)

    code, answer = _run(monkeypatch, capsys, store, "store-steps", "--apply")

    assert code == 1 and answer["success"] is False and "ck_backup_files_file_type" in str(answer)
    assert store.committed == OLD


def test_a_sqlite_store_names_the_table_it_cannot_start_on(monkeypatch):
    monkeypatch.undo()
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    assert store_steps.pending(conn, backend="sqlite") == []
    conn.execute("CREATE TABLE reports (report_id INTEGER PRIMARY KEY, report_type TEXT)")

    [step] = store_steps.pending(conn, backend="sqlite")

    assert (step["table"], step["by"]) == ("reports", "hand") and "report_type -> report_types" in step["found"]


def test_every_module_whose_start_refuses_a_table_is_asked():
    """A refusal added in another module would be met after the switch again."""
    folder = Path(store_steps.__file__).parent
    raising = {path.stem for path in folder.glob("*.py")
               if re.search(r"raise (StoreTableNotAsBuilt|_not_as_built)\(", path.read_text(encoding="utf-8"))}

    assert raising == set(store_steps.ASKED)


def test_the_tables_with_a_schema_one_unique_are_those_the_stores_migrate():
    folder = Path(store_steps.__file__).parent
    called = set()
    for path in folder.glob("*.py"):
        called |= set(re.findall(r'G\.migrate\(.*?table="(\w+)",\s*old_constraint="(\w+)"', path.read_text(encoding="utf-8"), re.DOTALL))

    assert called == set(envelope_generations.SCHEMA_ONE_UNIQUES)
