"""A backup job's and a restore entry's window states every bound and its days; a share-driven restore
states the programs and folders it runs with (1.518 phase 2, the operator 2026-12-09: *state it explicitly*).

Left out, a bound read as no restriction and ``sqlcmd`` was looked up on the host's PATH - the same
reading as a stated value, so a reader could not tell a decision from an omission. Each is now a field of
the record's table: left out, the record loads and its run is refused by name; ``upgrade-config`` writes
what it ran on. The days are written as a list of all seven, never a word: a 2.88.85 worker refuses any
string in ``weekdays``, and a pushed file can reach a node before its code does.
"""

from __future__ import annotations

from dbabrain.backup_restore import backup as backup_module
from dbabrain.lib import time_window
from dbabrain.lib.restore import stated as S

BOUNDS = ("from_year", "to_year", "from_month", "to_month", "from_day", "to_day",
          "from_hour", "to_hour", "from_minute", "to_minute")


def _job(**window):
    return {"job": "full", "time_window": {"repeat_interval": 3600, "retry_interval": 600, "timeout": 0, **window}}


def test_a_window_that_leaves_a_bound_or_its_days_out_is_unstated():
    missing = set(S.unstated(_job(), kind=S.BACKUP_JOB))
    assert {f"time_window.{bound}" for bound in BOUNDS} | {"time_window.weekdays"} <= missing


def test_null_is_a_stated_bound_and_a_list_stated_days():
    window = {**dict.fromkeys(BOUNDS), "weekdays": [7]}
    assert not {name for name in S.unstated(_job(**window), kind=S.BACKUP_JOB) if name.startswith("time_window")}


def test_upgrade_writes_null_and_all_seven_days_and_the_window_reads_the_same():
    job = _job(from_hour=1, to_hour=5)
    before = time_window.parse_time_window_config(job, context="before").time_window
    S.state_record(job, kind=S.BACKUP_JOB)
    after = time_window.parse_time_window_config(job, context="after").time_window
    assert job["time_window"]["weekdays"] == [1, 2, 3, 4, 5, 6, 7] and job["time_window"]["from_year"] is None
    assert job["time_window"]["from_hour"] == 1, "what it stated is kept"
    assert after.weekdays == (1, 2, 3, 4, 5, 6, 7) and before.weekdays is None
    assert (after.from_hour, after.to_hour, after.from_year) == (before.from_hour, before.to_hour, before.from_year)


def _share(**over):
    entry = {"restore_id": "ACME_TO_DRILL", "source": {}, "target": {"sql_instance": "10.0.0.5"}}
    entry.update(over)
    return entry


def test_a_share_entry_states_its_sqlcmd_and_whether_it_measures_each_database():
    missing = set(S.unstated(_share()))
    assert {"target.sqlcmd_path", "space_check.measure_restore"} <= missing
    linux = _share(target={"sql_instance": "10.0.0.5", "vm_platform": "linux"})
    assert not {"robocopy_path", "target.vm_log_unc", "target.vm_log_local"} & set(S.unstated(linux)), (
        "a Linux target copies with cp and writes no copy log")
    assert {"robocopy_path", "target.vm_log_unc", "target.vm_log_local"} <= missing


def test_upgrade_writes_the_programs_and_the_log_folder_the_copy_used():
    entry = _share(target={"sql_instance": "10.0.0.5", "vm_import_unc": r"\\VM\IMPORT"})
    S.state_record(entry)
    assert entry["target"]["sqlcmd_path"] == "sqlcmd" and entry["robocopy_path"] == "robocopy"
    assert entry["target"]["vm_log_unc"] == entry["target"]["vm_log_local"] == r"\\VM\IMPORT"
    assert entry["space_check"]["measure_restore"] is False


def test_a_backfill_of_an_oracle_entry_with_no_sid_is_refused_not_catalogued_as_database(monkeypatch, tmp_path):
    from types import SimpleNamespace

    import pytest

    job = SimpleNamespace(backup_id="ORA", db_type="oracle", env={}, server_id="S")
    monkeypatch.setattr(backup_module, "load_backup_jobs", lambda _path: [job])
    with pytest.raises(ValueError, match="states no oracle_sid"):
        backup_module.catalog_backfill(app_config=None, config_path=tmp_path / "x.json", backup_id="ORA")
