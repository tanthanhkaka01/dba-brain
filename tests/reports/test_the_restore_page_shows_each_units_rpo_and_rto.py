"""The restore page shows each unit's RPO and RTO, and the objectives apart from them (2.1, 1.568).

The operator, 2026-12-11 (translated): *the restore page has no RTO, RPO - each database on its own, SALES_PROD how
much, and the instance's total*; then *RPO is not what the catalog measured, it is the log backup's config - 900s for
SALES*; *count the copy and the decryption from the repository too*; *max = full + diff + log / files x the most files*;
*with two of five databases in SIMPLE, show them apart*; *these RPO, RTO are the drill's - the objective can differ*;
*RTO to the databases being back is fine, but show how long the check took and the clearing of the files*; and *no
hard-coding: run another drill, change the config, and the next report follows*. A page that reads its RPO off the
catalog, leaves out the copy or mixes the objective into the measurement tells the reader a recovery is faster or
safer than it is - which is the one thing an RPO/RTO line must not do.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from dbabrain.lib import backup_policy, time_window
from dbabrain.lib import chain_coordinates
from dbabrain.reports import backup_restore_report as report

NOW = datetime(2026, 12, 11, 6, 0, tzinfo=timezone.utc)


def _row(kind: str, at: str, database: str, **chain) -> dict:
    return {**dict.fromkeys(chain_coordinates.COLUMNS), "file_type": kind, "ended_at": at, "verdict": "ok", "offload_state": "verified",
            "engine": "sqlserver", "database_name": database,
            **{f"chain_{key}": str(value) for key, value in chain.items()}}


def _pos(at: str) -> int:
    """The LSN at a moment: a chain is read by its LSNs only (2.5.0.1), so the rows carry them as a catalog does."""
    return int(datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp()) * 1000


def _window(**fields) -> time_window.TimeWindow:
    return time_window.window_of({"time_window": fields})


def _limits(monkeypatch):
    # The policy's numbers, as backup_policy.json states them for a log (warn 1.5 h, critical 2 h) and a data backup.
    monkeypatch.setattr(backup_policy, "rpo_limits",
                        lambda policy, *, server_id, database, has_log: (1.5, 2.0) if has_log else (30.0, 48.0))


def _units(full_and_logs: str, simple: str) -> list:
    full = "2026-12-11T01:00:00Z"
    ends = [f"2026-12-11T0{h}:{m}:00Z" for h in (1, 2, 3, 4, 5) for m in ("15", "30", "45")]
    # Each log begins where the one before ends, the first at the full's last LSN.
    logs = [_row("LOG", at, full_and_logs, first=_pos(before), last=_pos(at)) for before, at in zip([full, *ends], ends)]
    rows = {full_and_logs: [_row("FULL", full, full_and_logs, first=_pos(full) - 2, last=_pos(full),
                                 checkpoint=_pos(full) - 1), *logs],
            simple: [_row("FULL", "2026-12-10T22:00:00Z", simple)]}
    return [(name, "sqlserver", True, rows[name]) for name in sorted(rows)]


SCHEDULE = [
    {"backup_id": "S1_FULL", "job": "full", "databases": None, "log": False, "window": _window(repeat_interval=86400)},
    {"backup_id": "S1_LOG", "job": "log", "databases": None, "log": True, "window": _window(repeat_interval=900)},
]


def test_the_rpo_is_the_longest_gap_the_configured_schedules_allow():
    assert time_window.longest_gap_seconds([_window(repeat_interval=900)]) == 900
    weekly_full = _window(repeat_interval=72000, from_hour=1, to_hour=5, weekdays=[3])
    diff = _window(repeat_interval=72000, from_hour=3, to_hour=6, weekdays=[1, 2, 4, 5, 6, 7])
    assert time_window.longest_gap_seconds([weekly_full, diff]) == 26 * 3600, "Wednesday 01:00 to Thursday 03:00"
    assert time_window.longest_gap_seconds([_window(repeat_interval=331200, from_hour=2, to_hour=4)]) == 4 * 86400
    assert time_window.longest_gap_seconds([None]) is None, "no schedule: no configured RPO"


def test_a_database_without_logs_is_not_given_the_log_jobs_rpo_and_the_instance_shows_both_apart(monkeypatch):
    _limits(monkeypatch)
    head, lines = report._objectives("S1", _units("APP", "SIMPLE_DB"), {}, now=NOW, minutes=0, policy={},
                                     objective=(7200.0, ""), schedule=SCHEDULE)
    assert ">RPO 900s<" in lines["APP"] and ">RPO 86,400s<" in lines["SIMPLE_DB"]
    assert "RPO 900s: APP · 86,400s: SIMPLE_DB" in head
    assert "Objective RPO 7,200s (log) / 172,800s (no log) · RTO 7,200s" in head, "the objectives, in a badge apart"
    assert "RTO" not in lines["APP"], "never restored: no RTO at all"


def test_the_numbers_follow_the_config_and_say_when_none_covers_a_database(monkeypatch):
    _limits(monkeypatch)
    hourly = [{**SCHEDULE[1], "window": _window(repeat_interval=3600)}, SCHEDULE[0]]
    _head, lines = report._objectives("S1", _units("APP", "SIMPLE_DB"), {}, now=NOW, minutes=0, policy={},
                                      objective=(7200.0, ""), schedule=hourly)
    assert ">RPO 3,600s<" in lines["APP"], "a changed schedule is the next page's RPO"
    _head, lines = report._objectives("S1", _units("APP", "SIMPLE_DB"), {}, now=NOW, minutes=0, policy={},
                                      objective=(7200.0, ""), schedule=[])
    assert "RPO - now" in lines["APP"] and "no active backup job in restore_config.json covers it" in lines["APP"]


def _drill() -> list[dict]:
    """One restore of two databases: the job began at 00:30, its run row (after the copy) at 01:00."""
    common = {"restore_run_id": 7, "restore_id": "S1_TO_LAB", "source_server_id": "S1", "target_server_id": "LAB",
              "started_at": "2026-12-11T01:00:00Z", "ended_at": "2026-12-11T01:30:00Z",
              "job_started_at": "2026-12-11T00:30:00Z", "copy_seconds": 1800.0, "run_bytes": 1000.0, "check_seconds": 600.0,
              "clear_seconds": 60.0}
    return [
        {**common, "database_name": "APP", "online_at": "2026-12-11T01:10:00Z", "full_seconds": 300.0,
         "diff_seconds": 180.0, "log_seconds": 120.0, "logs": 2, "db_bytes": 900.0},
        {**common, "database_name": "SIMPLE_DB", "online_at": "2026-12-11T01:12:00Z",
         "full_seconds": 120.0, "diff_seconds": 0.0, "log_seconds": 0.0, "logs": 0, "db_bytes": 100.0},
    ]


def test_the_rto_counts_the_copy_from_the_repository_and_shares_it_by_bytes(monkeypatch):
    _limits(monkeypatch)
    runs = report._online_runs(_drill(), "S1")
    assert runs[7]["copy"] == 1800.0, "00:30 to 01:00: the copy and decryption before the run row"
    head, lines = report._objectives("S1", _units("APP", "SIMPLE_DB"), runs, now=NOW, minutes=0, policy={},
                                     objective=(7200.0, ""), schedule=SCHEDULE)
    assert re.search(r">RTO 2,520s[ <(]", head), "the copy (1,800s) and the last database back 12 minutes after it"
    # APP: 90% of the copy (1,620s) and its own 10 minutes; SIMPLE_DB: 10% (180s) and the 2 minutes after APP.
    assert re.search(r">RTO 2,220s[ <(]", lines["APP"]) and re.search(r">RTO 300s[ <(]", lines["SIMPLE_DB"])


def test_the_check_and_the_clearing_after_the_restore_are_shown_beside_the_rto_not_in_it(monkeypatch):
    _limits(monkeypatch)
    head, _lines = report._objectives("S1", _units("APP", "SIMPLE_DB"), report._online_runs(_drill(), "S1"),
                                      now=NOW, minutes=0, policy={}, objective=(7200.0, ""), schedule=SCHEDULE)
    assert "check 600s · clear files 60s · job 3,600s" in head
    assert re.search(r">RTO 2,520s[ <(]", head), "the RTO stops when the databases are back"


def test_the_rto_range_is_the_copy_full_and_diff_up_to_the_most_logs_after_one_base():
    parts = {"copy": 100.0, "full": 50.0, "diff": 30.0, "logs": 20.0, "n": 4}
    predicted = report._predict(parts, most_logs=96)
    assert predicted["low"] == 180.0, "a failure right after a base: no log to apply"
    assert predicted["high"] == 180.0 + 5.0 * 96, "every log since the base, at the measured average"
    assert report._predict(None, most_logs=96) is None
