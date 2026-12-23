"""An Oracle archived log follows the one before it by its thread's sequence, never by SCN (2.6.0.4).

Read on the RAC source and its real catalog on 2026-12-19 at 08:18Z: both redo threads were whole - sequences 1-252
and 1-213, none missing in ``v$archived_log`` nor ``v$backup_redolog`` - yet eleven logs began at a later SCN than
the one before them ended (sequence 248 ended at 16616774, 249 began at 16617634), which Oracle allows. The walk
needed the two to be equal, so it called each of them a missing log, and the restore planner refused *now*.

So the receipt and the source give each archivelog set its first and last ``sequence#``, the catalog keeps them
(``chain_sequence_first`` / ``chain_sequence_last``), and every reader joins a thread's logs by them: the planner,
the restore page's calendar, the backup page's file chains and a lost file's gap - all through
``lib.chain_coordinates.walk_one``. SCN still finds the first log after the base. A set with no sequence has no
place in a chain, as one with no range: it is never joined by SCN.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from tests.backup_restore.test_an_oracle_backup_records_every_pieces_scn_where_rman_ran import BASH, BOTH, _receipt
from tests.lib.test_a_rac_database_is_restored_from_every_redo_threads_logs import _row, _run

from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.lib import chain_coordinates as coords
from dbabrain.lib import integrity as I
from dbabrain.lib.restore import position_chain as pc
from dbabrain.reports import backup_catalog_sections as S
from dbabrain.reports import restore_calendar

C = coords.Coordinates
LEVEL0 = ("L0", C(checkpoint=1000, timeline=1))


def _log(name, first, last, sequence, thread=1, timeline=1):
    return (name, C(first=first, last=last, base=thread, timeline=timeline, seq_first=sequence, seq_last=sequence),
            True)


#: Two threads whose SCNs jump between logs - each thread whole by sequence (the RAC source of 2026-12-19).
JUMPING = [_log("T1_7", 900, 1500, 7), _log("T1_8", 1600, 2000, 8), _log("T1_9", 2400, 3000, 9),
           _log("T2_3", 950, 1400, 3, thread=2), _log("T2_4", 1450, 2100, 4, thread=2)]


# --------------------------------------------------------------------------- #
# Right
# --------------------------------------------------------------------------- #
def test_logs_whose_scns_jump_are_whole_when_their_sequences_follow_on_two_threads():
    found = coords.restore_set("oracle", LEVEL0, [], JUMPING, cumulative=False)

    assert sorted(found.logs) == ["T1_7", "T1_8", "T1_9", "T2_3", "T2_4"]
    assert found.why == "" and found.unplaced == ()


def test_scn_still_finds_the_first_log_after_the_base():
    # The level 0's checkpoint is inside sequence 8: sequence 7 ends before it and is not applied.
    found = coords.restore_set("oracle", ("L0", C(checkpoint=1700, timeline=1)), [], JUMPING[:3], cumulative=False)

    assert found.logs == ("T1_8", "T1_9")


def test_the_source_is_asked_each_sets_first_and_last_sequence():
    sql = coords.source_sql("oracle", ["/b/arch_1.bkp"])
    assert "MIN(x.sequence#)" in sql and "MAX(x.sequence#)" in sql
    found = coords.source_rows("oracle", [["/b/arch_1.bkp", None, None, None, "900", "1500", "1", "7", "2", "248",
                                           "248"]])
    assert found["/b/arch_1.bkp"] == {"chain_first": "900", "chain_last": "1500", "chain_base": "2",
                                      "chain_timeline": "7", "chain_sequence_first": "248",
                                      "chain_sequence_last": "248"}
    older = coords.source_rows("oracle", [["/b/arch_1.bkp", None, None, None, "900", "1500", "1", "7", "2"]])
    assert "chain_sequence_first" not in older["/b/arch_1.bkp"], "an answer without them gives none, never a guess"


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("script", BOTH)
def test_the_receipt_carries_each_archivelog_sets_sequences(tmp_path, script):
    files = _receipt(tmp_path, script, {"arch_FREE_a.bkp": "DBOPS_ARCH"},
                     ["<dir>/arch_FREE_a.bkp||||2810633|4077935|1|2084882|2|248|249"])

    row = files["arch_FREE_a.bkp"]
    assert (row["chain_sequence_first"], row["chain_sequence_last"], row["chain_base"]) == ("248", "249", "2")


def test_the_backfill_asks_for_an_archivelog_set_that_has_its_scns_but_no_sequence(tmp_path):
    catalog = BackupCatalogStore(tmp_path / "catalog.sqlite")
    catalog.initialize()
    ended = "2026-12-19T08:00:00Z"
    catalog.record_backup(
        run={"backup_id": "ORA_ARCH", "server_id": "RAC", "engine": "oracle", "level": "log",
             "started_at": ended, "ended_at": ended, "status": "DONE"},
        files=[{"backup_id": "ORA_ARCH", "server_id": "RAC", "engine": "oracle", "file_name": name,
                "file_type": "ARCHIVELOG", "file_path": f"/backup/{name}", "verdict": "ok", "size_bytes": 9,
                "checksum_after_backup": "0" * 64, "backup_ended_at": ended, "chain_first": "900",
                "chain_last": "1500", "chain_base": "1", **more}
               for name, more in (("old.bkp", {}), ("new.bkp", {"chain_sequence_first": "7",
                                                                 "chain_sequence_last": "7"}))])

    (row,) = catalog.files_without_coordinates(backup_id="ORA_ARCH")

    assert row["file_name"] == "old.bkp"
    assert catalog.fill_chain_coordinates(row["file_id"], {"chain_first": "1", "chain_sequence_first": "7",
                                                           "chain_sequence_last": "7"}) == [
        "chain_sequence_first", "chain_sequence_last"], "only what it lacks: its SCNs are never rewritten"


# --------------------------------------------------------------------------- #
# Wrong
# --------------------------------------------------------------------------- #
def test_a_sequence_missing_in_one_thread_only_is_a_gap_at_that_thread():
    logs = [entry for entry in JUMPING if entry[0] != "T1_8"]

    found = coords.restore_set("oracle", LEVEL0, [], logs, cumulative=False)

    assert found.why == "gap" and found.stopped == "T1_9", "the next sequence there is, past the hole"
    assert "T2_4" in found.logs, "the other thread is whole"


def test_a_set_with_no_sequence_is_never_joined_by_scn_even_where_its_scns_follow():
    logs = [_log("T1_7", 900, 1500, 7), ("BARE", C(first=1500, last=2000, base=1, timeline=1), True)]

    found = coords.restore_set("oracle", LEVEL0, [], logs, cumulative=False)

    assert found.logs == ("T1_7",) and found.why == "unplaced" and found.unplaced == ("BARE",)


def test_the_next_sequence_of_another_incarnation_is_not_followed():
    logs = [_log("T1_7", 900, 1500, 7), _log("T1_8", 1500, 2000, 8, timeline=2)]

    found = coords.restore_set("oracle", LEVEL0, [], logs, cumulative=False)

    assert found.logs == ("T1_7",)


def test_the_next_sequence_of_another_thread_is_not_followed():
    assert not coords.follows(JUMPING[0][1], C(first=1500, last=1800, base=2, timeline=1, seq_first=8, seq_last=8),
                              "oracle")


# --------------------------------------------------------------------------- #
# Every reader: the planner, the restore page, the backup page, a lost file's gap
# --------------------------------------------------------------------------- #
def _catalog(*, missing: str = ""):
    """A level 0 at SCN 1000 and two threads' archivelog sets whose SCNs jump, every set with its sequence."""
    rows = [_row("L0_a.bkp", "RMAN_L0", 201, ended="2026-12-01T10:00:00", chain_checkpoint=1000, chain_timeline=1),
            _row("c-201.ctl", "CONTROLFILE", 201)]
    for run, (name, c, _valid) in zip((202, 203, 205, 202, 203), JUMPING):
        if name != missing:
            rows.append(_row(f"{name}.bkp", "ARCHIVELOG", run, chain_first=c.first, chain_last=c.last,
                             chain_timeline=1, chain_base=c.base, chain_sequence_first=c.seq_first,
                             chain_sequence_last=c.seq_last))
    runs = [_run(201, "ORA_DB", "2026-12-01T09:50:00"), _run(202, "ORA_ARCH", "2026-12-01T10:30:00"),
            _run(203, "ORA_ARCH", "2026-12-01T11:30:00"), _run(205, "ORA_ARCH", "2026-12-01T12:30:00")]
    return rows, runs


def test_the_planner_restores_to_the_newest_across_the_scn_jumps():
    rows, runs = _catalog()

    chosen = pc.choose_oracle(rows, runs)

    assert {f"{name}.bkp" for name, _c, _v in JUMPING} <= set(chosen.include)


def test_the_planner_refuses_the_newest_with_a_sequence_missing_naming_the_thread():
    rows, runs = _catalog(missing="T1_8")

    with pytest.raises(pc.ChainRefused, match=r"redo thread 1\).*hole after T1_7\.bkp"):
        pc.choose_oracle(rows, runs)


def _page_row(name, c, at, kind="ARCHIVELOG"):
    return {**dict.fromkeys(coords.COLUMNS), "file_type": kind, "file_name": name, "ended_at": at, "verdict": "ok", "offload_state": "verified",
            **{f"chain_{key}": str(value) for key, value in (("first", c.first), ("last", c.last),
                                                            ("checkpoint", c.checkpoint), ("base", c.base),
                                                            ("timeline", c.timeline), ("sequence_first", c.seq_first),
                                                            ("sequence_last", c.seq_last)) if value is not None}}


def _page(*, missing: str = ""):
    at = {"T1_7": "2026-12-01T02:00:00Z", "T1_8": "2026-12-01T08:00:00Z", "T1_9": "2026-12-01T23:30:00Z",
          "T2_3": "2026-12-01T03:00:00Z", "T2_4": "2026-12-01T23:30:00Z"}
    return [_page_row("L0", LEVEL0[1], "2026-12-01T01:00:00Z", kind="RMAN_L0"),
            *(_page_row(name, c, at[name]) for name, c, _v in JUMPING if name != missing)]


def _calendar(rows):
    return restore_calendar.unit_days(rows, engine="oracle", cumulative=False,
                                      now=datetime(2026, 12, 3, 3, 0, tzinfo=timezone.utc), offset_minutes=0,
                                      since=date(2026, 1, 1))[date(2026, 12, 1)]


def test_the_restore_page_reads_the_chain_on_across_the_scn_jumps():
    day = _calendar(_page())

    assert "level 0 01:00 + 5 archivelog backup(s) to 01 Dec 23:30" in day["tip"], day["tip"]
    assert "broken" not in day["tip"]


def test_the_restore_page_breaks_the_chain_where_a_sequence_is_missing():
    day = _calendar(_page(missing="T1_8"))

    assert "archivelog chain broken" in day["tip"], day["tip"]


def test_the_backup_page_reads_a_files_chain_on_across_the_scn_jumps():
    rows = [{**row, "file_id": index + 1, "server_id": "RAC", "database_name": "", "engine": "oracle",
             "state": "present", "on_disk": 1, "source_deleted_at": None, "pruned_by": None,
             "offload_server_id": "REPO", "offload_verified_at": row["ended_at"]}
            for index, row in enumerate(_page())]

    chain = S.build_chains([rows[3]], rows)[4]          # T1_9, the last of thread 1

    assert chain["complete"] and chain["broken"] == "", chain


def test_a_lost_set_whose_sequences_another_set_holds_breaks_nothing():
    def row(name, c, **more):
        return {**_page_row(name, c, "2026-12-01T02:00:00Z"), "database_name": "", "state": "present", "on_disk": 1,
                "backup_started_at": "2026-12-01T02:00:00Z", **more}

    # Not copied to the repository: a proven copy would carry the chain, whatever the numbers say.
    lost = {**row("T1_8", JUMPING[1][1]), "offload_state": None}
    assert I.chain_gap(lost, []) is not None, "alone, it is a gap"
    copy = row("T1_8_again", JUMPING[1][1])
    assert I.chain_gap(lost, [copy]) is None
    gap = I.chain_gap(lost, [row("T1_7", JUMPING[0][1], backup_ended_at="2026-12-01T01:30:00Z")])
    assert gap["lost_from"] == "2026-12-01T01:30:00Z", "the set before it by sequence, though its SCNs jump"
