"""Restore entries are scheduled exactly like backup jobs, and workflow runs backup first."""
from datetime import datetime, timedelta, timezone

import pytest

from conftest import whole

from dbabrain.backup_restore import schedule, workflow
from dbabrain.lib.time_window import TimeWindow


class _Row(dict):
    """Stands in for the sqlite3.Row returned by fetch_latest_job_runs_by_job_code."""


def _run_row(*, status, minutes_ago):
    started = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return _Row(status=status, started_at=started.strftime("%Y-%m-%dT%H:%M:%SZ"))


def test_backup_and_restore_share_one_due_rule():
    """The point of schedule.is_due: both halves answer 'should this run' identically."""
    window = TimeWindow(repeat_interval=900, timeout=1800)
    latest = {"x": _run_row(status="DONE", minutes_ago=5)}

    assert schedule.is_due(job_code="x", time_window=window, latest_runs=latest) is False
    assert schedule.is_due(job_code="unseen", time_window=window, latest_runs=latest) is True


def test_job_code_namespaces_do_not_collide():
    assert schedule.backup_job_code("A", "database") != schedule.restore_job_code("A")
    assert schedule.restore_job_code("A").startswith(schedule.RESTORE_JOB_PREFIX)
    assert schedule.backup_job_code("A", "database").startswith(schedule.BACKUP_JOB_PREFIX)


def _stub_the_passes(monkeypatch, failed=None):
    """Each pass of a workflow replaced by a mark in the order it ran; returns that order.

    Three since 0.34.0 (1.240): the backups, the restores, and the repository copy - which opens a
    store from the config, so a test that leaves it in runs against an estate it does not have."""

    failed = failed or {}
    order: list[str] = []

    def a_pass(name):
        return lambda **_: order.append(name) or {"failed": failed.get(name, 0)}

    monkeypatch.setattr(workflow, "run_backup", a_pass("backup"))
    monkeypatch.setattr(workflow, "run_scheduled_restores", a_pass("restore"))
    # The offload pass is the workflow's own since 0.40.0 (1.374): it says the steps.
    monkeypatch.setattr(workflow, "run_offloads", a_pass("offload"))
    return order


def test_workflow_runs_backup_before_restore(monkeypatch):
    """A restore drill validates the backups, so the set it validates must be the fresh one. The
    repository copy is last: a long copy never delays a restore that is due in the same pass."""
    order = _stub_the_passes(monkeypatch)

    result = workflow.run_workflow(app_config=object(), config_path="c.json")

    assert order == ["backup", "restore", "offload"]
    assert result["failed"] == 0


@pytest.mark.parametrize("failing", ["backup", "restore", "offload"])
def test_workflow_reports_failure_from_any_of_its_passes(monkeypatch, failing):
    _stub_the_passes(monkeypatch, failed={failing: 2})

    assert workflow.run_workflow(app_config=object(), config_path="c.json")["failed"] == 2


def test_workflow_adds_up_the_failures_of_all_its_passes(monkeypatch):
    _stub_the_passes(monkeypatch, failed={"backup": 1, "restore": 2, "offload": 4})

    assert workflow.run_workflow(app_config=object(), config_path="c.json")["failed"] == 7


@pytest.mark.parametrize("skip,expected", [
    # The repository copy is the backup half's last step: skipped with it, and on its own word.
    ({"skip_backup": True}, ["restore"]),
    ({"skip_restore": True}, ["backup", "offload"]),
    ({"skip_offload": True}, ["backup", "restore"]),
])
def test_workflow_halves_can_be_skipped(monkeypatch, skip, expected):
    order = _stub_the_passes(monkeypatch)

    result = workflow.run_workflow(app_config=object(), config_path="c.json", **skip)

    assert order == expected
    assert [name for name in ("backup", "restore", "offload") if result[name] is not None] == expected, \
        "a pass that did not run answers nothing"


# ---------------------------------------------------------------------------
# Script-driven restores (Oracle / PostgreSQL)
# ---------------------------------------------------------------------------

def _script_config(tmp_path, **over):
    import json
    entry = {
        "cleanup_retention": 691200, "restore_id": "ORA_DRILL", "active": True, "db_type": "oracle",
        "server_id": "SRC", "target_server_id": "SRC", "target_container": "target_c",
        "target_visible_dir": "/backup/dbops",
        "backup_dir": "/backup/dbops", "script": "assets/restore/oracle/oracle_rman_restore.sh",
        "time_window": {"repeat_interval": 72000, "timeout": 7200},
    }
    entry.update(over)
    path = tmp_path / "restore_config.json"
    path.write_text(json.dumps({"backup_restore": {"restores": [whole("restore_entry", entry)]}}), encoding="utf-8")
    return path


def test_script_restores_are_loaded_from_the_same_restores_list(tmp_path):
    from dbabrain.backup_restore.restore_script import load_script_restores

    jobs = load_script_restores(_script_config(tmp_path))

    assert [j.restore_id for j in jobs] == ["ORA_DRILL"]
    assert jobs[0].db_type == "oracle"
    # It shares the restore job-code namespace, so one due check covers both kinds.
    assert jobs[0].job_code == schedule.restore_job_code("ORA_DRILL")


# ---------------------------------------------------------------------------
# Restoring onto another machine
# ---------------------------------------------------------------------------

def test_a_remote_target_requires_somewhere_to_put_the_backup(tmp_path):
    """It cannot be shared through a mount any more, so the transfer needs a destination."""
    from dbabrain.backup_restore.restore_script import load_script_restores

    cfg = _script_config(tmp_path, target_container="", target_server_id="VM1")
    with pytest.raises(ValueError, match="target_backup_dir"):
        load_script_restores(cfg, strict=True)


def test_an_entry_must_name_a_target_at_all(tmp_path):
    from dbabrain.backup_restore.restore_script import load_script_restores

    # None, not "": a blank one the entry's model already refuses (P4); null is "no target named".
    cfg = _script_config(tmp_path, target_container="", target_server_id=None)
    with pytest.raises(ValueError, match="requires target_server_id"):
        load_script_restores(cfg, strict=True)


def test_a_container_alone_no_longer_means_the_source_machine(tmp_path):
    """Owner decision 2026-10-01 (review 0.25.0, B4.5 / G2.1): the target is named, never assumed."""
    from dbabrain.backup_restore.restore_script import load_script_restores

    cfg = _script_config(tmp_path, target_container="target_c", target_server_id=None)
    with pytest.raises(ValueError, match="requires target_server_id"):
        load_script_restores(cfg, strict=True)


@pytest.mark.parametrize("missing, message", [
    ({"target_container": ""}, "requires target_container"),
    ({"target_visible_dir": ""}, "requires target_visible_dir"),
    # The engine left blank: since P4 the entry's model refuses it before the loader reads it.
    ({"db_type": ""}, "it breaks restore_entry: db_type: Value error, must not be empty"),
])
def test_an_in_place_entry_states_every_target_field(tmp_path, missing, message):
    from dbabrain.backup_restore.restore_script import load_script_restores

    with pytest.raises(ValueError, match=message):
        load_script_restores(_script_config(tmp_path, **missing), strict=True)


def test_an_in_place_sql_server_entry_states_the_target_port(tmp_path):
    """Without it the restore connected to the source's own port: production restored over itself."""
    from dbabrain.backup_restore.restore_script import load_script_restores

    # The login stated, as every SQL Server entry must (rules R50): the port is what is tested.
    with pytest.raises(ValueError, match="env.MSSQL_PORT"):
        load_script_restores(_script_config(tmp_path, db_type="sqlserver", env={"MSSQL_USER": "sa"}), strict=True)
    job = load_script_restores(_script_config(tmp_path, db_type="sqlserver",
                                              env={"MSSQL_PORT": "11433", "MSSQL_USER": "sa"}))[0]
    assert job.env["MSSQL_PORT"] == "11433"


def test_remote_and_native_modes_are_derived_from_the_entry(tmp_path):
    from dbabrain.backup_restore.restore_script import load_script_restores

    remote = load_script_restores(_script_config(
        tmp_path, target_container="", target_server_id="VM1", target_backup_dir="/opt/db_ops/stage",
        source_backup_host_dir="/host/backup",
    ))[0]
    assert remote.is_remote and not remote.target_container

    in_place = load_script_restores(_script_config(tmp_path))[0]
    assert not in_place.is_remote and in_place.target_container == "target_c"

    # A container ON another machine is remote but still driven through docker.
    remote_docker = load_script_restores(_script_config(
        tmp_path, target_server_id="VM1", target_backup_dir="/opt/db_ops/stage",
        source_backup_host_dir="/host/backup",
    ))[0]
    assert remote_docker.is_remote and remote_docker.target_container == "target_c"


# --------------------------------------------------------------------------- #
# A long restore must not be silent between its start and its end
# --------------------------------------------------------------------------- #
def test_a_remote_restore_requires_the_source_host_path(tmp_path):
    """backup_dir is a container path; SFTP reads the host, so the two cannot be the same field."""
    from dbabrain.backup_restore.restore_script import load_script_restores

    cfg = _script_config(tmp_path, target_server_id="VM1", target_backup_dir="/backup")
    with pytest.raises(ValueError, match="source_backup_host_dir"):
        load_script_restores(cfg, strict=True)


def test_the_transfer_recreates_empty_directories(monkeypatch):
    """A PostgreSQL backup needs its empty dirs (pg_tblspc, pg_replslot). Copying only files
    yields a directory that looks complete and that pg_combinebackup refuses. ``copy-files`` moves
    files and nothing else, so the folders are the staging step's to make (0.38.0)."""
    import stat as stat_mod
    from dbabrain.common import backup_copy as transfer

    class _Attr:
        def __init__(self, name, is_dir, size=0):
            self.filename = name
            self.st_mode = (stat_mod.S_IFDIR if is_dir else stat_mod.S_IFREG) | 0o700
            self.st_size = size

    made = []

    class _Probe:
        def write(self, _data): pass
        def __enter__(self): return self
        def __exit__(self, *_a): return False

    class _Sftp:
        def __init__(self, listing): self.listing = listing
        def listdir_attr(self, path): return self.listing.get(path, [])
        def stat(self, path):
            if path not in made and path not in self.listing:
                raise IOError("missing")
        def mkdir(self, path): made.append(path)
        def open(self, path, *a, **k):
            # The writability probe and the marker are expected; any other write is a file copied,
            # which the staging step never does.
            if path.endswith((".dbabrain_write_probe", ".dbabrain-staging")):
                return _Probe()
            raise AssertionError("the staging step writes no backup file")
        def remove(self, path): pass
        def close(self): pass

    source = _Sftp({"/src": [_Attr("pg_tblspc", True)], "/src/pg_tblspc": []})
    target = _Sftp({})
    monkeypatch.setattr(source, "open", lambda *a, **k: None, raising=False)

    class _Client:
        def __init__(self, sftp): self._sftp = sftp
        def sftp(self): return self._sftp

    result = transfer.prepare_staging(
        source_session=_Client(source), source_dir="/src",
        target_session=_Client(target), target_dir="/dst",
    )

    assert result.pending == [], "an empty folder is no file to travel"
    assert any(p.endswith("/dst/pg_tblspc") for p in made), f"empty dir not recreated: {made}"


def test_a_failure_before_the_entries_resolve_reports_the_real_error(tmp_path, capsys):
    """The notify object is read on the failure path, so leaving it unbound until the entries
    resolve turned every early failure — an unknown restore_id, a bad config — into an
    UnboundLocalError that hid the actual cause."""
    from dbabrain.backup_restore import cli

    rc = cli.main(["restore-workflow", "NO_SUCH_RESTORE_ID", "--config", str(tmp_path / "missing.json")])

    assert rc == 1
    err = capsys.readouterr().err
    assert "UnboundLocalError" not in err


# ---------------------------------------------------------------------------
# Every cross-machine restore stages into a directory of its own (review 0.25.0, B4.7)
# ---------------------------------------------------------------------------

def _two_remote_entries(tmp_path, first_dir, second_dir, second_target="VM1"):
    import json
    common = {"cleanup_retention": 86400, "active": True, "db_type": "postgresql",
              "server_id": "SRC", "target_container": "pg", "backup_dir": "/backup/pg",
              "source_backup_host_dir": "/host/backup/pg", "script": "x.sh",
              "time_window": {"repeat_interval": 72000, "timeout": 7200}}
    entries = [{**common, "restore_id": "A", "target_server_id": "VM1", "target_backup_dir": first_dir},
               {**common, "restore_id": "B", "target_server_id": second_target,
                "target_backup_dir": second_dir}]
    path = tmp_path / "restore_config.json"
    path.write_text(json.dumps({"backup_restore": {"restores": [whole("restore_entry", entry) for entry in entries]}}),
                    encoding="utf-8")
    return path


@pytest.mark.parametrize("second", ["/opt/db_ops/stage/a", "/opt/db_ops/stage/a/b", "/opt/db_ops/stage"])
def test_two_restores_cannot_share_or_nest_a_staging_dir_on_one_target(tmp_path, second):
    from dbabrain.backup_restore.restore_script import load_script_restores

    with pytest.raises(ValueError, match="Give every restore its own target_backup_dir"):
        load_script_restores(_two_remote_entries(tmp_path, "/opt/db_ops/stage/a", second), strict=True)


def test_the_same_dir_on_two_different_targets_is_fine(tmp_path):
    from dbabrain.backup_restore.restore_script import load_script_restores

    jobs = load_script_restores(_two_remote_entries(
        tmp_path, "/opt/db_ops/stage/a", "/opt/db_ops/stage/a", second_target="VM2"))
    assert [j.restore_id for j in jobs] == ["A", "B"]


@pytest.mark.parametrize("shallow", ["/", "/data", "/opt/db_ops"])
def test_a_shallow_staging_dir_is_refused(tmp_path, shallow):
    from dbabrain.backup_restore.restore_script import load_script_restores

    with pytest.raises(ValueError, match="too shallow"):
        load_script_restores(_two_remote_entries(tmp_path, shallow, "/opt/db_ops/stage/b"), strict=True)
