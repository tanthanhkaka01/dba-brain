"""A restore started by hand takes its run claim, like every other restore (0.39.0, 1.342; 1.4.0, 1.444).

The scheduler's ``workflow`` claims an entry's RUNNING row before it restores it. A restore started by
hand took none (read 2026-11-12 and 2026-11-28): it ran beside the scheduled one of the same entry, the
next due check did not see it, and a run that died left no row for the reaper to close. Two restores into
one database is the failure of 2026-09-14; the claim is what stops it.

Since 2.2.0 (1.596) every restore is a script entry, and ``restore-by-id`` is the door held here (the
share-driven door's own claim went with the SMB route).
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import cli, schedule
from dbabrain.db.store import DbaBrainStore


#: No configuration to read: the claim is taken all the same, and the runs of other entries are left.
NO_CONFIG = "no/restore_config.json"


@pytest.fixture
def store(tmp_path, monkeypatch):
    opened = DbaBrainStore(tmp_path / "store.sqlite")
    opened.initialize()
    monkeypatch.setattr(DbaBrainStore, "from_config", classmethod(lambda cls, config, **_: opened))
    return opened


def _entry(restore_id="APP_TO_DRILL", **over):
    values = dict(restore_id=restore_id, source_id="SRC", target_id="DRILL", restore_from="server",
                  action="restore", overwrite_existing=False, unstated=())
    values.update(over)
    return SimpleNamespace(**values)


def _latest(store, restore_id="APP_TO_DRILL"):
    return store.fetch_latest_job_runs_by_job_code().get(schedule.restore_job_code(restore_id))


# --------------------------------------------------------------------------- #
# restore-by-id - the script-driven door (1.4.0, 1.444)
# --------------------------------------------------------------------------- #
# `restore-by-id` took no claim either (read 2026-11-28, the restore of a production server's five databases
# onto a lab target, started by hand): it could run beside the scheduled restore or `/spbot_restore` of the same
# entry, and the entry's time_window.timeout meant nothing - the reaper closes only a claimed row. `active` still
# does not stop it: running an inactive entry on demand is what such an entry is for.
def _script_job(restore_id="LAB_DRILL"):
    return SimpleNamespace(restore_id=restore_id, server_id="SRC-1", target_server_id="LAB-1", active=False)


def test_restore_by_id_claims_its_entry_and_closes_the_row_with_the_outcome(store):
    opened, log_id = cli._claim_restore_by_id(object(), _script_job(), config_path=NO_CONFIG)

    row = _latest(store, "LAB_DRILL")
    assert log_id is not None and str(row["status"]).lower() == "running" and "started by hand" in row["message"]
    assert schedule.is_running(schedule.restore_job_code("LAB_DRILL"), store.fetch_latest_job_runs_by_job_code())

    cli._close_restore_by_id(opened, log_id, restore_id="LAB_DRILL", started=time.monotonic(), status="done")
    assert str(_latest(store, "LAB_DRILL")["status"]).lower() == "done"


def test_restore_by_id_of_an_entry_already_running_starts_nothing(store):
    schedule.start_run(store=store, job_code=schedule.restore_job_code("LAB_DRILL"), message="scheduled", metadata={})

    with pytest.raises(cli.AlreadyRunning) as busy:
        cli._claim_restore_by_id(object(), _script_job(), config_path=NO_CONFIG)
    assert "restore_id=LAB_DRILL is already running" in str(busy.value) and "Nothing was started" in str(busy.value)


def test_restore_by_id_with_no_store_goes_on_unclaimed(monkeypatch):
    def down(cls, config, **_):
        raise OSError("the store did not answer")
    monkeypatch.setattr(DbaBrainStore, "from_config", classmethod(down))

    assert cli._claim_restore_by_id(object(), _script_job(), config_path=NO_CONFIG) == (None, None)
    cli._close_restore_by_id(None, None, restore_id="LAB_DRILL", started=time.monotonic(), status="error", error="x")
