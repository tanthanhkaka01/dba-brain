"""A RAC database's chain is read thread by thread: every instance's archived logs, each from the checkpoint on (2.2, 1.608).

rac01's first backups (2026-12-15): the level 0 had its SCNs, but its two archived-log pieces had none - RMAN wrote
each set with the logs of both instances (redo threads 1 and 2), and a set's range was read only when it held one
thread: with two, ``first`` and ``next`` of different streams make no range. Every log was left out of the chain, and
no point in time could be restored from the backups that held it. Now each archived log is its own set
(``FILESPERSET 1``), its thread recorded in ``chain_base``, and the chain is walked per thread: a recovery replays
every thread from the checkpoint, so a hole in any one refuses the restore and names that thread, and the newest
moment the backups reach is the earliest any thread reaches.
"""
from __future__ import annotations

import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from conftest import script_json_helpers, sequenced

from dbabrain.lib import chain_coordinates as coords
from dbabrain.lib import integrity as I
from dbabrain.lib.restore import position_chain as pc

SCRIPTS = Path(__file__).resolve().parents[2] / "dbabrain" / "common" / "backup_scripts" / "oracle"
BOTH = ["oracle_rman_database.sh", "oracle_rman_archivelog.sh"]
BASH = shutil.which("bash")


def _row(name, file_type, run, *, ended="", **chain):
    row = {**dict.fromkeys(coords.COLUMNS), "file_name": name, "file_type": file_type, "backup_run_id": run, "verdict": "ok",
           "offload_state": "verified", "state": "present", "backup_started_at": "", "backup_ended_at": ended}
    row.update({column: str(value) for column, value in chain.items()})
    return row


def _run(run, backup_id, started):
    return {"backup_run_id": run, "backup_id": backup_id, "started_at": started, "ended_at": started,
            "status": "DONE"}


#: Each archivelog run's piece per thread: (first, next) SCN.
THREADS = {202: {1: (900, 1500), 2: (950, 1400)}, 203: {1: (1500, 2000), 2: (1400, 2100)},
           205: {1: (2000, 2500), 2: (2100, 2600)}}


def _rac_catalog(*, drop=()):
    """A level 0 at SCN 1000, three archivelog runs, each one piece per redo thread."""
    rows = [_row("L0_a.bkp", "RMAN_L0", 201, ended="2026-12-01T10:00:00", chain_checkpoint=1000, chain_timeline=1),
            _row("c-201.ctl", "CONTROLFILE", 201)]
    for run, threads in THREADS.items():
        for thread, (first, last) in threads.items():
            name = f"arch_{run}_t{thread}.bkp"
            if name not in drop:
                rows.append(_row(name, "ARCHIVELOG", run, chain_first=first, chain_last=last, chain_timeline=1,
                                 chain_base=thread))
    runs = [_run(201, "ORA_DB", "2026-12-01T09:50:00"), _run(202, "ORA_ARCH", "2026-12-01T10:30:00"),
            _run(203, "ORA_ARCH", "2026-12-01T11:30:00"), _run(205, "ORA_ARCH", "2026-12-01T12:30:00")]
    return sequenced(rows), runs


# --------------------------------------------------------------------------- #
# The chain, per thread
# --------------------------------------------------------------------------- #
def test_to_the_newest_every_threads_logs_from_the_level_0_are_copied():
    rows, runs = _rac_catalog()
    chosen = pc.choose_oracle(rows, runs)
    assert set(chosen.include) == {"L0_a.bkp", "c-201.ctl", *(f"arch_{r}_t{t}.bkp" for r in THREADS for t in (1, 2))}


def test_a_hole_in_one_thread_refuses_the_restore_naming_the_thread():
    rows, runs = _rac_catalog(drop=("arch_203_t2.bkp",))
    with pytest.raises(pc.ChainRefused, match="redo thread 2"):
        pc.choose_oracle(rows, runs)


def test_a_moment_both_threads_pass_is_reached_with_each_threads_logs():
    rows, runs = _rac_catalog()
    chosen = pc.choose_oracle(rows, runs, moment=datetime(2026, 12, 1, 11, 0))
    assert chosen.reached
    arch = {p for p in chosen.include if p.startswith("arch_")}
    assert {"arch_202_t1.bkp", "arch_202_t2.bkp", "arch_203_t1.bkp", "arch_203_t2.bkp"} <= arch


def test_the_window_ends_where_the_thread_that_ends_first_ends():
    # Thread 2's newest piece is not there: thread 1 reaches past 11:30, thread 2 only past 10:30.
    rows, runs = _rac_catalog(drop=("arch_205_t2.bkp",))
    with pytest.raises(pc.ChainRefused, match="is outside what the valid backups restore to"):
        pc.choose_oracle(rows, runs, moment=datetime(2026, 12, 1, 11, 0))
    complete_rows, complete_runs = _rac_catalog()
    assert pc.choose_oracle(complete_rows, complete_runs, moment=datetime(2026, 12, 1, 11, 0)).reached


def test_a_single_instance_database_is_read_as_one_thread_as_before():
    logs = [(name, coords.Coordinates(first=first, last=last, seq_first=seq, seq_last=seq), True)
            for name, first, last, seq in (("a", 900, 1500, 7), ("b", 1500, 2000, 8))]
    assert coords.threads("oracle", logs) == {1: logs}
    assert coords.walk("oracle", 1000, coords.Coordinates(checkpoint=1000), logs)[0] == ["a", "b"]


# --------------------------------------------------------------------------- #
# Where the thread comes from
# --------------------------------------------------------------------------- #
def test_the_source_answers_each_archivelog_sets_thread_into_chain_base():
    sql = coords.source_sql("oracle", ["/b/arch_1.bkp"])
    assert "MIN(x.thread#)" in sql
    found = coords.source_rows("oracle", [["/b/arch_1.bkp", None, None, None, "900", "1500", "1", "7", "2"]])
    assert found["/b/arch_1.bkp"] == {"chain_first": "900", "chain_last": "1500", "chain_base": "2",
                                      "chain_timeline": "7"}


@pytest.mark.parametrize("script", BOTH)
def test_each_archived_log_is_backed_up_in_its_own_set(script):
    text = (SCRIPTS / script).read_text(encoding="utf-8")
    assert "FILESPERSET 1 ARCHIVELOG ALL" in text
    assert "select to_char(min(x.thread#)) from v\\$backup_redolog x" in text


def _block(script):
    lines = (SCRIPTS / script).read_text(encoding="utf-8").splitlines()
    first = next(i for i, line in enumerate(lines) if line.startswith("# The file's path on this server"))
    last = next(i for i, line in enumerate(lines) if i > first and line.startswith("RMAN_IN="))
    # The receipt is printed through the script's own JSON helpers (2.2, 1.620).
    return script_json_helpers(SCRIPTS / script) + "\n" + "\n".join(lines[first:last])


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("script", BOTH)
def test_the_receipt_carries_an_archivelog_pieces_thread(tmp_path, script):
    (tmp_path / "arch_PRIDB_a.bkp").write_bytes(b"x")
    (tmp_path / "scn_rows.txt").write_text(f"{tmp_path.as_posix()}/arch_PRIDB_a.bkp||||900|1500|1|7|2\n",
                                           encoding="utf-8", newline="\n")
    harness = "\n".join([
        'die() { echo "DIE $1"; exit 1; }',
        'run_db() { bash -c "$1" </dev/null; }',
        "run_rman() { input=$(cat); case \"$input\" in "
        "LIST*) printf '12      B  A  A DISK  14-DEC-26  1  1  NO  DBOPS_ARCH\\n';; "
        "VALIDATE*) printf 'Finished validate\\n';; "
        f"set\\ heading*) cat '{(tmp_path / 'scn_rows.txt').as_posix()}';; esac; }}",
        "run_started=$(date +%s); sid_export=''; oracle_sid=PRIDB; container=''; enc_line=''",
        _block(script),
        f"emit_pieces 'piece handle={tmp_path.as_posix()}/arch_PRIDB_a.bkp tag=DBOPS_ARCH comment=NONE'"])
    out = subprocess.run([BASH, "-s"], input=harness.encode(), capture_output=True, timeout=60).stdout.decode()
    row = {f["file_name"]: f for f in I.parse_file_lines(out)}["arch_PRIDB_a.bkp"]
    assert (row["chain_first"], row["chain_last"], row["chain_base"]) == ("900", "1500", "2")
