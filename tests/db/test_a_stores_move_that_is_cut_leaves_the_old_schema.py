"""``migrate-types --into`` cut anywhere has written nothing to the schema it reads, and is run again (UC-334-TC02).

A made-up connection writes down each statement; it is lost at one of them, as when the host goes or somebody ends the run.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from dbabrain.db import migrate_types

COLUMN = {"data_type": "text", "udt_name": "text", "column_default": None, "is_nullable": "YES", "character_maximum_length": None}


class Lost(BaseException):
    """The process is ended: no handler of the program sees it."""


class _Conn:
    def __init__(self, sent, cut_at, existing):
        self.sent, self.cut_at, self.existing = sent, cut_at, existing

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def execute(self, sql, *_args):
        if self.cut_at and self.cut_at in sql:
            raise Lost(sql)
        self.sent.append(" ".join(sql.split()))
        return SimpleNamespace(fetchone=lambda: {"n": self.existing} if "count(*) AS n" in sql else None, fetchall=list, rowcount=1)

    def commit(self):
        self.sent.append("COMMIT")

    rollback = commit


def _move(monkeypatch, *, cut_at="", existing=0, replace=False):
    sent = []
    target = SimpleNamespace(is_sqlite=False, store=SimpleNamespace(postgresql=SimpleNamespace(schema="old")), connect=lambda: _Conn(sent, cut_at, existing))
    monkeypatch.setattr(migrate_types, "_into_target", lambda _target, _schema: target)
    monkeypatch.setattr(migrate_types, "initialize_all", lambda *_a: sent.append("MADE"))
    monkeypatch.setattr(migrate_types, "_columns", lambda _conn, schema: {
        table: {"id": dict(COLUMN)} for table in ("job_runs", "metric_results", "restore_runs", "restore_chain_files")})
    try:
        report = migrate_types.copy_into(target, "new", (), apply=True, replace=replace, restore_moments=lambda _conn: {})
    except Lost:
        report = None
    return report, sent


def _writes_to_the_old(sent):
    """Statements that would change ``old``: anything that names it and is not a read of it."""
    return [sql for sql in sent if re.search(r'"old"|\bold\.', sql) and not re.match(r"(SELECT|INSERT INTO \"new\"\S* .* FROM \"old\"|CREATE TEMP TABLE \S+ AS SELECT)", sql)]


@pytest.mark.parametrize("cut_at", ['CREATE SCHEMA "new"', "TRUNCATE", 'INSERT INTO "new"."job_runs"', 'INSERT INTO "new"."metric_results"', "session_replication_role = origin"])
def test_cut_anywhere_nothing_was_written_to_the_schema_it_reads(monkeypatch, cut_at):
    report, sent = _move(monkeypatch, cut_at=cut_at)
    assert report is None and sent, "it was cut there"
    assert _writes_to_the_old(sent) == []


def test_run_again_it_refuses_the_half_made_schema_until_it_is_told_to_replace_it(monkeypatch):
    report, sent = _move(monkeypatch, existing=3)
    assert report["applied"] is False and "refused" in report["message"] and "--replace" in report["message"]
    assert [sql for sql in sent if not sql.startswith("SELECT")] == []
    report, sent = _move(monkeypatch, existing=3, replace=True)
    assert report["applied"] is True and 'DROP SCHEMA IF EXISTS "new" CASCADE' in sent and _writes_to_the_old(sent) == []
