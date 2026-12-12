"""A restore, copy or offload run whose process ended is closed; one whose process lives is never touched.

The daemon's start-up closes ``job_runs`` and the SQL-task reaper ``sql_runs``, but nothing closed the
catalog's own row: on 2026-12-05 ``restore_runs`` held 14 offloads left ``copying`` by containers a
deploy had replaced (2026-11-14 to 2026-12-03). The backup page showed them in flight for weeks and the
deploy's wait-until-quiet never saw the worker quiet.

The operator, 2026-12-04 (1.506): *it is cleaned only once the process is dead - a process still alive
and running (not past its time) is not cleaned.* So the proof is the process, never the clock: a run of
this host whose pid is gone, or of a host name this node no longer has. Another node's run and a row
with nothing to check are left alone - a missing identity is not evidence.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import schedule
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.lib import run_claim

NODE = "1384ca5650774c68ae637ae4b6b9b457"


# --------------------------------------------------------------------------- the rule
def _verdict(**over):
    values = dict(host="worker-new", pid=41, node=NODE, started="100", this_host="worker-new",
                  this_node=NODE, pid_alive=True, started_now="100")
    values.update(over)
    return run_claim.ended_verdict(**values)


def test_a_live_run_of_this_host_is_left_whatever_its_age():
    assert not _verdict().reap


def test_a_run_of_this_host_whose_pid_is_gone_is_closed():
    verdict = _verdict(pid_alive=False, started_now=None)
    assert verdict.reap and "pid 41 is gone on worker-new" in verdict.reason


def test_a_pid_held_by_a_later_process_is_not_the_run():
    assert _verdict(started_now="999").reap


def test_a_run_of_a_container_this_node_no_longer_has_is_closed():
    verdict = _verdict(host="worker-old", pid_alive=None, started_now=None)
    assert verdict.reap and "process ended with container worker-old" in verdict.reason


def test_an_old_row_with_no_node_is_closed_only_when_the_job_runs_claims_prove_the_host_was_this_nodes():
    old = dict(host="worker-old", pid=None, node="", started="", pid_alive=None, started_now=None)
    assert not _verdict(**old).reap
    assert _verdict(**old, host_was_this_nodes=True).reap


@pytest.mark.parametrize("over", [
    {"host": "the-master", "node": "another-node", "pid_alive": None},     # another node's run
    {"host": "the-master", "node": "", "pid_alive": None},                 # no identity to read
    {"host": "worker-new", "pid": None, "pid_alive": None},                # this host, nothing to check
    {"host": "worker-old", "this_node": "", "pid_alive": None},            # this process has no identity
])
def test_what_cannot_be_proven_ended_is_left(over):
    assert not _verdict(**over).reap


# --------------------------------------------------------------------------- the sweep
@pytest.fixture()
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    return store


_STARTS = iter(range(10, 60))


def _run(catalog, **over):
    values = dict(started_at=f"2026-12-03T00:00:{next(_STARTS)}Z", action="offload", restore_id="ACME_PG_WAL", source_server_id="S", target_server_id="R",
                  copy_max_retry=3, phase="copying", node_host="worker-new", point_in_time="2026-12-03T00:00:00Z")
    values.update(over)
    run = catalog.start_restore_run(**values)
    catalog.add_run_file(restore_run_id=run, source_server_id="S", target_server_id="R", file_name=f"f{run}",
                         file_type="WAL", source_path=f"/s/f{run}", target_path=f"/r/f{run}",
                         checksum_source_before_copy="a" * 64, copy_max_retry=3)
    return run


def test_a_run_records_the_process_that_owns_it(catalog, monkeypatch):
    monkeypatch.setenv("DBABRAIN_NODE_IDENTITY", NODE)
    run = _run(catalog)
    [row] = catalog.open_restore_runs()
    assert row["restore_run_id"] == run and row["claim_pid"] == os.getpid() and row["claim_node"] == NODE


def test_the_sweep_closes_the_ended_and_leaves_the_living(catalog):
    replaced = _run(catalog, node_host="worker-old", claim_pid=7, claim_node=NODE)
    legacy = _run(catalog, node_host="worker-older", claim_pid=8, claim_node="")
    master = _run(catalog, node_host="the-master", claim_pid=9, claim_node="master-node")
    alive = _run(catalog, claim_pid=os.getpid(), claim_node=NODE)
    asked = []
    store = SimpleNamespace(hosts_claimed_by_node=lambda node, hosts: asked.append((node, set(hosts))) or {"worker-older"})

    closed = schedule.close_ended_restore_runs(catalog=catalog, store=store, this_host="worker-new", this_node=NODE)

    assert sorted(item["restore_run_id"] for item in closed) == [replaced, legacy]
    assert asked == [(NODE, {"worker-older"})], "only a row with no node of its own is looked up"
    still_open = {row["restore_run_id"] for row in catalog.open_restore_runs()}
    assert still_open == {master, alive}
    files = {row["restore_run_id"]: row for run in (replaced, alive) for row in catalog.run_files(run)}
    assert files[replaced]["verdict"] == "interrupted" and files[replaced]["copy_ended_at"]
    assert files[alive]["verdict"] == "copying"
    with catalog.connect() as conn:
        row = conn.execute("SELECT phase, ended_at, error_text FROM restore_runs WHERE restore_run_id = ?",
                           (replaced,)).fetchone()
    assert row["phase"] == "error" and row["ended_at"] and "container worker-old" in row["error_text"]


def test_a_run_that_finished_meanwhile_keeps_its_own_end(catalog):
    run = _run(catalog, node_host="worker-old", claim_pid=7, claim_node=NODE)
    catalog.set_restore_run(run, phase="done", ended_at="2026-12-05T01:00:00Z")
    assert catalog.close_ended_restore_run(run, error_text="x") == {"closed": False, "files": 0, "files_error": ""}
