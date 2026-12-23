"""An RMAN restore records each piece of its chain, as SQL Server and PostgreSQL record theirs (ORD 531, 2.7.0.14).

Restore runs 23605 and 23628 (2026-12-19, RAC01 onto ORALAB) copied 45 and 583 pieces, each one in
``restore_run_files`` - and ``restore_chain_files`` held ONE row per run, the DUPLICATE step naming the staging
folder: which level 0, which level 1s and which archived logs went in could not be read back from the record of what
the restore applied. The one choice (2.7.0.11) names every piece of the line, and the copy staged those and no other,
so the record is written from it: the controlfile and spfile autobackup, the level 0, each level 1, each archived log,
in the order the DUPLICATE reads them, the last log carrying the stop.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from conftest import restore_target

from dbabrain.backup_restore import restore_by_id as R
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.lib.restore.position_chain import Chosen, Line, LineFile


def _line(*, stop: bool) -> Line:
    return Line(database="", files=(
        LineFile(path="l0_1.bkp", name="l0_1.bkp", kind="RMAN_L0", ended="2026-12-15 09:25:00"),
        LineFile(path="l0_2.bkp", name="l0_2.bkp", kind="RMAN_L0", ended="2026-12-15 09:25:00"),
        LineFile(path="l1_1.bkp", name="l1_1.bkp", kind="RMAN_L1", ended="2026-12-16 02:10:00"),
        LineFile(path="arch_1.bkp", name="arch_1.bkp", kind="ARCHIVELOG", ended="2026-12-18 02:57:52"),
        LineFile(path="arch_2.bkp", name="arch_2.bkp", kind="ARCHIVELOG", ended="2026-12-18 03:12:33")),
        moment="2026-12-18 03:11:51" if stop else "", stop=stop,
        beside=(LineFile(path="c-123-00.bkp", name="c-123-00.bkp", kind="CONTROLFILE", ended="2026-12-18 03:12:40"),
                LineFile(path="spfile.bkp", name="spfile.bkp", kind="SPFILE", ended="2026-12-18 03:12:40")))


def _job():
    return SimpleNamespace(restore_timeout_seconds=7200, verify_timeout_seconds=300, checkdb_timeout_seconds=3600, checkdb_jobs=1, checkdb=True, restore_id="RAC01_PIT_TO_ORALAB", target_visible_dir="/stage",
                           env={}, db_type="oracle", server_id="RAC01", target_server_id="ORALAB", env_secrets={},
                           overwrite_existing=True, oracle_restore_method="rman")


def _planned(monkeypatch, tmp_path, *, stop: bool):
    line = _line(stop=stop)
    chosen = Chosen(engine="oracle", include=(), paths=(), members=(), logs=2, first_log="", last_log="",
                    reached=stop, said="", lines=(line,))
    monkeypatch.setattr(R, "_chosen", lambda job, catalog, point_in_time, *, engine: chosen)
    monkeypatch.setattr(R, "_locked", lambda: False)
    restore_target(tmp_path, "ORALAB")
    return R._plan_oracle(_job(), {}, point_in_time="2026-12-18 03:11:51 +00:00" if stop else "", host={"host": "t"},
                          data_dir=tmp_path, clock_offset_minutes=420)


def test_the_chain_is_every_piece_in_the_order_the_duplicate_reads_them(monkeypatch, tmp_path):
    steps = _planned(monkeypatch, tmp_path, stop=True)
    rows, positions = R._chain_rows(_job(), steps)

    assert [row["file_name"] for row in rows] == ["c-123-00.bkp", "spfile.bkp", "l0_1.bkp", "l0_2.bkp", "l1_1.bkp",
                                                  "arch_1.bkp", "arch_2.bkp"], "run 23628 held one row, the folder"
    assert all(row["file_path"] == f"/stage/{row['file_name']}" for row in rows)
    # Each piece under the step its type is applied by; the autobackup goes with the DUPLICATE itself.
    assert [row["step"] for row in rows] == ["restore-full"] * 4 + ["restore-diff", "restore-log", "restore-log"]
    # One DUPLICATE applies them all: every position is its step's, marked together.
    assert positions == {0: [1, 2, 3, 4, 5, 6, 7]}


def test_the_last_archived_log_carries_the_stop_and_no_other_piece(monkeypatch, tmp_path):
    rows, _ = R._chain_rows(_job(), _planned(monkeypatch, tmp_path, stop=True))

    assert [row["stopat"] for row in rows] == [None] * 6 + ["2026-12-18 10:11:51"]
    rows, _ = R._chain_rows(_job(), _planned(monkeypatch, tmp_path / "now", stop=False))
    assert all(row["stopat"] is None for row in rows), "a restore to the newest stops nowhere"


def test_the_store_holds_one_row_per_piece_each_ended_in_utc(monkeypatch, tmp_path):
    steps = _planned(monkeypatch, tmp_path, stop=True)
    catalog = BackupCatalogStore(tmp_path / "catalog.sqlite")
    catalog.initialize()
    run_id = catalog.start_restore_run(action="restore", restore_id="RAC01_PIT_TO_ORALAB", source_server_id="RAC01",
                                       target_server_id="ORALAB", copy_max_retry=3)

    positions, warning = R._record_chain(catalog, run_id, _job(), steps, clock=420)

    assert warning == "" and positions == {0: [1, 2, 3, 4, 5, 6, 7]}
    with catalog.connect() as conn:
        held = [dict(row) for row in conn.execute(
            "SELECT file_name, step, backup_ended_at, stopat FROM restore_chain_files WHERE restore_run_id = ? "
            "ORDER BY position", (run_id,))]
    assert len(held) == 7
    assert str(held[-1]["backup_ended_at"]).startswith("2026-12-18") and "03:12:33" in str(held[-1]["backup_ended_at"])
    assert "03:11:51" in str(held[-1]["stopat"]), "UNTIL TIME, back in UTC from the source's +07 clock"


@pytest.mark.parametrize("stop", [True, False])
def test_the_step_message_says_when_the_chains_backups_ended(monkeypatch, tmp_path, stop):
    steps = _planned(monkeypatch, tmp_path, stop=stop)

    facts = R.step_facts(steps[0])
    assert facts["finished"] == ["2026-12-15 09:25:00 +00:00", "2026-12-15 09:25:00 +00:00",
                                 "2026-12-16 02:10:00 +00:00", "2026-12-18 02:57:52 +00:00",
                                 "2026-12-18 03:12:33 +00:00"]
