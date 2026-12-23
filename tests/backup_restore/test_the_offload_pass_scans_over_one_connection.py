"""The offload pass reads its entries over one connection to the store, and holds none while it copies.

Most passes find nothing to do in any entry, and each entry is six reads: over a connection each, that was most of the
connections the store was given all day (2026-12-23). The copy an entry does need can take hours, so the connection is
closed before it starts, and what the entries after it need is read when their turn comes - not before the copy.
"""

from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import backup_flow, backup_recover, workflow
from dbabrain.backup_restore import offload as O
from dbabrain.db import backend


def _entry(name):
    return SimpleNamespace(backup_id=name, server_id="SRV-A", timeout_seconds=600, jobs=(),
                           first=SimpleNamespace(notify=None))


def _plan(*rows):
    return O.OffloadPlan(rows=list(rows), releasable=[], expirable=[], encryptable=[], per_pass=10)


@pytest.fixture()
def one_pass(monkeypatch):
    """Runs a pass over ``plans`` ({backup_id: its plan}); answers what happened, in order, each with its stretch."""
    seen = []
    stretch = backend._KEPT.get

    def run(plans, waiting=None, **options):
        seen.clear()
        planned = {name: iter(plan if isinstance(plan, list) else [plan]) for name, plan in plans.items()}
        monkeypatch.setattr(O, "entries_to_offload", lambda _path: [_entry(name) for name in plans])
        monkeypatch.setattr("dbabrain.db.store.DbaBrainStore.from_config", classmethod(lambda cls, _c: object()))
        monkeypatch.setattr("dbabrain.db.backup_catalog.BackupCatalogStore.from_config", classmethod(
            lambda cls, _c: SimpleNamespace(backup_run=lambda run_id: {"backup_run_id": run_id})))
        monkeypatch.setattr("dbabrain.db.lockdown_store.lockdown_on", lambda _c: False)
        monkeypatch.setattr("dbabrain.backup_restore.schedule.reap_stale_runs", lambda **_k: [])
        monkeypatch.setattr("dbabrain.backup_restore.schedule.close_ended_restore_runs", lambda **_k: [])
        monkeypatch.setattr(O, "backup_runs_still_running", lambda _s: set())
        monkeypatch.setattr(O, "backup_jobs_running", lambda _s: set())
        monkeypatch.setattr(O, "process_codes", lambda _e: ("x",))
        monkeypatch.setattr(O, "release_refresher", lambda *_a, **_k: None)
        monkeypatch.setattr(O, "by_backup_run", lambda rows: [(1, rows)] if rows else [])
        monkeypatch.setattr(backup_flow, "close_orphans", lambda *_a, **_k: seen.append(("orphans", _a[2], id(stretch()))))
        monkeypatch.setattr(O, "plan_entry", lambda entry, **_k: (
            seen.append(("read", entry.backup_id, stretch())), next(planned[entry.backup_id]))[1])
        monkeypatch.setattr(backup_recover, "open_repository_steps",
                            lambda _c, entry, **_k: list((waiting or {}).get(entry.backup_id, [])))
        monkeypatch.setattr(workflow, "_recover_in_a_pass", lambda entry, *_a, **_k: seen.append(
            ("recover", entry.backup_id, stretch())))
        monkeypatch.setattr(workflow, "_steps_of_offload", lambda *_a, **_k: None)
        monkeypatch.setattr(workflow, "_offload", lambda entry, **k: (
            seen.append(("copy", entry.backup_id, stretch())), {"backup_id": entry.backup_id, "status": "done"})[1])
        answer = workflow.run_offloads(app_config=None, config_path="x", **options)
        return answer, [item for item in seen if item[0] != "orphans"]

    run.seen = seen
    return run


def test_entries_with_nothing_to_do_are_read_in_one_stretch_and_nothing_is_done(one_pass):
    answer, happened = one_pass({"A": _plan(), "B": _plan(), "C": _plan()})

    assert [(what, name) for what, name, _ in happened] == [("read", "A"), ("read", "B"), ("read", "C")]
    assert happened[0][2] is not None and happened[0][2] is happened[1][2] is happened[2][2]
    assert answer["jobs"] == [] and answer["entries"] == 3


def test_no_connection_is_kept_while_an_entry_is_copied_and_the_rest_is_read_after_it(one_pass):
    answer, happened = one_pass({"A": _plan(), "B": _plan({"backup_run_id": 1}), "C": _plan(),
                                 "D": _plan({"backup_run_id": 2})})

    assert [(what, name) for what, name, _ in happened] == [
        ("read", "A"), ("read", "B"), ("copy", "B"), ("read", "C"), ("read", "D"), ("copy", "D")]
    assert [kept for what, _name, kept in happened if what == "copy"] == [None, None]
    assert [job["backup_id"] for job in answer["jobs"]] == ["B", "D"]


def test_an_entry_with_only_a_run_to_carry_on_is_carried_on_outside_the_stretch(one_pass):
    answer, happened = one_pass({"A": [_plan(), _plan()], "B": _plan()}, waiting={"A": [{"backup_run_id": 7}]})

    assert [(what, name) for what, name, _ in happened] == [
        ("read", "A"), ("recover", "A"), ("read", "A"), ("read", "B")], "read again after it, as its copies may be due now"
    assert happened[1][2] is None and answer["jobs"] == []


def test_a_dry_run_closes_no_step_and_copies_nothing(one_pass):
    answer, happened = one_pass({"A": _plan({"backup_run_id": 1}), "B": _plan()}, dry_run=True)

    assert not [item for item in one_pass.seen if item[0] == "orphans"]
    assert [what for what, _name, _kept in happened] == ["read", "read"]
    assert [(job["backup_id"], job["status"], job["to_copy"]) for job in answer["jobs"]] == [("A", "dry-run", 1)]


def test_an_entry_that_cannot_be_planned_leaves_no_connection_kept(one_pass, monkeypatch):
    monkeypatch.setattr(O, "plan_entry", None)
    with pytest.raises(StopIteration):
        one_pass({"A": []})
    assert backend._KEPT.get() is None
