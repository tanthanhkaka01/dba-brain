"""The backup page's file chains are read by the engine's own numbers only - never by the order the files ended in.

The operator, 2026-12-11: after the restore page learnt to read log chains by LSN, WAL position and SCN (1.570),
*the backup page's file chains and the restore planner also read chains by these coordinates* (2.1.0, 1.571). A
file's chain on the backup page - the files a restore to the end of a diff or a log reads - was the newest full
before it, the newest diff after that full and every log since, by the catalog's order of ending. That order
cannot see a log missing between two that are there, a differential whose base is another full, or a differential
whose full is older than the newest one; the numbers can.

Until 2.5.0.1 a row with no coordinates sent its chain back to that order, and the page drew a chain no number
proved as *complete*. The operator, 2026-12-18: *a backup chain is read by LSN only - never fall back to reading by
the order the backups ended in, for Oracle, PostgreSQL and SQL Server; remove the reading by time entirely* - and
*dbabrain never falls back*. So a file the chain needs that carries no numbers ends the chain there, by name; a diff
naming no base has no chain; and the page always says the chain was read by the engine's numbers.

The rule is the restore page's and the planner's (``lib.chain_coordinates.restore_set``), not a copy of it.
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from dbabrain.lib import chain_coordinates
from dbabrain.reports import backup_catalog_sections as S


def _row(file_id: int, kind: str, at: str, *, engine: str = "sqlserver", name: str | None = None, **chain) -> dict:
    """A catalog row as ``chain_rows`` answers it, verified on the repository; ``chain`` its coordinates by
    short name - first, last, checkpoint, diff_base, timeline."""
    return {**dict.fromkeys(chain_coordinates.COLUMNS), "file_id": file_id,
            "server_id": "S1", "database_name": "SALES", "engine": engine, "file_type": kind,
            "file_name": name or f"SALES_{kind}_{file_id}", "ended_at": at, "verdict": "ok", "state": "present",
            "on_disk": 1, "source_deleted_at": None, "pruned_by": None, "offload_state": "verified",
            "offload_server_id": "REPO", "offload_verified_at": at,
            **{f"chain_{key}": str(value) for key, value in chain.items()}}


def _bare(row: dict) -> dict:
    """The row as catalogued with no coordinates - before 2.1.0, or a run cut before it read them."""
    return {**row, **dict.fromkeys(chain_coordinates.COLUMNS)}


A = _row(1, "FULL", "2026-12-04T01:00:00Z", first=1000, last=1100, checkpoint=1050)
B = _row(2, "FULL", "2026-12-09T01:00:00Z", first=5000, last=5100, checkpoint=5050)
C = _row(3, "FULL", "2026-12-10T01:00:00Z", first=7000, last=7100, checkpoint=7050)


def _names(chain: dict) -> tuple[str, list[str]]:
    return chain["full"]["name"], [d["name"] for d in chain["diffs"]]


def test_one_log_after_three_fulls_chains_from_the_newest_and_says_it_was_read_by_lsn():
    log = _row(4, "LOG", "2026-12-11T01:00:00Z", first=900, last=9000)

    chain = S.build_chains([log], [A, B, C, log])[4]

    assert _names(chain) == ("SALES_FULL_3", []) and chain["logs"]["count"] == 1
    assert chain["complete"] and chain["readBy"] == "LSN" and chain["broken"] == ""


def test_a_log_chain_that_carries_its_lsns_throughout_is_complete_read_by_lsn():
    rows = [C, _row(4, "LOG", "2026-12-10T02:00:00Z", first=7080, last=7200),
            _row(5, "LOG", "2026-12-10T04:00:00Z", first=7200, last=7400)]

    chain = S.build_chains([rows[-1]], rows)[5]

    assert _names(chain) == ("SALES_FULL_3", []) and chain["logs"]["count"] == 2
    assert chain["complete"] and chain["readBy"] == "LSN" and chain["broken"] == "" and chain["note"] == ""


def test_a_log_missing_between_two_that_are_there_breaks_the_chain_and_says_where():
    rows = [C, _row(4, "LOG", "2026-12-10T02:00:00Z", first=7080, last=7200),
            _row(5, "LOG", "2026-12-10T04:00:00Z", first=7300, last=7400)]

    chain = S.build_chains([rows[-1]], rows)[5]

    assert not chain["complete"] and chain["readBy"] == "LSN"
    assert chain["broken"] == ("read by LSN: a log is missing after SALES_LOG_4: none begins at LSN 7200 - the next "
                               "begins at LSN 7300 (SALES_LOG_5)")


def test_a_log_of_the_chain_with_no_lsn_breaks_it_there_by_name_and_is_never_chained_by_its_time():
    """The case that failed: one LOG run cut by a deploy left rows with no coordinates, and every chain through them
    was assembled by the order they ended in - and drawn complete."""
    rows = [C, _row(4, "LOG", "2026-12-10T02:00:00Z", first=7080, last=7200),
            _bare(_row(5, "LOG", "2026-12-10T03:00:00Z")),
            _row(6, "LOG", "2026-12-10T04:00:00Z", first=7300, last=7400)]

    through = S.build_chains([rows[-1]], rows)[6]

    assert not through["complete"] and through["readBy"] == "LSN"
    assert through["broken"] == ("read by LSN: the chain stops after SALES_LOG_4 at LSN 7200 - the next begins at "
                                 "LSN 7300 (SALES_LOG_6): SALES_LOG_5 has no LSN in the catalog")

    itself = S.build_chains([rows[2]], rows[:3])[5]

    assert not itself["complete"]
    assert itself["broken"] == ("read by LSN: the chain stops after SALES_LOG_4 at LSN 7200: SALES_LOG_5 has no LSN "
                                "in the catalog")


def test_a_full_with_no_lsn_gives_no_chain_to_any_log_after_it_and_is_named():
    rows = [_bare(C), _row(4, "LOG", "2026-12-10T02:00:00Z", first=7080, last=7200)]

    chain = S.build_chains([rows[-1]], rows)[4]

    assert not chain["complete"] and chain["full"]["name"] == "SALES_FULL_3"
    assert chain["broken"] == ("read by LSN: SALES_FULL_3 has no LSN in the catalog - no log can be placed after "
                               "SALES_FULL_3")


def test_a_differential_with_no_base_lsn_has_no_chain_and_is_passed_over_in_a_logs_chain_by_name():
    diff = _bare(_row(4, "DIFF", "2026-12-10T06:00:00Z"))
    log = _row(5, "LOG", "2026-12-10T07:00:00Z", first=7080, last=7700)

    chains = S.build_chains([diff, log], [C, diff, log])

    assert chains[4]["full"] is None and not chains[4]["complete"] and chains[4]["readBy"] == "LSN"
    assert chains[4]["note"] == "read by LSN: no base for SALES_DIFF_4 - it carries no base LSN in the catalog"
    assert chains[5]["diffs"] == [] and chains[5]["complete"], "the log holds the full's point: proven without it"
    assert chains[5]["note"] == "SALES_DIFF_4 passed over: it carries no base LSN in the catalog"


@pytest.mark.parametrize(("engine", "full", "log", "word"), [("postgresql", "FULL_BASE", "WAL", "WAL position"),
                                                            ("oracle", "RMAN_L0", "ARCHIVELOG", "SCN")])
def test_a_postgresql_or_oracle_log_with_no_range_breaks_the_chain_there_by_name(engine, full, log, word):
    seg = 16 * 1024 * 1024

    def wal(file_id: int, at: str, number: int, *, bare: bool = False) -> dict:
        name = f"0000000100000000{number:08X}" if engine == "postgresql" else None
        # An Oracle set's sequence (2.6.0.4) is its number: the sets follow one another as the segments do.
        sequence = {"sequence_first": number, "sequence_last": number} if engine == "oracle" else {}
        row = _row(file_id, log, at, engine=engine, name=name, first=number * seg, last=(number + 1) * seg,
                   **sequence)
        return _bare(row) if bare else row

    base = _row(1, full, "2026-12-10T01:00:00Z", engine=engine, first=seg + 40, last=seg + 900,
                checkpoint=seg + 40)
    rows = [base, wal(2, "2026-12-10T02:00:00Z", 1), wal(3, "2026-12-10T03:00:00Z", 2, bare=True),
            wal(4, "2026-12-10T04:00:00Z", 3)]

    chain = S.build_chains([rows[-1]], rows)[4]

    first, blank, last = (r["file_name"] for r in rows[1:])
    assert not chain["complete"] and chain["readBy"] == word
    assert chain["broken"] == (f"read by {word}: the chain stops after {first} at {word} {2 * seg} - the next begins "
                               f"at {word} {3 * seg} ({last}): {blank} has no {word} in the catalog")
    whole = S.build_chains([rows[-1]], [*rows[:2], wal(3, "2026-12-10T03:00:00Z", 2), rows[3]])[4]
    assert whole["complete"] and whole["broken"] == "" and whole["logs"]["count"] == 3


def test_a_log_after_a_differential_of_another_full_chains_through_its_own_full_s_differential():
    own = _row(4, "DIFF", "2026-12-10T06:00:00Z", first=7500, last=7600, checkpoint=7510, diff_base=7050)
    stray = _row(5, "DIFF", "2026-12-10T08:00:00Z", first=7800, last=7900, checkpoint=7810, diff_base=5050)
    logs = [_row(6, "LOG", "2026-12-10T03:00:00Z", first=7080, last=7550),
            _row(7, "LOG", "2026-12-10T07:00:00Z", first=7550, last=7850),
            _row(8, "LOG", "2026-12-10T09:00:00Z", first=7850, last=8000)]
    rows = [B, C, own, stray, *logs]

    chain = S.build_chains([logs[-1]], rows)[8]

    assert _names(chain) == ("SALES_FULL_3", ["SALES_DIFF_4"]) and chain["logs"]["count"] == 2
    assert chain["complete"] and chain["readBy"] == "LSN"
    assert "SALES_DIFF_5 passed over" in chain["note"] and "LSN 5050" in chain["note"]


def test_a_differential_restores_onto_the_full_it_names_not_the_newest_before_it():
    # B is a full taken after A that this differential is not based on (a copy-only full, say).
    diff = _row(4, "DIFF", "2026-12-09T06:00:00Z", first=5200, last=5300, checkpoint=5210, diff_base=1050)

    chain = S.build_chains([diff], [A, B, diff])[4]

    assert _names(chain) == ("SALES_FULL_1", ["SALES_DIFF_4"]) and chain["readBy"] == "LSN"


def test_a_differential_whose_full_is_not_in_the_catalog_says_so():
    diff = _row(4, "DIFF", "2026-12-10T06:00:00Z", first=7500, last=7600, checkpoint=7510, diff_base=4242)

    chain = S.build_chains([diff], [A, B, C, diff])[4]

    assert chain["full"] is None and not chain["complete"]
    assert chain["note"] == "read by LSN: no base for SALES_DIFF_4 - the base it names (LSN 4242) is not in the catalog"


def test_a_postgresql_wal_chain_is_read_past_a_history_file_and_held_to_its_segments():
    seg = 16 * 1024 * 1024
    base = _row(1, "FULL_BASE", "2026-12-10T01:00:00Z", engine="postgresql",
                first=seg + 40, last=seg + 900, checkpoint=seg + 40, timeline=1)
    history = {**_row(2, "WAL", "2026-12-10T01:30:00Z", engine="postgresql"), "file_name": "00000002.history"}
    segments = [{**_row(3, "WAL", "2026-12-10T02:00:00Z", engine="postgresql", first=seg, last=2 * seg, timeline=1),
                 "file_name": "000000010000000000000001"},
                {**_row(4, "WAL", "2026-12-10T03:00:00Z", engine="postgresql", first=2 * seg, last=3 * seg,
                        timeline=1), "file_name": "000000010000000000000002"}]
    rows = [base, history, *segments]

    chain = S.build_chains([segments[-1]], rows)[4]

    assert chain["complete"] and chain["logs"]["count"] == 2 and chain["broken"] == ""


def test_rows_without_coordinates_are_never_chained_by_the_order_they_ended_in():
    bare = [_bare(row) for row in (C, _row(4, "LOG", "2026-12-10T02:00:00Z"), _row(5, "LOG", "2026-12-10T04:00:00Z"))]

    chain = S.build_chains([bare[-1]], bare)[5]

    assert not chain["complete"] and chain["readBy"] == "LSN"
    assert chain["broken"] == ("read by LSN: SALES_FULL_3, SALES_LOG_4, SALES_LOG_5 have no LSN in the catalog - no "
                               "log can be placed after SALES_FULL_3")


def test_the_page_says_the_chain_was_read_by_the_engines_numbers_and_the_gap_it_found():
    script = (Path(S.__file__).parent / "templates" / "backup_files.js").read_text(encoding="utf-8")

    assert "read by ${esc(c.readBy)}" in script and "in the catalog's order" not in script
    assert "BROKEN</span> ${esc(c.broken)}" in script


def test_the_backup_page_holds_no_reading_by_order():
    """The order rule is gone, not merely unused (2.5.0.1): no fallback to it is left to be reached again."""
    source = Path(S.__file__).read_text(encoding="utf-8")

    for words in ("order rule", "readable(", "the catalog's order"):
        assert words not in source, words
    assert "return None\n" not in inspect.getsource(S._by_coordinates), "no answer that hands the chain back to the order"
