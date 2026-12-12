"""The backup page's file chains are read by the engine's own numbers where the catalog holds them (2.1.0, 1.571).

The operator, 2026-12-11: after the restore page learnt to read log chains by LSN, WAL position and SCN (1.570),
*the backup page's file chains and the restore planner also read chains by these coordinates*. A file's chain on
the backup page - the files a restore to the end of a diff or a log reads - was the newest full before it, the
newest diff after that full and every log since, by the catalog's order of ending. That order cannot see a log
missing between two that are there, a differential whose base is another full, or a differential whose full is
older than the newest one; the numbers can.

The rule is the restore page's and the planner's (``lib.chain_coordinates.restore_set``), not a copy of it. A row
with no coordinates keeps the order rule, and the page names the numbers only where they gave another chain than
the order would - the operator's case (fulls A, B, C, then one log L) reads the same both ways and says nothing.
"""

from __future__ import annotations

from pathlib import Path

from dbabrain.reports import backup_catalog_sections as S


def _row(file_id: int, kind: str, at: str, *, engine: str = "sqlserver", **chain) -> dict:
    """A catalog row as ``chain_rows`` answers it, verified on the repository; ``chain`` its coordinates by
    short name - first, last, checkpoint, diff_base, timeline."""
    return {"file_id": file_id, "server_id": "S1", "database_name": "SALES", "engine": engine, "file_type": kind,
            "file_name": f"SALES_{kind}_{file_id}", "ended_at": at, "verdict": "ok", "state": "present",
            "on_disk": 1, "source_deleted_at": None, "pruned_by": None, "offload_state": "verified",
            "offload_server_id": "REPO", "offload_verified_at": at,
            **{f"chain_{key}": str(value) for key, value in chain.items()}}


A = _row(1, "FULL", "2026-12-04T01:00:00Z", first=1000, last=1100, checkpoint=1050)
B = _row(2, "FULL", "2026-12-09T01:00:00Z", first=5000, last=5100, checkpoint=5050)
C = _row(3, "FULL", "2026-12-10T01:00:00Z", first=7000, last=7100, checkpoint=7050)


def _names(chain: dict) -> tuple[str, list[str]]:
    return chain["full"]["name"], [d["name"] for d in chain["diffs"]]


def test_one_log_after_three_fulls_reads_the_same_both_ways_and_says_nothing():
    log = _row(4, "LOG", "2026-12-11T01:00:00Z", first=900, last=9000)

    chain = S.build_chains([log], [A, B, C, log])[4]

    assert _names(chain) == ("SALES_FULL_3", []) and chain["logs"]["count"] == 1
    assert chain["complete"] and chain["readBy"] == "" and chain["broken"] == ""


def test_a_log_missing_between_two_that_are_there_breaks_the_chain_and_says_where():
    rows = [C, _row(4, "LOG", "2026-12-10T02:00:00Z", first=7080, last=7200),
            _row(5, "LOG", "2026-12-10T04:00:00Z", first=7300, last=7400)]

    chain = S.build_chains([rows[-1]], rows)[5]

    assert not chain["complete"] and chain["readBy"] == "LSN"
    assert chain["broken"] == ("read by LSN: a log is missing after SALES_LOG_4: none begins at LSN 7200 - the next "
                               "begins at LSN 7300 (SALES_LOG_5)")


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
    assert chain["note"] == "read by LSN: the full it names (LSN 4242) is not in the catalog"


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


def test_rows_without_coordinates_keep_the_order_rule_exactly():
    bare = [{k: v for k, v in row.items() if not k.startswith("chain_")} for row in
            (C, _row(4, "LOG", "2026-12-10T02:00:00Z", first=7080, last=7200),
             _row(5, "LOG", "2026-12-10T04:00:00Z", first=7300, last=7400))]

    chain = S.build_chains([bare[-1]], bare)[5]

    assert chain["complete"] and chain["logs"]["count"] == 2
    assert chain["readBy"] == "" and chain["broken"] == "" and chain["note"] == ""


def test_the_page_says_which_way_a_chain_was_read_and_the_gap_it_found():
    script = (Path(S.__file__).parent / "templates" / "backup_files.js").read_text(encoding="utf-8")

    assert "read by ${esc(c.readBy)}" in script and "in the catalog's order" in script
    assert "BROKEN</span> ${esc(c.broken)}" in script
