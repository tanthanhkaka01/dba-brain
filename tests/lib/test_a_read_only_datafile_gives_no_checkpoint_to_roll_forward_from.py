"""A read-only datafile gives an Oracle level 0 / 1 no checkpoint - PDB$SEED, a READ ONLY tablespace (2.2, 1.610).

rac01's first level 0 (2026-12-15) catalogued three datafile pieces with checkpoints 4406371, 4406518 and 2084622 -
the last just after the database's resetlogs (2051775): PDB$SEED, open read only since the database was made, whose
checkpoint never moves. A level's roll-forward point is the smallest checkpoint of its pieces, so the chain looked
for an archived log holding SCN 2084622 - in no backup, ever - and the restore page said *level 0, no archivelog
chain* for every level 0 to come. Recovery applies no redo to a read-only file: its checkpoint says nothing about
where the redo begins. The SCNs are now read without them - on the receipt and when asked of the source later.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from dbabrain.lib import chain_coordinates as coords
from dbabrain.lib.restore import position_chain as pc

SCRIPTS = Path(__file__).resolve().parents[2] / "dbabrain" / "common" / "backup_scripts" / "oracle"
READ_ONLY = "x.file# not in (select d.file# from v\\$datafile d where d.enabled = 'READ ONLY' or d.con_id = 2)"


@pytest.mark.parametrize("script", ["oracle_rman_database.sh", "oracle_rman_archivelog.sh"])
def test_the_receipt_reads_a_sets_scns_from_its_read_write_datafiles_only(script):
    text = (SCRIPTS / script).read_text(encoding="utf-8")
    query = text[text.index("read_scns() {"):text.index("chain_of() {")]
    # The checkpoint, the incremental SCN and the incarnation: every datafile subquery, none of the redo ones.
    assert query.count(READ_ONLY) == 3
    assert query.count("v\\$backup_datafile x") == 3


def test_the_source_is_asked_the_same_later():
    sql = coords.source_sql("oracle", ["/b/PRIDB_L0_a.bkp"])
    assert sql.count("x.file# NOT IN (SELECT d.file# FROM v$datafile d WHERE d.enabled = 'READ ONLY' "
                     "OR d.con_id = 2)") == 3


def _row(name, file_type, run, **chain):
    row = {**dict.fromkeys(coords.COLUMNS), "file_name": name, "file_type": file_type, "backup_run_id": run, "verdict": "ok",
           "offload_state": "verified", "state": "present", "backup_started_at": "",
           "backup_ended_at": "2026-12-15T06:34:00"}
    row.update({column: str(value) for column, value in chain.items()})
    return row


def _rac01(seed_checkpoint):
    """rac01's level 0: root and PDB pieces, the seed's piece; then one archivelog run, a piece per thread."""
    seed = {"chain_checkpoint": seed_checkpoint, "chain_timeline": 2051775} if seed_checkpoint else {}
    rows = [_row("PRIDB_L0_root.bkp", "RMAN_L0", 1, chain_checkpoint=4406371, chain_timeline=2051775),
            _row("PRIDB_L0_pdb.bkp", "RMAN_L0", 1, chain_checkpoint=4406518, chain_timeline=2051775),
            _row("PRIDB_L0_seed.bkp", "RMAN_L0", 1, **seed),
            _row("arch_t1.bkp", "ARCHIVELOG", 2, chain_first=4400000, chain_last=4500000, chain_timeline=2051775,
                 chain_base=1),
            _row("arch_t2.bkp", "ARCHIVELOG", 2, chain_first=4401000, chain_last=4501000, chain_timeline=2051775,
                 chain_base=2),
            _row("c-2.ctl", "CONTROLFILE", 2)]
    runs = [{"backup_run_id": 1, "backup_id": "RAC01_DB", "started_at": "2026-12-15T06:27:37",
             "ended_at": "2026-12-15T06:34:00", "status": "DONE"},
            {"backup_run_id": 2, "backup_id": "RAC01_ARCH", "started_at": "2026-12-15T06:45:00",
             "ended_at": "2026-12-15T06:45:00", "status": "DONE"}]
    from conftest import sequenced

    return sequenced(rows), runs


def test_a_level_0_whose_seed_gives_no_checkpoint_rolls_forward_from_its_read_write_files():
    rows, runs = _rac01(seed_checkpoint=None)
    chosen = pc.choose_oracle(rows, runs)
    assert {"PRIDB_L0_root.bkp", "PRIDB_L0_pdb.bkp", "PRIDB_L0_seed.bkp", "arch_t1.bkp", "arch_t2.bkp"} <= set(
        chosen.include), "the seed's piece is restored with its level - only its checkpoint is not read"


def test_the_seeds_old_checkpoint_was_what_left_the_level_0_with_no_log_chain():
    rows, runs = _rac01(seed_checkpoint=2084622)
    with pytest.raises(pc.ChainRefused):
        pc.choose_oracle(rows, runs, moment=datetime(2026, 12, 15, 6, 40))
