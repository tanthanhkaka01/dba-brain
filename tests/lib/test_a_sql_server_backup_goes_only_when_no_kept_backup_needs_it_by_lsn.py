"""A SQL Server backup past its retention goes only when no backup that stays needs it, read by LSN (2.2.0, 1.597).

The operator, 2026-12-14: *every backup and restore by LSN - SQL Server too*. The repository's retention read what
depends on what by time: a DIFF or a LOG belonged to the newest full before it. A full never breaks the log chain,
so that is not what a restore needs: a differential restores onto the one full its differential base LSN names,
and a log rolls forward from whichever base its range holds. Read by time, a full could go while the log after it
stayed - the log then restores nothing - and a full was held by logs that a newer full already answered for.

So, of the files a retention would remove, the ones still needed stay: the full a staying diff names, the logs
and the base a staying log rolls forward from, every stripe of a staying backup. A file whose LSNs the catalog does
not hold is kept and said, never deleted on a guess. The rule only ever spares.
"""

from __future__ import annotations

from datetime import datetime, timezone

from dbabrain.backup_restore import offload as O
from dbabrain.lib import chain_coordinates as C
from tests.tree.test_every_backup_is_copied_off_its_server_before_it_is_released import _offload, chain_of

DAY = 86400
NOW = datetime(2026, 10, 31, 12, 0, 0, tzinfo=timezone.utc)


def _file(name, kind, first=None, last=None, checkpoint=None, diff_base=None):
    return name, kind, C.Coordinates(first=first, last=last, checkpoint=checkpoint, diff_base=diff_base)


def _spared(kept, going):
    return {item: why for item, why in C.still_needed(kept, going)}


def test_a_full_stays_while_a_staying_diff_names_it():
    full = _file("F1", "FULL", 100, 110, checkpoint=100)
    other = _file("F0", "FULL", 50, 60, checkpoint=50)
    diff = _file("D1", "DIFF", 200, 210, checkpoint=200, diff_base=100)

    spared = _spared([diff], [full, other])

    assert list(spared) == ["F1"] and "D1 restores onto it (differential base LSN 100)" in spared["F1"]


def test_a_staying_log_keeps_the_logs_and_the_base_it_rolls_forward_from():
    full = _file("F1", "FULL", 100, 110, checkpoint=100)
    logs = [_file("L1", "LOG", 90, 150), _file("L2", "LOG", 150, 200), _file("L3", "LOG", 200, 250)]

    spared = _spared([logs[2]], [full, logs[0], logs[1]])

    assert sorted(spared) == ["F1", "L1", "L2"]
    assert spared["F1"] == "L3 rolls forward from it"


def test_a_log_whose_chain_reaches_a_staying_base_keeps_nothing_older():
    """A full never breaks the chain: the old full is not needed while a newer one that the logs hold stays."""
    old = _file("F1", "FULL", 100, 110, checkpoint=100)
    new = _file("F2", "FULL", 300, 310, checkpoint=300)
    logs = [_file("L1", "LOG", 90, 200), _file("L2", "LOG", 200, 305), _file("L3", "LOG", 305, 400)]

    assert _spared([new, logs[2]], [old, logs[0], logs[1]]) == {}


def test_of_two_bases_a_log_holds_the_newest_one_stays():
    old = _file("F1", "FULL", 100, 110, checkpoint=100)
    diff = _file("D1", "DIFF", 150, 160, checkpoint=150, diff_base=100)
    log = _file("L1", "LOG", 90, 200)

    spared = _spared([log], [old, diff])

    assert sorted(spared) == ["D1", "F1"], "the diff the log rolls from, and the full the diff restores onto"


def test_a_diff_whose_full_is_not_listed_is_no_base_for_a_log():
    lost = _file("D1", "DIFF", 150, 160, checkpoint=150, diff_base=1)
    full = _file("F1", "FULL", 100, 110, checkpoint=100)
    log = _file("L1", "LOG", 90, 200)

    assert list(_spared([log], [lost, full])) == ["F1"]


def test_a_log_no_base_reaches_keeps_nothing():
    assert _spared([_file("L2", "LOG", 500, 600)], [_file("L1", "LOG", 100, 200), _file("F1", "FULL", 50, 60, 50)]) == {}


def test_every_stripe_of_a_staying_backup_stays():
    stripes = [_file("F1_1_of_2", "FULL", 100, 110, checkpoint=100), _file("F1_2_of_2", "FULL", 100, 110, checkpoint=100)]

    assert list(_spared([stripes[0]], [stripes[1]])) == ["F1_2_of_2"]


def test_a_backup_with_no_lsn_is_kept_and_said():
    spared = _spared([], [_file("F1", "FULL"), _file("L1", "LOG", 10, None)])

    assert sorted(spared) == ["F1", "L1"] and all("carries no LSN" in why for why in spared.values())


def test_an_idle_log_holds_nothing_and_is_never_needed():
    full = _file("F1", "FULL", 100, 110, checkpoint=100)
    idle = _file("L0", "LOG", 150, 150)
    logs = [_file("L1", "LOG", 90, 150), _file("L2", "LOG", 150, 200)]

    assert sorted(_spared([logs[1]], [full, idle, logs[0]])) == ["F1", "L1"]


def _copy(file_id, file_type, ended, **chain):
    return {"file_id": file_id, "file_type": file_type, "database_name": "APPDB", "file_name": f"{file_type}_{file_id}",
            "backup_ended_at": ended, "chain_start": ended, **chain_of(file_type, ended, **chain)}


def test_the_repository_keeps_the_full_a_kept_log_needs_and_lets_the_one_no_one_needs_go():
    """Weekly fulls, a log retention longer than the full's: the oldest kept log rolls forward from a full past its
    window, which stays; the full before that one, which no kept file needs, goes, with the log that held it."""
    rows = [_copy(1, "FULL", "2026-10-01T00:00:00Z"),
            _copy(2, "LOG", "2026-10-05T00:00:00Z", since="2026-09-30T00:00:00Z"),
            _copy(3, "FULL", "2026-10-08T00:00:00Z"),
            _copy(4, "LOG", "2026-10-20T00:00:00Z", since="2026-10-05T00:00:00Z"),
            _copy(5, "FULL", "2026-10-29T00:00:00Z"),
            _copy(6, "LOG", "2026-10-30T00:00:00Z", since="2026-10-20T00:00:00Z")]

    expire, kept = O.expiry_plan(rows, _offload(retention={"FULL": 7 * DAY, "LOG": 14 * DAY}), now=NOW)

    assert sorted(row["file_name"] for row in expire) == ["FULL_1", "LOG_2"]
    assert kept == ["FULL_3: past its retention, kept - LOG_4 rolls forward from it"]


def test_the_repository_keeps_a_copy_with_no_lsn_and_says_so():
    rows = [{**_copy(1, "FULL", "2026-09-01T00:00:00Z"), "chain_last": None},
            _copy(2, "FULL", "2026-10-30T00:00:00Z")]

    expire, kept = O.expiry_plan(rows, _offload(retention={"FULL": DAY}), now=NOW)

    assert expire == [] and kept[0].startswith("FULL_1: past its retention, kept - it carries no LSN")


def _listed(path, kind, finished, first=0, last=0, checkpoint=0, base=0):
    # LSNs as the listing answers them - digits as text, null where absent (output_backup_file_listing): a
    # SQL Server LSN is wider than a 64-bit integer.
    def lsn(value):
        return str(value) if value else None

    return {"path": path, "kind": kind, "database_name": "APPDB", "size_bytes": 1, "finished_at": finished,
            "first_lsn": lsn(first), "last_lsn": lsn(last), "checkpoint_lsn": lsn(checkpoint),
            "differential_base_lsn": lsn(base)}


def test_prune_backups_keeps_what_a_kept_file_needs_by_the_lsns_of_the_headers():
    """``prune-backups`` reads its SQL Server folder through RESTORE HEADERONLY, which gives every file's LSNs."""
    from dbabrain.lib.backupfiles_retention import plan_retention

    files = [_listed("/b/F1.bak", "full", "2026-10-01 00:00:00", 100, 110, 100),
             _listed("/b/F0.bak", "full", "2026-09-01 00:00:00", 50, 60, 50),
             _listed("/b/D1.bak", "diff", "2026-10-28 00:00:00", 200, 210, 200, base=100),
             _listed("/b/F2.bak", "full", "2026-10-30 00:00:00", 300, 310, 300),
             _listed("/b/X.bak", "full", "2026-08-01 00:00:00")]

    plan = plan_retention(files, retention_days=14, now=datetime(2026, 10, 31, 12, 0, 0))

    assert plan["obsolete_paths"] == ["/b/F0.bak"]
    reasons = {row["path"]: row["reason"] for row in plan["keep"]}
    assert reasons["/b/F1.bak"] == ("older than its window, kept - D1.bak restores onto it "
                                    "(differential base LSN 100)")
    assert "carries no LSN" in reasons["/b/X.bak"]


def test_another_engine_s_listing_is_judged_as_before():
    from dbabrain.lib.backupfiles_retention import plan_retention

    files = [{"path": "/b/old", "kind": "full", "database_name": None, "finished_at": "2026-09-01 00:00:00"},
             {"path": "/b/new", "kind": "full", "database_name": None, "finished_at": "2026-10-30 00:00:00"}]

    assert plan_retention(files, retention_days=14, now=datetime(2026, 10, 31, 12, 0, 0))["obsolete_paths"] == ["/b/old"]
