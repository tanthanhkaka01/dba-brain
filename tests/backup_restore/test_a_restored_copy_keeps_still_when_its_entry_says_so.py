"""A drill's PostgreSQL copy does not run what came with the source's data, when its entry says so (2.10.0.6).

A base backup is the source whole. Started as it is, the copy took its subscription's changes from the real publisher, ran the
source's pg_cron jobs a second time, and archived its WAL where the source's own archive_command writes.

The entry states ``source_jobs_enabled``. ``false`` writes three settings before the first start - a cluster that has opened
once has run them already. ``true`` is how every entry ran, for a restore that takes the source's place must start with all of
it: a production cluster brought back with its WAL archiving silently off would have no point-in-time backup.

It goes the way every engine's restore goes - the entry, the plan, one step - and what a restore ran before is held here to
the letter: with ``true``, and with nothing said, no command changes.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from conftest import chain_read_by_position, target_instance

from dbabrain.backup_restore import restore_by_id
from dbabrain.backup_restore.restore_script import _source_jobs_enabled
from dbabrain.common.restorestep import postgresql as pg
from dbabrain.common.restorestep import restore_step
from dbabrain.lib.restore import stated as S

NATIVE = {"host": {"runtime": "linux", "host": "h", "username": "postgres", "password": "x"}, "bin_dir": "/usr/lib/postgresql/18/bin",
          "port": 5442}
DOCKER = {"host": {"runtime": "docker", "host": "h", "username": "u", "password": "x", "container": "C1"}}
WAYS = {"native": (NATIVE, "build"), "docker": (DOCKER, "combine")}
BASH = shutil.which("bash")


def _plan(way: str, **over) -> dict[str, str]:
    """The commands of a restore of a full and an incremental, as a dry run answers them."""
    return restore_step("diff", {"db_type": "postgresql", "timeout_seconds": 7200, "recovery_timeout_seconds": 60, "dry_run": True,
                                 "data_dir": "/data", "staging_dir": "/staging", "backup_paths": ["/in/a_FULL", "/in/b_INCR"],
                                 **WAYS[way][0], **over})["plan"]


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("wal", [{}, {"wal_dir": "/in/wal"}], ids=["no WAL", "WAL"])
def test_false_holds_the_sources_work_before_the_first_start_and_changes_nothing_else(way, wal):
    plan, held = _plan(way, **wal), _plan(way, **wal, source_jobs_enabled=False)

    assert list(held) == list(plan) and [name for name in plan if held[name] != plan[name]] == [WAYS[way][1]]
    assert list(plan).index(WAYS[way][1]) < list(plan).index("start")
    for setting in pg.SOURCE_JOBS_OFF:
        assert setting in held[WAYS[way][1]] and setting not in "".join(plan.values())


@pytest.mark.parametrize("way", WAYS)
def test_true_and_nothing_said_run_the_same_commands_as_before(way):
    asked = {"wal_dir": "/in/wal", "stopat": "2026-12-08 20:10:25+00"}

    assert _plan(way, **asked, source_jobs_enabled=True) == _plan(way, **asked)


@pytest.mark.skipif(BASH is None, reason="no bash on this machine")
def test_the_settings_stand_after_the_recovery_configuration_which_writes_the_file_anew(tmp_path):
    """Run, not read: written first, they were gone with the file recovery writes over."""
    (tmp_path / "postgresql.auto.conf").write_text("archive_mode = on\n", encoding="utf-8")
    here = tmp_path.as_posix()

    subprocess.run([BASH, "-c", f"{pg._recovery_config(here, '/in/wal')} && {pg._source_jobs_off(here)}"], check=True, timeout=60)

    assert (tmp_path / "postgresql.auto.conf").read_text(encoding="utf-8").splitlines() == [
        "restore_command = 'cp /in/wal/%f %p'", "recovery_target_timeline = 'latest'", *pg.SOURCE_JOBS_OFF]
    assert (tmp_path / "recovery.signal").exists()


@pytest.mark.skipif(BASH is None, reason="no bash on this machine")
def test_without_wal_the_sources_own_settings_stay_and_the_last_line_decides(tmp_path):
    (tmp_path / "postgresql.auto.conf").write_text("work_mem = '64MB'\narchive_mode = on\n", encoding="utf-8")

    subprocess.run([BASH, "-c", pg._source_jobs_off(tmp_path.as_posix())], check=True, timeout=60)

    lines = (tmp_path / "postgresql.auto.conf").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "work_mem = '64MB'" and [line for line in lines if line.startswith("archive_mode")][-1] == "archive_mode = off"


# ------------------------------------------------------------------------------------- the entry, and the common plan

@pytest.mark.parametrize("said", [True, False])
def test_the_plan_hands_the_entrys_word_to_the_step(monkeypatch, said):
    monkeypatch.setattr(restore_by_id, "_list_backup_files", lambda request: {
        "files": [{"path": "/in/base/a_FULL"}] if "full" in request["kinds"] else [], "newest_finished_at": "2026-12-08T18:00:00Z"})
    chain_read_by_position(monkeypatch, ["base/a_FULL"], engine="postgresql")
    job = SimpleNamespace(restore_timeout_seconds=7200, listing_timeout_seconds=300, recovery_timeout_seconds=1800,
                          verify_timeout_seconds=300, checkdb_timeout_seconds=3600, checkdb_jobs=1, restore_id="R", server_id="SRC",
                          target_server_id="TGT", target_backup_dir="/in", target_visible_dir="", backup_dir="/o",
                          env={"PG_STAGING": "/s"}, source_jobs_enabled=said)
    target_instance(monkeypatch, "postgresql", pg_data_dir="/d", port=5442, pg_bin_dir="/usr/lib/postgresql/18/bin")

    steps = restore_by_id._plan_postgresql(job, {}, point_in_time="", data_dir=None,
                                           host={"runtime": "linux", "host": "h", "username": "postgres"})

    assert steps[0]["request"]["source_jobs_enabled"] is said
    assert "source_jobs_enabled" not in json.dumps(steps[1:]), "the check of the copy is asked nothing new"


def test_a_postgresql_entry_states_it_and_the_other_engines_are_not_asked():
    for engine, asked in (("postgresql", True), ("oracle", False), ("sqlserver", False)):
        assert ("source_jobs_enabled" in S.unstated({"db_type": engine}, kind=S.SCRIPT_RESTORE)) is asked, engine
    [field] = [one for one in S.SCRIPT_RESTORE_FIELDS if one.name == "source_jobs_enabled"]
    assert field.value_for({"db_type": "postgresql"}) is True, "upgrade-config writes what every entry ran on"


@pytest.mark.parametrize("value", ["false", 0, "off"])
def test_a_word_that_is_neither_true_nor_false_is_refused(value):
    with pytest.raises(ValueError, match="must be true or false"):
        _source_jobs_enabled({"source_jobs_enabled": value}, restore_id="R", db_type="postgresql")


@pytest.mark.parametrize(("engine", "said"), [("oracle", "this entry restores oracle"), ("sqlserver", "agent_jobs_enabled")])
def test_stated_on_another_engine_it_is_refused_not_read_over(engine, said):
    """Read over, a ``false`` there would be taken for a copy that keeps still."""
    with pytest.raises(ValueError, match=said):
        _source_jobs_enabled({"source_jobs_enabled": False}, restore_id="R", db_type=engine)
    assert _source_jobs_enabled({}, restore_id="R", db_type=engine) is True
