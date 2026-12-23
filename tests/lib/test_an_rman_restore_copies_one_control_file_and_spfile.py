"""An RMAN restore copies the control file and spfile backup of one run, not every run's (2.2.0.9).

Every RMAN run, every 15 minutes for the archivelog job, writes a control file autobackup, a ``BACKUP CURRENT
CONTROLFILE`` piece and an spfile piece. The restore copied all of them from the level 0's start: run 21724 took 57
control file and 21 spfile pieces beside 3 level 0, 8 level 1 and 12 archivelog pieces - nearly half of its 2.8 GB -
and on the chain to 2026-12-18 03:11Z 7.0 of 9.05 GB were these copies. ``DUPLICATE ... BACKUP LOCATION`` restores
one control file written at or before its ``UNTIL TIME`` (a newer one alone is RMAN-06024) and catalogs every other
piece in the location itself; it names no spfile. So the pieces copied are those of the newest run of the chain that
had ended by the point - the newest run, restoring to the newest - read from the recorded chain (its runs and their
ends), never from a name or a count written in code. A run whose pieces are not all held is refused by name, never
replaced by an older run's.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from tests.conftest import sequenced

from dbabrain.lib import chain_coordinates
from dbabrain.lib.restore import position_chain as pc


def _row(name, file_type, run, ended, **chain):
    row = {**dict.fromkeys(chain_coordinates.COLUMNS), "file_name": name, "file_type": file_type, "backup_run_id": run, "verdict": "ok",
           "offload_state": "verified", "state": "present", "backup_started_at": "", "backup_ended_at": ended}
    row.update({column: str(value) for column, value in chain.items()})
    return row


#: (run, job, start, end): a level 0 at 10:00, a level 1 at 12:00, archivelog sweeps between and after.
RUNS = ((201, "ORA_DB", "09:50", "10:00"), (202, "ORA_ARCH", "10:30", "10:31"), (203, "ORA_ARCH", "11:30", "11:31"),
        (204, "ORA_DB", "11:50", "12:00"), (205, "ORA_ARCH", "12:30", "12:31"), (206, "ORA_ARCH", "13:30", "13:31"))


def _catalog():
    at = {run: f"2026-12-01T{end}:00" for run, _job, _start, end in RUNS}
    rows = [_row("L0_a.bkp", "RMAN_L0", 201, at[201], chain_checkpoint=1000, chain_timeline=1),
            _row("L1_a.bkp", "RMAN_L1", 204, at[204], chain_checkpoint=2100, chain_diff_base=1000, chain_timeline=1)]
    for run, first, last in ((202, 900, 1500), (203, 1500, 2000), (205, 2000, 2500), (206, 2500, 3000)):
        rows.append(_row(f"arch_{run}.bkp", "ARCHIVELOG", run, at[run], chain_first=first, chain_last=last,
                         chain_timeline=1))
    # What each run writes beside its pieces: an autobackup, a control file piece, an spfile piece.
    for run, *_rest in RUNS:
        rows += [_row(f"autobackup_{run}", "CONTROLFILE", run, at[run]), _row(f"ctl_{run}.bkp", "CONTROLFILE", run, at[run]),
                 _row(f"spfile_{run}.bkp", "SPFILE", run, at[run])]
    runs = [{"backup_run_id": run, "backup_id": job, "started_at": f"2026-12-01T{start}:00",
             "ended_at": f"2026-12-01T{end}:00", "status": "DONE"} for run, job, start, end in RUNS]
    return sequenced(rows), runs


def _control(chosen):
    return sorted(name for name in chosen.include if not name.startswith(("L0_", "L1_", "arch_")))


def test_to_the_newest_the_newest_runs_control_file_and_spfile_are_copied():
    rows, runs = _catalog()

    chosen = pc.choose_oracle(rows, runs)

    assert _control(chosen) == ["autobackup_206", "ctl_206.bkp", "spfile_206.bkp"]
    assert "3 controlfile/spfile piece(s) of backup run 206" in chosen.said


def test_to_a_moment_those_of_the_newest_run_ended_by_it_are_copied():
    rows, runs = _catalog()

    chosen = pc.choose_oracle(rows, runs, moment=datetime(2026, 12, 1, 11, 0))

    assert _control(chosen) == ["autobackup_202", "ctl_202.bkp", "spfile_202.bkp"], (
        "run 203 ended after 11:00 - its control file is newer than the point; RMAN would not restore it")
    assert "arch_203.bkp" in chosen.include, "its logs are still walked past the point"


def test_older_autobackups_of_the_same_chain_are_not_copied():
    rows, runs = _catalog()

    chosen = pc.choose_oracle(rows, runs)

    assert not {"autobackup_201", "autobackup_204", "ctl_205.bkp", "spfile_201.bkp"} & set(chosen.include)
    assert {"L0_a.bkp", "L1_a.bkp", "arch_205.bkp", "arch_206.bkp"} <= set(chosen.include)


def test_a_chain_with_no_control_file_by_the_point_is_refused_by_name():
    rows, runs = _catalog()
    rows = [row for row in rows if row["file_type"] not in ("CONTROLFILE", "SPFILE")]

    with pytest.raises(pc.ChainRefused, match="wrote a controlfile backup - a duplicate has none to start from"):
        pc.choose_oracle(rows, runs)


def test_a_control_file_of_the_newest_run_not_held_is_refused_never_taken_from_an_older_run():
    rows, runs = _catalog()
    for row in rows:
        if row["file_name"] == "ctl_206.bkp":
            row["offload_state"] = "failed"

    with pytest.raises(pc.ChainRefused, match=r"backup run 206, the newest of the chain .* ctl_206\.bkp"):
        pc.choose_oracle(rows, runs)
