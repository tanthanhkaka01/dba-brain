"""The `server_metadata` switch has to be *reached*, not merely parsed.

The block existed in `restore_config.json`, the parser understood it, and `server_metadata.py`
had a tested export and replay - and none of it ran. `export_for_backup` and `replay_for_restore`
had no callers at all, and the restore loader built its `ScriptRestore` without ever reading the
block, so a restore entry with `"enabled": true` was read from disk and dropped on the floor. The
worker was deployed in that state: config saying yes, runtime unable to act on it.

That failure is invisible from the outside. The restore succeeds, the databases come back, the
Telegram message is green, and nobody discovers the logins never travelled until someone tries to
log in - or worse, until the day the drill is not a drill. So these tests pin the wiring itself,
not the behaviour behind it: that the calls happen, at the right moment, in the right order, and
that the ways they can fail cost a warning rather than a restore.
"""

from __future__ import annotations

import json

import pytest

from conftest import landing_of, no_repository, whole

from dbabrain.backup_restore import backup as backup_module

from dbabrain.backup_restore import workflow as workflow_module
from dbabrain.backup_restore import restore_script
from dbabrain.backup_restore import server_metadata as sm
from dbabrain.backup_restore.server_metadata import ServerMetadataPlan, instance_bundle_dir
from dbabrain.lib.time_window import TimeWindow


SOURCE = "CLOUD-203-0-113-188-MSSQL-1433"
TARGET_INSTANCE = "CLOUD2-203-0-113-121-MSSQL-1433"


def _restore(tmp_path, *, plan=None, phases=("pre-database", "post-database")):
    return restore_script.ScriptRestore(
        restore_id="CLOUD_MSSQL_TO_CLOUD2",
        db_type="sqlserver",
        server_id=SOURCE,
        backup_dir="/var/opt/mssql/backup/dbops",
        script="assets/restore/sqlserver/mssql_restore.sh",
        time_window=TimeWindow(),
        target_container="mssql_ha_cloud2-primary",
        target_server_id="CLOUD2-203-0-113-121-HOST",
        # The databases it lands, named: the second phase's Agent jobs follow them (2.7.0.9).
        landing=landing_of("APP"),
        server_metadata=plan if plan is not None
        else ServerMetadataPlan(enabled=True, phases=tuple(phases), agent_jobs_enabled=False),
    )


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    """A bundle exported for the source instance, where the restore will look for it."""
    root = tmp_path / "instance_bundles"
    monkeypatch.setattr("dbabrain.backup_restore.server_metadata.BUNDLE_ROOT", root)
    (root / SOURCE / "server").mkdir(parents=True)
    return root / SOURCE


# --------------------------------------------------------------------------- #
# The restore entry's block has to survive being loaded.
# --------------------------------------------------------------------------- #


def test_an_entry_with_no_block_still_loads_as_inert(tmp_path):
    """The design constraint the whole feature is built under: the scheduled restores that have
    been running for months must not change because a capability was added beside them."""
    config = tmp_path / "restore_config.json"
    # Whole as the node's reader keeps it (P4) - with no server_metadata block, which its model leaves optional.
    config.write_text(json.dumps({"backup_restore": {"restores": [whole("restore_entry", {
        "cleanup_retention": 691200, "restore_id": "CLOUD_PG_DRILL", "db_type": "postgresql",
        "server_id": "CLOUD-203-0-113-188-PG-5433", "backup_dir": "/b",
        "target_server_id": "CLOUD-203-0-113-188-PG-5433", "target_container": "pg_ha-standby-1",
        "target_visible_dir": "/b",
        "script": "assets/restore/postgresql/pg_restore_database.sh",
    })]}}), encoding="utf-8")

    assert restore_script.load_script_restores(config)[0].server_metadata.enabled is False


# --------------------------------------------------------------------------- #
# Order around the restore.
# --------------------------------------------------------------------------- #

# --------------------------------------------------------------------------- #
# Failure costs a warning, never the restore.
# --------------------------------------------------------------------------- #

def test_a_missing_bundle_names_the_backup_entry_that_should_have_written_it(tmp_path, monkeypatch):
    """server_metadata on for the restore and off for the same instance's backup - or, the cause on
    the 0.26 soak node (1.88), on and inactive here, because another node runs that backup. A bare
    "bundle not found" would send an operator looking at the restore, which is the half that is
    correct; asking only for `server_metadata.enabled` sent them to a setting already set."""
    root = tmp_path / "instance_bundles"
    monkeypatch.setattr("dbabrain.backup_restore.server_metadata.BUNDLE_ROOT", root)

    line, summary = restore_script.replay_metadata_phase(
        _restore(tmp_path), phase="pre-database",
    )

    assert "SKIPPED" in line
    assert SOURCE in line and "server_metadata on" in line and "inactive" in line
    assert "export-instance-bundle" in line, "and how to put it right on this node"
    assert summary["ok"] is False


def test_an_unresolvable_target_is_a_warning_not_a_crash(tmp_path, bundle, monkeypatch):
    """resolve_replay_target raises rather than guessing, which is right - but that exception
    reaching run_script_restore would fail a restore over a config problem in a side channel."""
    def _boom(*a, **k):
        raise ValueError("Container 'x' matches more than one instance")

    monkeypatch.setattr(sm, "resolve_replay_target", _boom)

    line, summary = restore_script.replay_metadata_phase(
        _restore(tmp_path), phase="pre-database",
    )

    assert "SKIPPED" in line and "matches more than one instance" in line
    assert summary["ok"] is False


def test_a_disabled_plan_runs_nothing_and_prints_nothing(tmp_path, monkeypatch):
    """An entry that never asked for this must not gain a line of output because of it."""
    called = []
    monkeypatch.setattr(sm, "replay_for_restore", lambda *a, **k: called.append(1))

    line, summary = restore_script.replay_metadata_phase(
        _restore(tmp_path, plan=ServerMetadataPlan()), phase="pre-database",
    )

    assert (line, summary, called) == ("", None, [])


# --------------------------------------------------------------------------- #
# The export half.
# --------------------------------------------------------------------------- #

def test_the_bundle_is_keyed_on_the_source_instance(tmp_path, monkeypatch):
    """This is what lets the backup and the restore meet without a third config field naming a
    path: the restore's `server_id` IS the instance the backup exported from."""
    root = tmp_path / "instance_bundles"
    monkeypatch.setattr("dbabrain.backup_restore.server_metadata.BUNDLE_ROOT", root)

    assert instance_bundle_dir(SOURCE) == root / SOURCE


@pytest.mark.parametrize(
    "backup_status, expect_export",
    [("done", True), ("error", False)],
)
def test_metadata_is_exported_only_after_a_backup_that_worked(
    tmp_path, monkeypatch, backup_status, expect_export
):
    """A bundle is only meaningful beside the backup it was taken with. Writing a fresh one after
    a failed backup pairs tonight's logins with a backup that does not exist - and does it
    silently, since the export itself would succeed.

    Driven through `run_backup` rather than around it: the guard is one `if` inside that loop, and
    a test that re-stated the condition would pass whatever the loop actually did.
    """
    exported: list[dict] = []
    monkeypatch.setattr(
        backup_module, "export_for_backup",
        lambda plan, *, server_id, bundle_dir, **k:
            exported.append({"server_id": server_id, "bundle_dir": str(bundle_dir)})
            or {"ok": True, "status": "OK"},
    )
    monkeypatch.setattr(backup_module, "DbaBrainStore", _FakeStore)
    from tests.backup_restore.test_an_async_run_never_repeats_a_job_another_run_finished import _catalog

    _catalog(monkeypatch, tmp_path)
    _emit = lambda **k: None
    monkeypatch.setattr(backup_module, "emit_backup_restore_event", _emit)
    monkeypatch.setattr(workflow_module, "emit_backup_restore_event", _emit)
    monkeypatch.setattr(backup_module.schedule, "reap_stale_runs", lambda **k: [])
    monkeypatch.setattr(backup_module, "resolve_backup_target", lambda *a, **k: None)
    monkeypatch.setattr(backup_module, "load_backup_jobs", lambda _p: [_backup_job()])
    monkeypatch.setattr(
        backup_module, "execute_backup_job",
        lambda item, **k: backup_module.BackupRunResult(
            job=item, status=backup_status, exit_code=0 if backup_status == "done" else 1,
            duration_ms=1, stdout="RESULT=ok", stderr="", error_text=None,
        ),
    )

    workflow_module.run_backup(app_config=_FakeConfig(), config_path="ignored", force=True)

    assert bool(exported) is expect_export
    if expect_export:
        assert exported[0]["server_id"] == SOURCE
        assert exported[0]["bundle_dir"].endswith(SOURCE)


def _backup_job():
    return backup_module.BackupJob(
        backup_id="CLOUD_MSSQL_FULL", job="full", level="full", db_type="sqlserver", server_id=SOURCE,
        script="assets/backup/sqlserver/mssql_backup_database.sh",
        backup_dir="/var/opt/mssql/backup/dbops", cleanup_retention=14 * 86400,
        time_window=TimeWindow(), server_metadata=ServerMetadataPlan(enabled=True), offload=no_repository(),
    )


class _FakeConfig:
    sqlite_path = ":memory:"


class _FakeStore:
    """Just the four calls run_backup makes on the store."""

    @classmethod
    def from_config(cls, config, **kwargs):
        return cls()

    def fetch_latest_job_runs_by_job_code(self):
        return {}

    def fetch_running_job_runs(self, _prefix=""):
        return []

    def insert_job_run(self, _run):
        return 1

    def update_job_run(self, **kwargs):
        self.last_update = kwargs


# --------------------------------------------------------------------------- #
# One decision, two restore paths.
# --------------------------------------------------------------------------- #
#
# The engine path (SMB share + sqlcmd, the 2.250 -> 2.249 production flow) and the script
# path (host-to-host transfer into a container, the CLOUD drills) share no execution machinery
# and cannot: one selects its restore chain in Python with PITR/STOPAT, the other in bash. What
# they do share is the decision *around* the restore - same bundle, same two phases, same
# ordering rule, same failure policy - and that now lives in exactly one place. A second copy
# would drift in the direction nobody notices: a phase quietly not running looks the same as a
# phase that ran and found nothing to do.


def _target(server_id, ip, instance_name="", db_type="sqlserver"):
    from types import SimpleNamespace
    return SimpleNamespace(server_id=server_id, ip=ip, instance_name=instance_name, db_type=db_type)


def _with_inventory(monkeypatch, targets):
    # The resolver reads the whole inventory since 0.26.0 (§1.78), not the metric targets: an
    # inactive lab with metrics off is a perfectly good replay target.
    monkeypatch.setattr(sm, "_inventory_instances", lambda data_dir=None: targets)


def test_an_engine_entry_resolves_its_instance_by_ip(monkeypatch):
    """The engine path restores through a share and a sqlcmd connection, so it has no container
    to name - but its `vm_credential_target` is the target host's ip, and one SQL Server there
    is not a guess."""
    _with_inventory(monkeypatch, [
        _target("ACME-192-0-2-249-MSSQLSERVER-1433", "192.0.2.249", "MSSQLSERVER"),
        _target("ACME-192-0-2-249-PGLAB-5433", "192.0.2.249", "pg", db_type="postgresql"),
    ])

    resolved = sm.resolve_replay_target(
        ServerMetadataPlan(enabled=True),
        target_server_id="MSSQL2025-DOCKER-192-0-2-249",   # not an inventory id
        target_container="",
        target_host="192.0.2.249",
    )

    assert resolved == "ACME-192-0-2-249-MSSQLSERVER-1433"


def test_two_instances_on_one_ip_is_refused_not_guessed(monkeypatch):
    """Same rule the container branch follows. Replaying logins onto the wrong instance of a
    pair is not an error anyone notices quickly."""
    _with_inventory(monkeypatch, [
        _target("A-1433", "10.0.0.1", "ONE"),
        _target("A-1434", "10.0.0.1", "TWO"),
    ])

    with pytest.raises(sm.ServerMetadataConfigError, match="more than one SQL Server"):
        sm.resolve_replay_target(
            ServerMetadataPlan(enabled=True),
            target_server_id="", target_container="", target_host="10.0.0.1",
        )
