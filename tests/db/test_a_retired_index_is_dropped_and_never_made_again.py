"""An index the store's queries never read is retired: dropped without holding its table, and never made again.

ORD 559 (2026-12-16): the worker's store at 98% CPU, and three of its largest indexes never scanned once since
the schema was made on 03/12 - ``ix_metric_results_importance`` (281 MB on the most written table: the one query
on importance is an OR no plan reads it for), ``ix_sla_results_policy_id`` and ``ix_sla_results_status`` (63 and
61 MB; sla_results is read by sla_run_id only). The operator: *drop them*. Dropped by hand, the next start's
``CREATE INDEX IF NOT EXISTS`` makes each again; so the code stops declaring them, ``index_check.RETIRED`` names
them, ``db.cli retire-index`` drops one - CONCURRENTLY on PostgreSQL, a plain DROP waits for every query on
metric_results and holds every write behind it - and ``check`` names one a store still has.
"""

import re
import sqlite3

from dbabrain.db import cli as db_cli
from dbabrain.db import index_check
from dbabrain.db.metric_store import MetricStore
from dbabrain.db.sla_store import SlaStore

# The operator's word for each (ORD 559, 2026-12-16): the first three, then the daily-report flag's, which also kept
# every marking of a told row from being a HOT update.
RETIRED = ("ix_metric_results_importance", "ix_sla_results_policy_id", "ix_sla_results_status",
           "ix_metric_results_daily_report_created")


class _Target:
    is_sqlite = True

    def __init__(self, path):
        self.path = path

    def connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn


def _store(tmp_path):
    db = tmp_path / "store.sqlite"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE metric_results (importance INTEGER)")
        conn.execute("CREATE INDEX ix_metric_results_importance ON metric_results(importance)")
    return db


def _indexes(db):
    with sqlite3.connect(db) as conn:
        return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}


def test_the_retired_ones_are_declared_nowhere():
    assert set(index_check.RETIRED) == set(RETIRED)
    assert not set(RETIRED) & set(index_check.declared_indexes()), "a retired index the schema still makes"


def test_a_reason_says_what_is_true_of_every_store_and_of_no_one_store():
    """`check` prints it on any installation: a size, a count or a date read on one store once is wrong on the others."""
    for index, (_table, why) in index_check.RETIRED.items():
        assert not re.search(r"\d", why), (index, why)
        assert why and why == why.strip()


def test_a_new_store_makes_none_of_them(tmp_path):
    MetricStore(tmp_path / "m.sqlite").initialize()
    SlaStore(tmp_path / "s.sqlite").initialize()
    assert not set(RETIRED) & (_indexes(tmp_path / "m.sqlite") | _indexes(tmp_path / "s.sqlite"))


def test_without_apply_it_only_reports_and_with_apply_it_drops(monkeypatch, tmp_path, capsys):
    db = _store(tmp_path)
    monkeypatch.setattr(db_cli, "_active_target", lambda args: (None, _Target(str(db))))
    assert db_cli.main(["retire-index", "--name", "ix_metric_results_importance"]) == 0
    assert ("present - retired: on the most written table; the one query on importance" in capsys.readouterr().out
            and "ix_metric_results_importance" in _indexes(db))

    assert db_cli.main(["retire-index", "--name", "ix_metric_results_importance", "--apply"]) == 0
    assert "ix_metric_results_importance: dropped" in capsys.readouterr().out and not _indexes(db)


def test_run_again_once_dropped_it_says_so_and_changes_nothing(monkeypatch, tmp_path, capsys):
    db = tmp_path / "empty.sqlite"
    sqlite3.connect(db).close()
    monkeypatch.setattr(db_cli, "_active_target", lambda args: (None, _Target(str(db))))
    assert db_cli.main(["retire-index", "--name", "ix_sla_results_status", "--apply"]) == 0
    assert "ix_sla_results_status on sla_results: not there" in capsys.readouterr().out


def test_an_index_the_code_did_not_retire_is_refused(monkeypatch, tmp_path, capsys):
    db = _store(tmp_path)
    monkeypatch.setattr(db_cli, "_active_target", lambda args: (None, _Target(str(db))))
    assert db_cli.main(["retire-index", "--name", "ix_metric_results_status", "--apply"]) == 2
    assert "is not retired by the code" in capsys.readouterr().out


def test_check_names_a_retired_index_a_store_still_has_without_failing():
    report = index_check.compare({"ix_a": "t"}, {"ix_a": True, "ix_sla_results_status": True}, {"t"})
    assert report["retired"] == [{"index": "ix_sla_results_status", "table": "sla_results",
                                  "why": index_check.RETIRED["ix_sla_results_status"][1]}]
    assert report["missing"] == [] and report["invalid"] == []
