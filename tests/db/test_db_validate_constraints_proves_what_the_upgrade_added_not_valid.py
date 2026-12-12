"""`db.cli validate-constraints` proves the rows a key or CHECK added NOT VALID found, later, in a quiet hour.

The operator, 2026-12-10: *for the big tables like metric_results add the FK / CHECK without holding the
table long - NOT VALID, then VALIDATE later.* 1.530 and 1.531 added seventeen that way, and after the
2.89.31 deploy all seventeen read ``convalidated = false`` on the live store: every new row was held, the
27 million already in ``metric_results`` (56 million in its archive) never proven, and nothing in dbabrain
could prove them but a hand-typed ``ALTER``. The command lists them, and with ``--apply`` validates one at a
time, each in its own transaction - a lock that lets reads and writes go on - naming any whose rows fail.
"""

from __future__ import annotations

from dbabrain.db import cli as db_cli
from dbabrain.db import store_keys
from dbabrain.db.metric_store import STATUS_CHECK


class _Store:
    is_sqlite = False

    def __init__(self, pending, failing=()):
        self.pending = [{"name": n, "table": t, "size": "1 MB", "definition": "FOREIGN KEY (x)"} for n, t in pending]
        self.failing = set(failing)
        self.ran: list[str] = []

    def connect(self):
        return _Conn(self)


class _Conn:
    def __init__(self, store):
        self.store, self._rows = store, []

    def execute(self, sql, params=()):
        self.store.ran.append(sql)
        self._rows = []
        if "FROM pg_constraint" in sql:
            self._rows = [{"name": r["name"], "table_name": r["table"], "size": r["size"],
                           "definition": r["definition"]} for r in self.store.pending]
        elif "VALIDATE CONSTRAINT" in sql:
            name = sql.rsplit(" ", 1)[-1]
            if name in self.store.failing:
                raise RuntimeError(f'insert or update on table violates foreign key constraint "{name}"\nDETAIL: x')
            self.store.pending = [r for r in self.store.pending if r["name"] != name]
        return self

    def fetchall(self):
        return self._rows

    def commit(self):
        self.store.ran.append("COMMIT")

    def rollback(self):
        self.store.ran.append("ROLLBACK")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


PENDING = [("fk_reports_send_message", "reports"), ("ck_restore_run_files_size", "restore_run_files"),
           ("fk_metric_results_run", "metric_results"), (STATUS_CHECK, "metric_results")]


def _run(monkeypatch, capsys, store, *argv):
    monkeypatch.setattr(db_cli, "_active_target", lambda args: (None, store))
    code = db_cli.main(["validate-constraints", *argv])
    return code, capsys.readouterr().out


def _validated(store):
    return [sql for sql in store.ran if "VALIDATE" in sql]


def test_the_ones_the_upgrade_added_are_listed_and_nothing_is_run_without_apply(monkeypatch, capsys):
    store = _Store(PENDING)
    code, out = _run(monkeypatch, capsys, store)
    assert code == 0 and not _validated(store)
    assert "NOT VALID  fk_metric_results_run on metric_results (1 MB)" in out
    assert f"NOT VALID  {STATUS_CHECK}" in out and "--apply" in out
    # A rule added NOT VALID on purpose - never re-proven over the rows before it - is named, not offered.
    assert "left alone unless named with --name: ck_restore_run_files_size" in out
    assert "NOT VALID  ck_restore_run_files_size" not in out


def test_apply_validates_each_in_its_own_transaction_and_names_the_one_whose_rows_fail(monkeypatch, capsys):
    store = _Store(PENDING, failing={"fk_metric_results_run"})
    code, out = _run(monkeypatch, capsys, store, "--apply")
    assert code == 1
    assert "VALID      fk_reports_send_message" in out and f"VALID      {STATUS_CHECK}" in out
    assert "FAILED     fk_metric_results_run: insert or update on table violates" in out
    assert _validated(store) == ["ALTER TABLE reports VALIDATE CONSTRAINT fk_reports_send_message",
                                 "ALTER TABLE metric_results VALIDATE CONSTRAINT fk_metric_results_run",
                                 f"ALTER TABLE metric_results VALIDATE CONSTRAINT {STATUS_CHECK}"]
    # The one that failed did not undo the others: each was committed on its own.
    assert store.ran.count("COMMIT") == 2


def test_a_constraint_named_is_validated_even_when_it_was_added_not_valid_on_purpose(monkeypatch, capsys):
    store = _Store(PENDING)
    code, _out = _run(monkeypatch, capsys, store, "--name", "CK_restore_run_files_size", "--apply")
    assert code == 0
    assert _validated(store) == ["ALTER TABLE restore_run_files VALIDATE CONSTRAINT ck_restore_run_files_size"]


def test_a_store_with_everything_valid_says_so(monkeypatch, capsys):
    code, out = _run(monkeypatch, capsys, _Store([]), "--apply")
    assert code == 0 and "every constraint the upgrade added is valid" in out


def test_a_sqlite_store_has_nothing_to_validate(monkeypatch, capsys):
    store = _Store(PENDING)
    store.is_sqlite = True
    code, out = _run(monkeypatch, capsys, store, "--apply")
    assert code == 0 and "nothing is NOT VALID" in out and not store.ran


def test_every_key_and_the_status_check_are_the_ones_proven_later():
    assert db_cli.validated_later() == {key.name for key in store_keys.FOREIGN_KEYS} | {STATUS_CHECK}
    assert len(db_cli.validated_later()) == len(store_keys.FOREIGN_KEYS) + 1, "every key and the status check"
