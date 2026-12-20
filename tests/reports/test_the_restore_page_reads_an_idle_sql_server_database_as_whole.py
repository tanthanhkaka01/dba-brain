"""The restore page reads a SQL Server database idle after its base as whole, reaching its newest still log.

The live case of 2026-12-18 (ACME-192-0-2-53, database RPA): a differential at 20:28Z ending at LSN
76000000527000001, the log of 20:43 ending there too, then a log every 15 minutes beginning and ending there. The
page said *diff 20:28, log chain broken - no log holds its LSN 76000000527000001 - read by LSN* and the RPO grew late
for hours, though every log backup ran and nothing had been written: a log backup's last LSN is the next LSN to be
written, so a log ending at the point shows the database still there when it was taken
(``chain_coordinates.still``). On ACME-198-51-100-245 (database A1A) the same until the first write at 00:02Z.

Held here: the day's line says what was read - the logs, to when, and that nothing changed after the diff - the
RPO is measured to the newest still log and no still log is counted as one to apply; activity after the still logs
goes on as a chain; a log going past the point while none holds it is still a break; and the backup page's chain of
a still log is the files before it, its note saying why it is never applied.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from dbabrain.reports import backup_catalog_sections as S
from dbabrain.reports import restore_calendar

POINT = 76000000527000001
FULL = dict(first=76000000500000001, last=76000000500200001, checkpoint=76000000500100001)
DIFF = dict(first=76000000526800001, last=POINT, checkpoint=76000000526800001, diff_base=FULL["checkpoint"])


def _row(file_id: int, kind: str, at: datetime, **chain) -> dict:
    return {"file_id": file_id, "server_id": "ACME-192-0-2-53", "database_name": "RPA", "engine": "sqlserver",
            "file_type": kind, "file_name": f"RPA_{kind}_{file_id}", "ended_at": at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "verdict": "ok", "state": "present", "on_disk": 1, "source_deleted_at": None, "pruned_by": None,
            "offload_state": "verified", "offload_server_id": "REPO", "offload_verified_at": None,
            **{f"chain_{key}": str(value) for key, value in chain.items()}}


def _at(day: int, hour: int, minute: int) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=timezone.utc)


def _rpa() -> list[dict]:
    """The full at 12:00 and its log to the diff's first LSN, the diff at 20:28, the log of 20:43 over the diff's
    range, then 13 logs to 23:58 that begin and end at the diff's last LSN."""
    rows = [_row(1, "FULL", _at(17, 12, 0), **FULL),
            _row(2, "LOG", _at(17, 12, 15), first=FULL["first"], last=DIFF["first"]),
            _row(3, "DIFF", _at(17, 20, 28), **DIFF),
            _row(4, "LOG", _at(17, 20, 43), first=DIFF["first"], last=POINT)]
    for n in range(13):
        rows.append(_row(5 + n, "LOG", _at(17, 20, 58) + timedelta(minutes=15 * n), first=POINT, last=POINT))
    return rows


def _diff_line(rows: list[dict], now: datetime) -> str:
    days = restore_calendar.unit_days(rows, engine="sqlserver", cumulative=True, now=now, offset_minutes=0,
                                      since=date(2026, 12, 1))
    return next(line for line in days[date(2026, 12, 17)]["tip"].splitlines() if line.startswith("diff 20:28"))


def test_an_idle_diff_reads_whole_to_its_newest_still_log_and_says_nothing_changed():
    line = _diff_line(_rpa(), _at(18, 0, 0))

    assert line == ("diff 20:28 + 14 log(s) to 17 Dec 23:58 - no change after the diff until then: each ends at its "
                    "LSN 76000000527000001")


def test_the_rpo_is_measured_to_the_newest_still_log_and_no_still_log_is_one_to_apply():
    point = restore_calendar.recovery_point(_rpa(), engine="sqlserver", cumulative=True)

    assert point["at"] == _at(17, 23, 58) and point["by"] == "log"
    assert point["most_logs"] == 1, "the full's one log; the diff's still logs are never applied"


def test_activity_after_the_still_logs_goes_on_as_the_chain_from_the_log_holding_the_point():
    rows = [*_rpa(), _row(30, "LOG", _at(18, 0, 2), first=POINT, last=POINT + 500000),
            _row(31, "LOG", _at(18, 0, 17), first=POINT + 500000, last=POINT + 900000)]

    assert _diff_line(rows, _at(18, 1, 0)) == "diff 20:28 + 2 log(s) to 18 Dec 00:17"


def test_a_log_past_the_point_while_none_holds_it_breaks_the_chain_after_the_still_logs():
    rows = [*_rpa(), _row(30, "LOG", _at(18, 0, 2), first=POINT + 100000, last=POINT + 500000)]

    assert _diff_line(rows, _at(18, 1, 0)) == ("diff 20:28, log chain broken after 17 Dec 23:58 (no change after the "
                                               "diff until then) - no log holds its LSN 76000000527000001")


def test_the_backup_page_chains_a_still_log_to_the_files_before_it_and_says_it_is_never_applied():
    rows = _rpa()
    still = rows[-1]

    chain = S.build_chains([still], rows)[int(still["file_id"])]

    assert chain["full"]["name"] == "RPA_FULL_1" and [d["name"] for d in chain["diffs"]] == ["RPA_DIFF_3"]
    assert chain["logs"] is None and chain["complete"] and chain["broken"] == ""
    assert chain["note"] == ("RPA_LOG_17 ends at the LSN RPA_DIFF_3 ends at (76000000527000001): nothing was written "
                             "after it until this log was taken - never applied")
