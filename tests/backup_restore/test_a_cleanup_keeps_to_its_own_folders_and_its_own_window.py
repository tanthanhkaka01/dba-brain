"""A backup cleanup deletes only what its entry put there, and keeps exactly the window it was given.

Two retention gaps (review 0.25.0, B4.2 and B4.4):

* **The restore target's cleanup recursed its whole import root.** Every `*.bak` / `*.trn` under it
  past the retention went - so a root set one level too high, onto the target host's own backup or
  data directory, had the host's own backups deleted. The guard only refused a root that was the
  source or one component deep, so `/data` passed. Now a cleanup touches only
  `<root>/<a mapped database>/`, where the copy writes; an entry that maps none needs a root three
  levels below `/`.
* **A retention under a day became 14 days.** The planner reasoned in whole days, so 7200 s was
  0 days and the caller replaced 0 with the 14-day default - a two-hour lab retention kept two
  weeks of backups, and the lab disk filled. The planner takes the seconds now.
"""

from __future__ import annotations

from datetime import datetime, timedelta


from dbabrain.lib.backupfiles_retention import plan_retention


def _file(kind: str, hours_ago: float) -> dict:
    finished = datetime.now() - timedelta(hours=hours_ago)
    return {"path": f"/b/{kind.upper()}/{kind}_{int(hours_ago * 60)}.bak", "kind": kind,
            "database_name": "db", "size_bytes": 1,
            "finished_at": finished.strftime("%Y-%m-%d %H:%M:%S")}


# An old chain (30 h) and a new one (1 h): under two hours the old chain is obsolete.
FILES = [_file("full", 30), _file("log", 29), _file("full", 1), _file("log", 0.5)]


def test_a_two_hour_retention_is_two_hours_not_fourteen_days():
    two_hours = plan_retention(FILES, retention_seconds=7200)
    fourteen_days = plan_retention(FILES, retention_days=14)

    assert two_hours["window"] == "7200-second"
    assert {row["path"] for row in two_hours["obsolete"]} == {FILES[0]["path"], FILES[1]["path"]}
    assert fourteen_days["obsolete"] == []


def test_whole_days_read_as_before():
    plan = plan_retention(FILES, retention_seconds=8 * 86400)

    assert plan["window"] == "8-day" and plan["retention_days"] == 8
