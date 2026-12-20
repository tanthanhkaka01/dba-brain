"""The Blocking tile counts sessions that block or are blocked, never sessions merely holding a lock.

LOCK_TRANSACTION_HOLDERS writes one ``holders_summary`` row at LOGGING: how many sessions hold any lock
at all, which on a busy store is a dozen at every moment and means nothing. The tile took that row as
its headline and the store's page read "Blocking: 12 session(s)" under a rule of "CRITICAL >= 10
blocked" while LOCK_BLOCKING_SESSIONS found no blocked session (ORD 559, 2026-12-16). A holder that
does block someone, or holds an old transaction, has a row of its own - that one belongs on the tile.
"""

from __future__ import annotations

from dbabrain.reports.server_health import build_areas


def _series(code, item, last, *, unit="", status="OK", text=""):
    return {"code": code, "item": item, "label": code, "unit": unit, "status": status,
            "numeric": last is not None, "static": False, "last": last,
            "lastText": text or ("" if last is None else str(last)), "message": "",
            "lastAt": 1760600000, "points": [[1760600000, last, status]]}


#: The page's own freshness: both lock metrics ran on time - LOCK_BLOCKING_SESSIONS finding nobody.
RAN = {"metrics": [{"code": "LOCK_BLOCKING_SESSIONS", "state": "OK"},
                   {"code": "LOCK_TRANSACTION_HOLDERS", "state": "OK"}]}


def _blocking(series):
    return {area["key"]: area for area in build_areas(series, freshness=RAN)}["blocking"]


SUMMARY = _series("LOCK_TRANSACTION_HOLDERS", "holders_summary", 12, unit="session(s)", status="LOGGING")


def test_a_count_of_lock_holders_is_not_shown_as_blocking():
    area = _blocking([SUMMARY])
    assert (area["status"], area["value"]) == ("OK", "none found"), area


def test_a_holder_that_blocks_someone_is_still_on_the_tile():
    blocker = _series("LOCK_TRANSACTION_HOLDERS", "pid=3574092", 12, unit="lock(s)", status="WARNING")
    area = _blocking([SUMMARY, blocker])
    assert area["status"] == "WARNING"
    assert "pid=3574092" in str(area.get("source") or area), area
