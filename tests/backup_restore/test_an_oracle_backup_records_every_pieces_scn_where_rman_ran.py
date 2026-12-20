"""An Oracle backup's receipt carries every piece's SCNs, read where RMAN ran (2.2, item 1.592).

A restore reads an Oracle chain by SCN (``lib.restore.position_chain.choose_oracle``): a level 0 or 1 by the
smallest checkpoint of its datafile pieces, the archivelogs from the one whose range holds it. Until 2.2 those
SCNs were asked of the source after the run, over the inventory's service - on the lab a PDB (FREEPDB1), where
``V$BACKUP_DATAFILE`` holds that PDB's datafiles only. The level 0 of 2026-12-14 wrote three pieces and only
the PDB's got a checkpoint: CDB$ROOT's and PDB$SEED's had none, and the run's checkpoint was the PDB's, not
the smallest of the database's. The operator, 2026-12-14: *older backups need no backfill - new backups must
have it all*. The script now reads them itself, ``/ as sysdba`` in the root, which sees every container.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import script_json_helpers

from dbabrain.lib import integrity as I

SCRIPTS = Path(__file__).resolve().parents[2] / "dbabrain" / "common" / "backup_scripts"
BASH = shutil.which("bash")
BOTH = ["oracle/oracle_rman_database.sh", "oracle/oracle_rman_archivelog.sh"]


def _block(script: str) -> str:
    lines = (SCRIPTS / script).read_text(encoding="utf-8").splitlines()
    first = next(i for i, line in enumerate(lines) if line.startswith("# The file's path on this server"))
    last = next(i for i, line in enumerate(lines) if i > first and line.startswith("RMAN_IN="))
    # The receipt is printed through the script's own JSON helpers (2.2, 1.620).
    return script_json_helpers(SCRIPTS / script) + "\n" + "\n".join(lines[first:last])


def _receipt(tmp_path: Path, script: str, pieces: dict[str, str], scn_rows: list[str]) -> dict[str, dict]:
    """Run the script's ``emit_pieces`` over ``pieces`` (name -> tag), its sqlplus answering ``scn_rows``."""
    for name in pieces:
        (tmp_path / name).write_bytes(name.encode())
    rman_out = "\n".join(f"piece handle={tmp_path.as_posix()}/{name} tag={tag} comment=NONE"
                         for name, tag in pieces.items())
    rows = "\n".join(row.replace("<dir>", tmp_path.as_posix()) for row in scn_rows)
    (tmp_path / "scn_rows.txt").write_text(rows + "\n", encoding="utf-8", newline="\n")
    harness = "\n".join([
        'die() { echo "DIE $1"; exit 1; }',
        'run_db() { bash -c "$1" </dev/null; }',
        "run_rman() { input=$(cat); case \"$input\" in "
        "LIST*) printf '12      B  0  A DISK  14-DEC-26  1  1  NO  DBOPS_L0\\n';; "
        "VALIDATE*) printf 'Finished validate\\n';; "
        f"set\\ heading*) cat '{(tmp_path / 'scn_rows.txt').as_posix()}';; esac; }}",
        "run_started=$(date +%s); sid_export=''; oracle_sid=FREE; container=''; enc_line=''",
        _block(script),
        f"emit_pieces '{rman_out}'"])
    # On stdin, not as one argument: Windows caps a command line, and the block grew past what bash -c took.
    out = subprocess.run([BASH, "-s"], input=harness.encode(), capture_output=True, timeout=60).stdout.decode()
    return {f["file_name"]: f for f in I.parse_file_lines(out)}


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("script", BOTH)
def test_every_read_write_piece_of_a_cdb_gets_its_checkpoint_and_the_seeds_none(tmp_path, script):
    # Root and PDB each by their own set; PDB$SEED is read only, and the query leaves it out (2.2, 1.610): its
    # set answers no checkpoint, so the piece is catalogued with none.
    files = _receipt(tmp_path, script, {
        "FREE_L0_root.bkp": "DBOPS_L0", "FREE_L0_pdb.bkp": "DBOPS_L0", "FREE_L0_seed.bkp": "DBOPS_L0"}, [
        "<dir>/FREE_L0_root.bkp|4077801||2084882||||",
        "<dir>/FREE_L0_pdb.bkp|4077882||2084882||||",
        "<dir>/FREE_L0_seed.bkp|||||||"])

    assert {name: row.get("chain_checkpoint") for name, row in files.items()} == {
        "FREE_L0_root.bkp": "4077801", "FREE_L0_pdb.bkp": "4077882", "FREE_L0_seed.bkp": None}
    assert all(row.get("chain_timeline") == "2084882" for name, row in files.items() if "seed" not in name)
    assert all("chain_diff_base" not in row and "chain_first" not in row for row in files.values())


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("script", BOTH)
def test_a_level_1_piece_names_the_scn_it_was_taken_from(tmp_path, script):
    files = _receipt(tmp_path, script, {"FREE_L1_a.bkp": "DBOPS_L1"},
                     ["<dir>/FREE_L1_a.bkp|4081270|4077882|2084882||||"])

    assert files["FREE_L1_a.bkp"]["chain_checkpoint"] == "4081270"
    assert files["FREE_L1_a.bkp"]["chain_diff_base"] == "4077882"


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("script", BOTH)
def test_an_archivelog_piece_of_one_thread_gets_its_range(tmp_path, script):
    files = _receipt(tmp_path, script, {"arch_FREE_a.bkp": "DBOPS_ARCH"},
                     ["<dir>/arch_FREE_a.bkp||||2810633|4077935|1|2084882"])

    row = files["arch_FREE_a.bkp"]
    assert (row["chain_first"], row["chain_last"], row["chain_timeline"]) == ("2810633", "4077935", "2084882")
    assert "chain_checkpoint" not in row


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("script", BOTH)
def test_a_piece_with_no_place_gets_none_and_is_still_catalogued(tmp_path, script):
    # A controlfile piece has no datafile set nor redo; a RAC archivelog set of two threads is not read
    # (lib.chain_coordinates: more than one redo thread is not placed). Both are still the run's files.
    files = _receipt(tmp_path, script, {"ctl_FREE_a.bkp": "DBOPS_CTL", "arch_FREE_rac.bkp": "DBOPS_ARCH"},
                     ["<dir>/ctl_FREE_a.bkp|||||||", "<dir>/arch_FREE_rac.bkp||||100|200|2|9"])

    assert set(files) == {"ctl_FREE_a.bkp", "arch_FREE_rac.bkp"}
    assert not any(key.startswith("chain_") for row in files.values() for key in row)


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("script", BOTH)
def test_a_query_that_answers_nothing_leaves_the_pieces_catalogued_without_scns(tmp_path, script):
    files = _receipt(tmp_path, script, {"FREE_L0_a.bkp": "DBOPS_L0"}, ["ORA-01034: ORACLE not available"])

    assert list(files) == ["FREE_L0_a.bkp"]
    assert "chain_checkpoint" not in files["FREE_L0_a.bkp"]


@pytest.mark.parametrize("script", BOTH)
def test_the_scns_are_read_as_sysdba_in_the_root_not_over_the_inventorys_service(script):
    text = (SCRIPTS / script).read_text(encoding="utf-8")
    read = text[text.index("read_scns() {"):text.index("chain_of() {")]

    assert 'sqlplus -s / as sysdba' in read
    assert "v\\$backup_datafile" in read and "v\\$backup_redolog" in read


def _receipt_after_a_long_validate(tmp_path: Path, script: str, validate_seconds: int) -> dict[str, dict]:
    """The receipt of one level 0 piece done 120 s into the run, VALIDATE taking ``validate_seconds``.

    ``date +%s`` reads a clock file VALIDATE moves on; the SCN query answers the piece only when its
    ``completion_time >= sysdate - N/86400`` window reaches back to when the piece was done - as
    ``V$BACKUP_PIECE`` does.
    """
    name = "PRIDB_L0_first.bkp"
    (tmp_path / name).write_bytes(b"x")
    clock = (tmp_path / "clock").as_posix()
    (tmp_path / "clock").write_text("100000\n", encoding="utf-8", newline="\n")
    row = f"{tmp_path.as_posix()}/{name}|6447898||1||||"
    harness = "\n".join([
        'die() { echo "DIE $1"; exit 1; }',
        'run_db() { bash -c "$1" </dev/null; }',
        f"date() {{ if [ \"$1\" = '+%s' ]; then cat '{clock}'; else command date \"$@\"; fi; }}",
        "run_rman() { input=$(cat); case \"$input\" in "
        "LIST*) printf '12      B  0  A DISK  15-DEC-26  1  1  NO  DBOPS_L0\\n';; "
        f"VALIDATE*) echo $(( $(cat '{clock}') + {validate_seconds} )) > '{clock}'; printf 'Finished validate\\n';; "
        "set\\ heading*) n=$(printf '%s\\n' \"$input\" | sed -n 's/.*sysdate - \\([0-9]*\\)\\/86400.*/\\1/p' | head -1); "
        f"if [ $(( $(cat '{clock}') - n )) -le $(( run_started + 120 )) ]; then printf '%s\\n' '{row}'; fi;; esac; }}",
        "run_started=$(date +%s); sid_export=''; oracle_sid=PRIDB1; container=''; enc_line=''",
        f"echo $(( run_started + 300 )) > '{clock}'",
        _block(script),
        f"emit_pieces 'piece handle={tmp_path.as_posix()}/{name} tag=DBOPS_L0 comment=NONE'"])
    out = subprocess.run([BASH, "-s"], input=harness.encode(), capture_output=True, timeout=60).stdout.decode()
    return {f["file_name"]: f for f in I.parse_file_lines(out)}


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("script", BOTH)
def test_a_piece_done_early_keeps_its_checkpoint_when_validate_runs_long(tmp_path, script):
    # rac01's level 0 of 2026-12-15 (2.2, 1.613): the first piece was done 2 minutes in, VALIDATE took 3.5
    # minutes, and the SCN window - measured before VALIDATE - no longer reached the piece. Its 1.1 GB PDB
    # set was catalogued with no checkpoint.
    files = _receipt_after_a_long_validate(tmp_path, script, validate_seconds=210)

    assert files["PRIDB_L0_first.bkp"].get("chain_checkpoint") == "6447898"
