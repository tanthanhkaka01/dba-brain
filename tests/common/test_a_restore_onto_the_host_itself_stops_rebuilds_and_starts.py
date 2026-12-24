"""A PostgreSQL or Oracle restore onto the engine running on the host itself - no container (2.2.0, 1.592).

The operator, 2026-12-14: *Oracle and PostgreSQL must restore OS native, Docker and to a point in time*. Until then
the PostgreSQL step on a host only rebuilt and swapped: it replaced the data directory of a cluster that was still
running, wrote the recovery configuration in a later step - after the start, the fault the container path had fixed
on 2026-09-24, so no WAL was replayed - and started nothing. And an SSH command's shell reads no profile, so on a
host Oracle's ``sqlplus`` / ``rman`` were not found unless the request stated the home. Now the PostgreSQL cluster
is stopped, rebuilt with its recovery configuration and the entry's port, started, and waited for; the Oracle steps
run with ``ORACLE_HOME`` / ``ORACLE_SID`` exported first.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from conftest import target_instance

from dbabrain.common.restorestep import RestoreStepError
from dbabrain.common.restorestep import oracle as ora
from dbabrain.common.restorestep import postgresql as pg

HOST = {"runtime": "linux", "host": "h", "username": "postgres", "password": "x"}


@pytest.fixture
def native(monkeypatch):
    calls: list[str] = []

    def fake_run(host, command, **kw):
        calls.append(command)
        if "DBABRAIN_HOLDS_DONE" in command:
            return {"exit_code": 0, "stdout": "STATE=empty\nDBABRAIN_HOLDS_DONE\n", "stderr": ""}
        if "pg_is_in_recovery" in command:
            return {"exit_code": 0, "stdout": "{\"in_recovery\" : false, \"replay_paused\" : false, \"databases\" : 4}\n", "stderr": ""}
        return {"exit_code": 0, "stdout": "", "stderr": ""}

    monkeypatch.setattr(pg, "run", fake_run)
    return calls


def _restore(**extra):
    from dbabrain.common.restorestep import restore_step

    return restore_step("diff", {"db_type": "postgresql", "timeout_seconds": 7200, "recovery_timeout_seconds": 60,
                                 "data_dir": "/var/lib/postgresql/18/native5442",
                                 "staging_dir": "/var/lib/postgresql/native5442_staging",
                                 "backup_paths": ["/in/base/a_FULL", "/in/base/b_INCR"], "host": HOST,
                                 "bin_dir": "/usr/lib/postgresql/18/bin", **extra})


def test_the_cluster_is_stopped_rebuilt_with_its_recovery_and_port_then_started_and_waited_for(native):
    result = _restore(wal_dir="/in/wal", stopat="2026-12-08 20:10:25+00", port=5442)
    stop, build, swap, start = (next(c for c in native if word in c) for word in
                                (" stop", "pg_combinebackup", "mv ", " start"))
    assert native.index(stop) < native.index(build) < native.index(swap) < native.index(start)
    # Recovery is configured in the rebuilt directory, before the first start - never by a later step.
    assert "cp /in/wal/%f %p" in build and "recovery.signal" in build
    assert "recovery_target_time" in build and "2026-12-08 20:10:25+00" in build
    assert "port = 5442" in build and build.index("recovery.signal") < build.index("port = 5442")
    assert any("pg_is_in_recovery" in c and "-p 5442" in c for c in native[native.index(start):])
    # The port is a number, as declared (2.2, 1.616): it was answered as the text "5442".
    assert result["recovery"]["in_recovery"] is False and result["port"] == 5442


def test_a_cluster_that_does_not_run_is_not_stopped(native):
    plan = pg.native_commands("/d", "/s", "true", wal_dir="", target_time="", port="", bin_dir="/pg/bin")
    assert plan["stop"].index("status") < plan["stop"].index("stop;")
    assert "PGCTL=/pg/bin/pg_ctl;" in plan["stop"]


def test_a_data_directory_that_is_not_there_yet_is_made_before_the_build():
    """An absent directory is an empty target to the check before the restore; the swap then moved the cluster into a
    directory that did not exist, after the whole chain had been copied and combined."""
    plan = pg.native_commands("/pg/18/data", "/s", "COMBINE", wal_dir="", target_time="", port="", bin_dir="/pg/bin")

    assert plan["build"].startswith("mkdir -p -m 700 /pg/18/data && { COMBINE; }")
    assert "mv /s/* /pg/18/data/" in plan["swap"]


def test_the_binaries_are_stated_never_looked_for():
    with pytest.raises(RestoreStepError, match="bin_dir is required"):
        pg.native_commands("/d", "/s", "true", wal_dir="", target_time="", port="", bin_dir="")


def test_oracle_on_the_host_needs_its_home_stated():
    with pytest.raises(RestoreStepError, match="oracle_home is required"):
        ora.apply("full", {"host": {"runtime": "linux", "host": "h", "username": "oracle", "password": "x"},
                           "oracle_sid": "FREE", "backup_location": "/stage", "timeout_seconds": 600,
                           "mode": "duplicate"}, [])


def test_a_failed_start_says_so_with_its_log(monkeypatch):
    def fake_run(host, command, **kw):
        if "DBABRAIN_HOLDS_DONE" in command:
            return {"exit_code": 0, "stdout": "STATE=empty\nDBABRAIN_HOLDS_DONE\n", "stderr": ""}
        if " start " in command:
            return {"exit_code": 1, "stdout": "", "stderr": "FATAL: could not open file"}
        return {"exit_code": 0, "stdout": "", "stderr": ""}

    monkeypatch.setattr(pg, "run", fake_run)
    with pytest.raises(RestoreStepError, match="start failed"):
        _restore(wal_dir="/in/wal")


def test_a_port_that_is_not_a_number_is_refused_before_anything_runs(native):
    with pytest.raises(RestoreStepError, match="port"):
        _restore(port="54x2")
    assert native == []


def test_the_dry_run_shows_the_four_commands_and_runs_none(native):
    result = _restore(wal_dir="/in/wal", port=5442, dry_run=True)
    assert set(result["plan"]) == {"stop", "build", "swap", "start"} and native == []


def test_oracle_on_the_host_exports_its_home_and_sid_before_every_tool():
    prefix = ora.environment({"oracle_home": "/opt/oracle/product/26ai/dbhomeFree", "oracle_sid": "FREE"})
    assert prefix.startswith("export ORACLE_HOME=/opt/oracle/product/26ai/dbhomeFree "
                             "PATH=/opt/oracle/product/26ai/dbhomeFree/bin:$PATH; ")
    assert "export ORACLE_SID=FREE; " in prefix
    assert ora.environment({}) == ""
    with pytest.raises(RestoreStepError, match="absolute"):
        ora.environment({"oracle_home": "dbhome"})


def test_oracle_steps_run_with_that_environment(monkeypatch):
    from tests.conftest import OracleInstance

    seen: list[str] = []
    instance = OracleInstance("FREE")

    def fake_run(host, command, **kw):
        seen.append(command)
        return instance.reply(command, kw.get("stdin")) or {"exit_code": 0, "stdout": "", "stderr": ""}

    monkeypatch.setattr(ora, "run", fake_run)
    monkeypatch.setattr(ora, "_target_holds", lambda *a, **k: {"read": True, "empty": True, "what": "empty",
                                                                    "replaced": False})
    ora.apply("full", {"host": {"runtime": "linux", "host": "h", "username": "oracle", "password": "x"},
                       "oracle_sid": "FREE", "oracle_home": "/u01/home", "backup_location": "/stage",
                       "timeout_seconds": 600, "mode": "duplicate"}, [])
    assert seen and all(c.startswith("export ORACLE_HOME=/u01/home PATH=/u01/home/bin:$PATH; ") for c in seen)


def test_the_restore_plan_hands_a_native_postgresql_target_its_recovery_and_port_in_one_step(monkeypatch):
    from dbabrain.backup_restore import restore_by_id

    monkeypatch.setattr(restore_by_id, "_list_backup_files", lambda request: {
        "files": [{"path": "/in/base/a_FULL"}] if "full" in request["kinds"] else [],
        "newest_finished_at": "2026-12-08T18:00:00Z"})
    # The chain the copy read by position (held by tests/lib/test_a_restore_copies_the_chain_its_positions_name.py).
    from conftest import chain_read_by_position

    chain_read_by_position(monkeypatch, ["base/a_FULL"], engine="postgresql")
    job = SimpleNamespace(restore_timeout_seconds=7200, listing_timeout_seconds=300, recovery_timeout_seconds=1800,
                          verify_timeout_seconds=300, checkdb_timeout_seconds=3600, checkdb_jobs=1, restore_id="R",
                          server_id="SRC", target_server_id="TGT", target_backup_dir="/in", target_visible_dir="",
                          backup_dir="/o", env={"PG_STAGING": "/s"})
    # The data directory, port and binaries are the target instance's (1.604).
    target_instance(monkeypatch, "postgresql", pg_data_dir="/d", port=5442, pg_bin_dir="/usr/lib/postgresql/18/bin")

    steps = restore_by_id._plan_postgresql(job, {}, point_in_time="", data_dir=None,
                                           host={"runtime": "linux", "host": "h", "username": "postgres"})

    # One rebuild that carries the WAL and the port - the separate log step started nothing and came too late.
    assert [s["op"] for s in steps] == ["restore-full", "expect", "verify-restore"]
    assert steps[0]["request"]["wal_dir"] == "/in/wal" and steps[0]["request"]["port"] == 5442


COLLATION_WARNING = ('WARNING:  database "postgres" has a collation version mismatch\n'
                     "DETAIL:  The database was created using collation version 2.41, but the operating system "
                     "provides version 2.39.\n")


def test_a_warning_on_connecting_does_not_hide_that_recovery_ended(monkeypatch):
    # 100.115's store restored onto Ubuntu 24.04 (2026-12-15, restore runs 20810 and 20912; 2.2, 1.614): every
    # connection warned of a collation version mismatch, the answer read "WARNING: ... f", and two restores
    # whose recovery had ended waited their full 1800 s. The answer is stdout's; the warning is said, not fatal.
    def fake_run(host, command, **kw):
        if "DBABRAIN_HOLDS_DONE" in command:
            return {"exit_code": 0, "stdout": "STATE=empty\nDBABRAIN_HOLDS_DONE\n", "stderr": ""}
        if "pg_is_in_recovery" in command:
            assert "2>&1" not in command
            return {"exit_code": 0, "stdout": "{\"in_recovery\" : false, \"replay_paused\" : false, \"databases\" : 4}\n", "stderr": COLLATION_WARNING}
        return {"exit_code": 0, "stdout": "", "stderr": ""}

    monkeypatch.setattr(pg, "run", fake_run)
    result = _restore(wal_dir="/in/wal", port=5442)

    assert result["recovery"]["in_recovery"] is False
    assert "collation version mismatch" in result["recovery"]["server_warning"]


def test_a_cluster_still_recovering_is_still_waited_for_whatever_it_warns(monkeypatch):
    monkeypatch.setattr(pg.time, "sleep", lambda s: None)
    clock = iter(range(0, 10_000, 30))
    monkeypatch.setattr(pg.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(pg, "run", lambda host, command, **kw: {"exit_code": 0, "stdout": "{\"in_recovery\" : true, \"replay_paused\" : false, \"databases\" : 4}\n",
                                                                 "stderr": COLLATION_WARNING})

    with pytest.raises(RestoreStepError, match=r'did not finish recovery within 60 s \(the server answered: \{"in_recovery": true, "replay_paused": false'):
        pg._wait_for_native_recovery(pg.parse_host(HOST), port="5442", timeout=60)
