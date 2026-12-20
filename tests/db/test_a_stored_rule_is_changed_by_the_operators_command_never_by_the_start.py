"""What the start refuses to change in the store, the operator changes by a command that names it.

The operator, 2026-12-17: *the code never drops, deletes or changes by itself*. Since 2.3 the start refuses a backup
catalog CHECK whose list grew (a new file type, a new run action) or that still is catalog version 1's column CHECK,
and refuses a ``metric_results`` holding status words this version does not store (audit 2026-12-17, F5 and F6).
Each refusal names a ``db.cli`` command, built as ``retire-index`` is: a plan first that shows what it would change,
``--apply`` to change it. ``widen-catalog-check`` drops the old CHECK and adds this version's in ONE transaction, so
the table is never without its rule; ``metric-statuses`` rewrites each old word through the status index.
"""

from __future__ import annotations

import contextlib
import json
import re

import pytest

from dbabrain.db import backup_catalog
from dbabrain.db import cli as db_cli
from dbabrain.lib import integrity as I


class _Catalog:
    """A PostgreSQL catalog's constraints: ``(table, name) -> definition``, as ``pg_get_constraintdef`` gives it.
    A DROP and an ADD change them only when committed; a rollback puts them back."""

    def __init__(self, constraints: dict[tuple[str, str], str], *, refuse_add: bool = False) -> None:
        self.committed = dict(constraints)
        self.constraints = dict(constraints)
        self.refuse_add = refuse_add
        self.sent: list[str] = []
        self._probe = ""

    def execute(self, sql: str, params=()):
        self.sent.append(sql)
        row = None
        if "FROM pg_constraint" in sql:
            name, table = params
            if table == "pg_temp.catalog_check_probe":
                row = {"definition": f"CHECK ({self._probe})"}
            elif (table, name) in self.constraints:
                row = {"definition": self.constraints[(table, name)]}
        probe = re.match(r"ALTER TABLE catalog_check_probe ADD CONSTRAINT catalog_check_probe CHECK \((.*)\) NOT VALID$",
                         sql, re.DOTALL)
        drop = re.match(r"ALTER TABLE (\w+) DROP CONSTRAINT (\w+)$", sql)
        add = re.match(r"ALTER TABLE (\w+) ADD CONSTRAINT (\w+) CHECK \((.*)\)( NOT VALID)?$", sql, re.DOTALL)
        if probe:
            self._probe = probe.group(1)
        elif drop:
            del self.constraints[(drop.group(1), drop.group(2))]
        elif add:
            if self.refuse_add:
                raise RuntimeError("check constraint is violated by some row")
            self.constraints[(add.group(1), add.group(2))] = f"CHECK ({add.group(3)})" + (add.group(4) or "")
        return _Answer(row)

    def commit(self) -> None:
        self.committed = dict(self.constraints)

    def rollback(self) -> None:
        self.constraints = dict(self.committed)


class _Answer:
    def __init__(self, row) -> None:
        self.row = row

    def fetchone(self):
        return self.row

    def fetchall(self):
        return [] if self.row is None else [self.row]


class _Target:
    is_sqlite = False

    def __init__(self, conn) -> None:
        self.conn = conn
        self.store = type("_Store", (), {"backend": "postgresql"})()

    @contextlib.contextmanager
    def connect(self):
        yield self.conn


def _run(monkeypatch, capsys, conn, *argv) -> tuple[int, dict]:
    monkeypatch.setattr(db_cli, "_active_target", lambda args: (None, _Target(conn)))
    code = db_cli.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


FILE_TYPES = I.check_list("file_type", I.FILE_TYPES)


# --------------------------------------------------------------------------- widen-catalog-check (F6)
def test_the_plan_names_the_table_and_both_texts_and_changes_nothing(monkeypatch, capsys):
    conn = _Catalog({("backup_files", "ck_backup_files_file_type"): "CHECK (file_type IN ('BAK'))"})

    code, answer = _run(monkeypatch, capsys, conn, "widen-catalog-check", "--name", "ck_backup_files_file_type")

    assert code == 0 and answer["success"] is True
    data = answer["data"]
    assert data["applied"] is False and data["table"] == "backup_files"
    assert data["drops"] == [{"constraint": "ck_backup_files_file_type", "definition": "CHECK (file_type IN ('BAK'))"}]
    assert data["add"] == {"constraint": "ck_backup_files_file_type", "definition": f"CHECK ({FILE_TYPES})",
                           "not_valid": False}
    assert "would drop" in answer["message"] and "--apply" in answer["message"]
    assert conn.committed == {("backup_files", "ck_backup_files_file_type"): "CHECK (file_type IN ('BAK'))"}
    assert not any(re.search(r"\bDROP CONSTRAINT\b", sql) for sql in conn.sent)


def test_apply_drops_and_adds_in_one_transaction(monkeypatch, capsys):
    conn = _Catalog({("backup_files", "ck_backup_files_file_type"): "CHECK (file_type IN ('BAK'))"})

    code, answer = _run(monkeypatch, capsys, conn, "widen-catalog-check", "--name", "ck_backup_files_file_type",
                        "--apply")

    assert code == 0 and answer["data"]["applied"] is True
    assert conn.committed == {("backup_files", "ck_backup_files_file_type"): f"CHECK ({FILE_TYPES})"}
    assert answer["data"]["after"] == f"CHECK ({FILE_TYPES})"
    changes = [sql for sql in conn.sent if re.match(r"ALTER TABLE backup_files (DROP|ADD) CONSTRAINT", sql)]
    assert [sql.split()[3] for sql in changes] == ["DROP", "ADD"]


def test_a_row_the_new_check_refuses_rolls_the_whole_change_back(monkeypatch, capsys):
    conn = _Catalog({("backup_files", "ck_backup_files_file_type"): "CHECK (file_type IN ('BAK'))"}, refuse_add=True)

    code, answer = _run(monkeypatch, capsys, conn, "widen-catalog-check", "--name", "ck_backup_files_file_type",
                        "--apply")

    assert code == 1 and answer["success"] is False and "keeps what it had" in answer["error"]
    assert conn.committed == {("backup_files", "ck_backup_files_file_type"): "CHECK (file_type IN ('BAK'))"}, \
        "the table is never left without its rule"


def test_version_ones_column_check_is_replaced_by_the_named_one(monkeypatch, capsys):
    conn = _Catalog({("restore_runs", "restore_runs_action_check"): "CHECK (action IN ('restore', 'copy_only'))"})

    code, answer = _run(monkeypatch, capsys, conn, "widen-catalog-check", "--name", "restore_runs_action_check",
                        "--apply")

    assert code == 0, answer
    assert conn.committed == {("restore_runs", "ck_restore_runs_action"):
                              f"CHECK ({I.check_list('action', I.RUN_ACTIONS)})"}


def test_a_check_already_as_this_version_writes_it_is_left_alone(monkeypatch, capsys):
    conn = _Catalog({("backup_files", "ck_backup_files_file_type"): f"CHECK ({FILE_TYPES})"})

    code, answer = _run(monkeypatch, capsys, conn, "widen-catalog-check", "--name", "ck_backup_files_file_type",
                        "--apply")

    assert code == 0 and answer["data"]["applied"] is False and "nothing to change" in answer["message"]
    assert not any(re.search(r"ALTER TABLE backup_files (DROP|ADD)", sql) for sql in conn.sent)


def test_a_name_the_catalog_does_not_declare_is_refused(monkeypatch, capsys):
    conn = _Catalog({})

    code, answer = _run(monkeypatch, capsys, conn, "widen-catalog-check", "--name", "pk_backup_files", "--apply")

    assert code == 2 and answer["success"] is False and "not a CHECK of the backup catalog" in answer["error"]
    assert not any("DROP" in sql for sql in conn.sent)


def test_the_starts_refusal_names_the_command():
    conn = _Catalog({(table, f"ck_{table}_{column}"): f"CHECK ({I.check_list(column, allowed)})"
                     for table, column, allowed in backup_catalog.WIDENED_CHECKS}
                    | {(table, name): f"CHECK ({check})" for table, name, check, _v in backup_catalog.ADDED_CONSTRAINTS})
    conn.constraints[("backup_files", "ck_backup_files_file_type")] = "CHECK (file_type IN ('BAK'))"
    from dbabrain.db.store_schema import StoreTableNotAsBuilt

    with pytest.raises(StoreTableNotAsBuilt, match="widen-catalog-check --name ck_backup_files_file_type"):
        backup_catalog._migrate(conn, "postgresql")


# --------------------------------------------------------------------------- metric-statuses (F5)
class _Statuses:
    """``metric_results`` by status: the reads ``status_rewrites`` sends, the UPDATEs the command sends."""

    def __init__(self, statuses: dict) -> None:
        self.statuses, self.committed = dict(statuses), dict(statuses)
        self.sent: list[str] = []
        self._rows: list[dict] = []
        self.rowcount = 0

    def execute(self, sql, params=()):
        self.sent.append(sql)
        self._rows = []
        if "WITH RECURSIVE" in sql:
            self._rows = [{"status": s} for s in sorted(s for s in self.statuses if s is not None)]
        elif "WHERE status IS NULL LIMIT 1" in sql:
            self._rows = [{"present": 1}] if None in self.statuses else []
        elif sql.startswith("SELECT COUNT(*) AS n FROM metric_results"):
            self._rows = [{"n": self.statuses.get(None if "IS NULL" in sql else params[0], 0)}]
        elif sql.startswith("UPDATE metric_results"):
            source = None if "IS NULL" in sql else params[1]
            self.rowcount = self.statuses.get(source, 0)
            self.statuses[params[0]] = self.statuses.get(params[0], 0) + self.statuses.pop(source)
        return self

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows

    def commit(self):
        self.committed = dict(self.statuses)

    def rollback(self):
        self.statuses = dict(self.committed)


def test_metric_statuses_says_what_it_would_rewrite_and_rewrites_only_with_apply(monkeypatch, capsys):
    conn = _Statuses({"OK": 10, "WARN": 4, None: 2})

    code, plan = _run(monkeypatch, capsys, conn, "metric-statuses")

    assert code == 0 and plan["data"]["applied"] is False
    assert {(item["from"], item["to"], item["rows"]) for item in plan["data"]["rewrites"]} == {
        ("WARN", "WARNING", 4), (None, "NO_DATA", 2)}
    assert "would rewrite" in plan["message"]
    assert conn.committed == {"OK": 10, "WARN": 4, None: 2}

    code, done = _run(monkeypatch, capsys, conn, "metric-statuses", "--apply")

    assert code == 0 and done["data"]["applied"] is True
    assert {item["from"]: item["changed"] for item in done["data"]["rewrites"]} == {"WARN": 4, None: 2}
    assert conn.committed == {"OK": 10, "WARNING": 4, "NO_DATA": 2}
    assert "ck_metric_results_status" in done["message"]
