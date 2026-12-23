"""The server page's verdict says a damaged backup and an OS nobody watches - not only the metrics (2.4.0.2).

The operator, 2026-12-18 (translated): *this DB, this OS, disk E or something has a serious error but the report is not
showing it?* A server read HEALTHY: a LOG backup on its failing USB disk was marked ``damaged`` and its chain
broken, its OS collector (``cmd``) was switched off, and its disk's bad-block events reached no tile. The verdict counted
metric rows only, and none of the three is one.

The operator's answers to the plan: a damaged file holds the server CRITICAL while the window it broke is inside the
entry's restore window (Q1); an unwatched OS is a WARNING, no new state (Q2). The disk's own storage signal is on
the Disk space tile since 2.5 - test_which_metric_belongs_to_which_tile_is_configuration.py.
"""

from __future__ import annotations

from datetime import datetime, timezone

from dbabrain.lib import integrity, target_flags
from dbabrain.lib.restore import position_chain
from dbabrain.reports import backup_catalog_sections as S
from dbabrain.reports import server_health as H

NOW = int(datetime(2026, 12, 18, 6, 0, tzinfo=timezone.utc).timestamp())
DAY = 86400
WHY = "Data error (cyclic redundancy check)."


#: Each file's LSNs by its id - the window a lost log breaks is read by them only (2.5.0.4).
LSN = {2: (300, 400), 3: (500, 600), 4: (100, 200)}


def _file(file_id, kind, started, *, damaged=False, repo=False, backup_id="SALES_LOG_ENTRY"):
    return {"file_id": file_id, "backup_id": backup_id, "server_id": "S1", "engine": "sqlserver",
            "database_name": "SALES", "file_name": f"SALES_{kind}_{file_id}", "file_type": kind,
            "backup_started_at": started, "verdict": "ok",
            "state": integrity.DAMAGED_STATE if damaged else "present",
            "offload_state": "verified" if repo else None,
            "damaged_at": "2026-12-18T01:50:46Z" if damaged else None, "damaged_why": WHY if damaged else None,
            "chain_first": LSN[file_id][0], "chain_last": LSN[file_id][1], "chain_checkpoint": LSN[file_id][0]}


def _reach(seconds, backup_id="SALES_LOG_ENTRY"):
    return [{"backup_id": backup_id, "pitr_reach_seconds": seconds}]


def _breaks(damaged, rows, retention, *, now):
    """The files' loss as the restore's own procedure says it, then what the page keeps of it."""
    return S.damaged_breaks(position_chain.damage([row["file_id"] for row in damaged], rows, []), retention, now=now)


LOG = _file(2, "LOG", "2026-12-17T12:41:38Z", damaged=True)


def test_a_damaged_log_whose_next_full_began_inside_the_reach_holds_the_server_critical():
    full = _file(3, "FULL", "2026-12-17T20:28:54Z")

    [item] = _breaks([LOG], [LOG, full], _reach(7 * DAY), now=NOW)

    assert item["file"] == "SALES_LOG_2" and item["why"] == WHY
    assert item["gap"].endswith("to 2026-12-17T20:28:54Z can be restored - SALES_FULL_3, the next full or "
                                "differential, starts it again")


def test_once_the_broken_window_has_left_the_reach_it_is_history():
    full = _file(3, "FULL", "2026-12-17T20:28:54Z")

    assert _breaks([LOG], [LOG, full], _reach(3600), now=NOW) == []


def test_with_no_full_since_the_window_is_still_open_and_stays_critical():
    assert len(_breaks([LOG], [LOG], _reach(3600), now=NOW)) == 1


def test_a_damaged_file_whose_repository_copy_is_verified_breaks_nothing():
    carried = _file(2, "LOG", "2026-12-17T12:41:38Z", damaged=True, repo=True)

    assert _breaks([carried], [carried], _reach(7 * DAY), now=NOW) == []


def test_a_damaged_log_that_held_no_change_loses_nothing_and_holds_no_verdict():
    """2.5.0.4: its first and last LSN are the same - every point in time is still reached without it. The backup page
    still says the file DAMAGED, and the disk it lies on is the OS collector's to say."""
    empty = {**LOG, "chain_last": LOG["chain_first"]}

    assert _breaks([empty], [empty], _reach(7 * DAY), now=NOW) == []


def test_a_damaged_log_with_no_lsn_stays_critical_for_nothing_proves_its_chain_whole():
    blank = {**LOG, "chain_first": None, "chain_last": None}

    [item] = _breaks([blank], [blank], _reach(3600), now=NOW)

    assert "has no LSN in the catalog" in item["gap"]


def test_a_damaged_full_counts_while_it_is_inside_the_reach():
    full = _file(4, "FULL", "2026-12-17T01:00:00Z", damaged=True)

    assert len(_breaks([full], [full], _reach(7 * DAY), now=NOW)) == 1
    assert _breaks([full], [full], _reach(DAY), now=NOW) == []


def test_an_entry_that_states_no_reach_keeps_its_damaged_file_and_says_so():
    full = _file(3, "FULL", "2026-12-17T20:28:54Z")

    [item] = _breaks([LOG], [LOG, full], [], now=NOW)

    assert item["reach"] is None
    assert H.damaged_said(item).endswith("; its entry states no point-in-time reach")


def test_the_backup_tile_is_critical_over_a_damaged_file_whatever_the_policy_says():
    [item] = _breaks([LOG], [LOG], _reach(DAY), now=NOW)
    policy = {"databases": [{"database": "SALES"}], "summary": {"status": "OK", "compliant": 3, "eligible": 3}}

    tile = H._backup_area_state(policy, damaged=[item])

    assert tile["status"] == "CRITICAL" and tile["value"] == "1 damaged"
    assert tile["detail"].startswith(f"SALES_LOG_2 (SALES, LOG) damaged on its server at 2026-12-18T01:50:46Z: {WHY}")
    assert tile["detail"].endswith("policy: 3/3 compliant")


def _series(code, item, last, *, status="OK", unit="ms", at=NOW - 60):
    return {"code": code, "item": item, "label": code, "unit": unit, "status": status, "numeric": True,
            "static": False, "last": last, "lastText": str(last), "message": "", "lastAt": at,
            "points": [[at, last, status]]}


FRESH = [_series("OS_CPU_USAGE", "cpu_usage", 12.0, unit="percent")]


def test_a_damaged_backup_makes_the_verdict_critical_even_on_a_stale_page():
    findings = H.build_findings(damaged=_breaks([LOG], [LOG], _reach(DAY), now=NOW))

    fresh = H.build_health(FRESH, [], now=NOW, findings=findings)
    stale = H.build_health([], [], now=NOW, findings=findings)

    assert (fresh["status"], fresh["critical"]) == ("CRITICAL", 1)
    assert stale["status"] == "CRITICAL" and stale["findings"][0]["area"] == "backup"


def _collection(**metrics):
    return {"off": False, "collectorsOff": [{"collector": name, "since": "2026-12-01T00:00:00Z", "reason": "noisy"}
                                            for name in metrics.get("off", [])]}


def test_an_os_collector_switched_off_is_a_warning_in_the_verdict_with_since_and_reason():
    unwatched = H.os_unwatched(_collection(off=[target_flags.OS_COLLECTOR_TYPE]),
                               os_collector=target_flags.OS_COLLECTOR_TYPE)

    health = H.build_health(FRESH, [], now=NOW, findings=H.build_findings(unwatched=unwatched))

    assert (health["status"], health["warning"]) == ("WARNING", 1)
    assert health["findings"][0]["text"] == ("OS not watched - the cmd collector is switched off, "
                                             "since 2026-12-01T00:00:00Z, reason: noisy")


def test_metrics_switched_off_is_unwatched_and_a_retired_or_sql_only_switch_is_not():
    off = {"off": True, "scope": "all", "since": "", "reason": ""}
    retired = {"off": True, "scope": "server", "since": "", "reason": ""}
    os_type = target_flags.OS_COLLECTOR_TYPE

    assert H.unwatched_said(H.os_unwatched(off, os_collector=os_type)) == (
        "OS not watched - metrics are switched off (metrics.enabled: false), date not recorded, no reason recorded")
    assert H.os_unwatched(retired, os_collector=os_type) == {}
    assert H.os_unwatched(_collection(off=["sql"]), os_collector=os_type) == {}
    assert H.os_unwatched({}, os_collector=os_type) == {}


def test_an_os_only_server_with_its_os_off_is_not_healthy():
    unwatched = H.os_unwatched(_collection(off=[target_flags.OS_COLLECTOR_TYPE]),
                               os_collector=target_flags.OS_COLLECTOR_TYPE)

    health = H.build_health(FRESH, [], now=NOW, findings=H.build_findings(unwatched=unwatched))

    assert health["status"] != "HEALTHY"


def test_each_tile_that_reads_the_os_says_it_is_not_watched_and_an_engine_tile_does_not():
    unwatched = H.os_unwatched(_collection(off=[target_flags.OS_COLLECTOR_TYPE]),
                               os_collector=target_flags.OS_COLLECTOR_TYPE)

    areas = {a["key"]: a for a in H.build_areas(FRESH, db_type="sqlserver", unwatched=unwatched)}

    assert areas["cpu"]["unwatched"].startswith("OS not watched - the cmd collector is switched off")
    assert "unwatched" not in areas["blocking"]
