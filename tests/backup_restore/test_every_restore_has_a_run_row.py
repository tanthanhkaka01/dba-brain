"""Every restore has a run row, on every path, moved through its phases (0.34.0, 1.214).

Why it matters: until 1.214 a ``restore_runs`` row was written only by the copy gate. A restore that
copies nothing - in place, the target reading the source's own folder - left no row at all. A row
that did exist stopped at ``verified``: it never said the restore ran, nor how many databases then
opened, nor which scheduler run it belonged to. "Every backup and restore run saved into the db"
(the operator, 2026-10-29) means every run, said to its end.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import restore_by_id, restore_script
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.lib import integrity as I

# Its restore targets are lab machines the tests do not list in an inventory; a target whose
# environment nothing states is refused since 0.39.0 (D-39.6) - see tests/conftest.py.
pytestmark = pytest.mark.usefixtures("restore_targets_are_lab")


@pytest.fixture
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    phases: dict[int, list[str]] = {}
    real = store.set_restore_run

    def recording(run_id, **values):
        if "phase" in values:
            phases.setdefault(int(run_id), []).append(values["phase"])
        return real(run_id, **values)

    store.set_restore_run = recording
    store.phases = phases
    return store


def _row(catalog, run_id):
    with catalog.connect() as conn:
        return dict(conn.execute("SELECT * FROM restore_runs WHERE restore_run_id = ?", (run_id,)).fetchone())


# --------------------------------------------------------------------------- #
# The script-driven path (PostgreSQL, Oracle, container SQL Server)
# --------------------------------------------------------------------------- #
PLAN = [{"op": "restore-full", "request": {"db_type": "postgresql", "backup_path": "/b/A/base/20261029T0000Z_FULL"}},
        {"op": "verify-restore", "request": {"db_type": "postgresql"}}]


def _script(monkeypatch, catalog, *, remote, checked=2, failed=0):
    from dbabrain.lib.time_window import TimeWindow

    job = restore_script.ScriptRestore(
        restore_id="PG_DRILL", db_type="postgresql", server_id="LAB-A", backup_dir="/backup",
        script="restore.sh", time_window=TimeWindow(), target_server_id="LAB-B" if remote else "LAB-A",
        target_container="pg_lab_b", target_backup_dir="/b/B", source_backup_host_dir="/b/A",
        integrity=I.RestoreIntegrity(), action="restore")
    monkeypatch.setattr(restore_script, "load_script_restores", lambda _p=None: [job])
    monkeypatch.setattr(restore_by_id, "_host_block", lambda j, **_: {"host": "h"})
    monkeypatch.setattr(restore_by_id, "assert_target_is_not_source", lambda *a, **k: None)
    monkeypatch.setitem(restore_by_id._PLANNERS, "postgresql", lambda *a, **k: [dict(s) for s in PLAN])
    monkeypatch.setattr(restore_by_id, "metadata", lambda *a, **k: {"ok": True, "status": "OFF", "reason": "off"})
    monkeypatch.setattr("dbabrain.backup_restore.backup.resolve_ssh_target", lambda *a, **k: SimpleNamespace(host="h"))
    monkeypatch.setattr(restore_by_id, "_execute", lambda op, request: (
        {"ok": not failed, "checked": checked, "failed": failed} if op == "verify-restore" else {"ok": True}))
    monkeypatch.setattr(restore_script, "prune_staged_backups",
                        lambda *a, **k: {"ran": True, "pruned": 0, "retention_seconds": 0})

    def transfer(job, **kwargs):
        # The copy goes into the run step 0 opened (2.5.0, 2.2.0.5) - the gate moves it on to `verified`.
        run_id = kwargs["restore_run_id"]
        catalog.set_restore_run(run_id, phase="verified")
        return {"copied": 1, "skipped": 0, "bytes_copied": 1, "include": [], "restore_run_id": run_id}

    monkeypatch.setattr(restore_script, "transfer_backup_to_target", transfer)
    return restore_by_id.restore_by_id({"restore_id": "PG_DRILL", "point_in_time": "2026-10-29 08:00:00 +07:00"},
                                       catalog=catalog, job_run_id=99)


def test_a_restore_that_copies_nothing_still_has_its_row(monkeypatch, catalog):
    """In place: nothing travels, no gate - and until 1.214, no row either."""
    _script(monkeypatch, catalog, remote=False)

    row = _row(catalog, 1)
    assert (row["action"], row["source_server_id"], row["target_server_id"]) == ("restore", "LAB-A", "LAB-A")
    assert catalog.phases[1] == ["restoring", "verifying_db", "done"]
    assert (row["databases_ok"], row["databases_failed"], row["job_run_id"]) == (2, 0, 99)
    # The moment in UTC (1.385), in the store's one form since 2.0.0 (1.504).
    assert row["point_in_time"] == "2026-10-29T01:00:00Z" and row["latest"] == 0
    with catalog.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM restore_run_files").fetchone()[0] == 0, "nothing was copied"


def test_a_copied_restores_row_carries_on_from_its_copy_to_done(monkeypatch, catalog):
    _script(monkeypatch, catalog, remote=True)

    row = _row(catalog, 1)
    # Step 1 moves it past its plan into the copy, which the gate proves.
    assert catalog.phases[1] == ["copying", "verified", "restoring", "verifying_db", "done"]
    assert (row["target_server_id"], row["job_run_id"], row["databases_ok"]) == ("LAB-B", 99, 2)


def test_a_failed_check_is_counted_on_the_row_before_it_fails_the_run(monkeypatch, catalog):
    with pytest.raises(restore_by_id.RestoreByIdError, match="verification failed"):
        _script(monkeypatch, catalog, remote=True, checked=2, failed=1)

    row = _row(catalog, 1)
    assert (row["phase"], row["databases_ok"], row["databases_failed"]) == ("error", 1, 1)


def test_a_record_that_cannot_be_written_never_fails_the_restore():
    from dbabrain.backup_restore.copy_gate import record_run

    class Broken:
        def set_restore_run(self, *_a, **_k):
            raise OSError("the store is down")

    record_run(Broken(), 7, phase="restoring")      # says nothing, raises nothing
    record_run(None, 7, phase="restoring")
    record_run(Broken(), None, phase="restoring")
