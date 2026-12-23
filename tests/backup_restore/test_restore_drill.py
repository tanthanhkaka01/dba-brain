"""Was a restore actually PROVEN lately - the one question backups cannot answer, judged by one rule (2.7.0.44).

"There is a backup" and "we can restore" are different claims, and only one of them can be tested.
dbabrain.backup_restore runs the drills and the catalog records every one. Three readers used to judge that record three
ways, so on 2026-12-22 one server's restore was *complete*, held to no deadline and failing, on three pages.

The arithmetic is trivial. What these tests pin are the distinctions a naive "age of last success" would flatten, and
whose number each database is held to.
"""

from datetime import datetime, timedelta, timezone

import pytest

from dbabrain.db import restore_drill as rd
from dbabrain.lib import sla_tiers

NOW = datetime(2026, 8, 3, 12, 0, 0, tzinfo=timezone.utc)
POLICY = {"defaults": {"max_age_hours": 168, "never_drilled_status": "WARNING"}}


def _tiers(**assigned: str) -> sla_tiers.TierConfig:
    def tier(name, drill, rto):
        return {"display_name": name, "availability_objective_percent": 99.5, "rpo_objective_minutes": 120,
                "rto_objective_seconds": rto, "restore_drill_max_age_hours": drill, "burn_rate_alerts": "none", "note": ""}

    return sla_tiers.parse_tiers({"tiers": {"T1": tier("T1", 168, 7200), "T2": tier("T2", 720, 28800)}, "tier_assignments": [
        {"server_id": server, "tier": name, "note": ""} for server, name in assigned.items()]})


def _run(database: str, restored: bool, hours_ago: float, *, server: str = "S1", took: float = 600, run: int = 1,
         why: str = "", checked_ok: bool = False) -> dict:
    started = NOW - timedelta(hours=hours_ago)
    return {"run": run, "restore_id": "DRILL", "server_id": server, "database_name": database, "restored": restored,
            "started_at": started, "ended_at": started + timedelta(seconds=took), "duration_seconds": took,
            "checked_ok": checked_ok, "why": why}


def _judge(runs: list[dict], *, held=None, policy=POLICY, tiers=None, rto=None, **asked) -> list[dict]:
    held = sorted({(run["server_id"], run["database_name"]) for run in runs}) if held is None else held
    return rd.evaluate(runs, rule=rd.DrillRule(policy=policy, tiers=tiers, rto_target_seconds=rto), held=held, now=NOW, **asked)


def _one(*runs: dict, **more) -> dict:
    [verdict] = _judge(list(runs), **more)
    return verdict


# --------------------------------------------------------------------------- the answers


def test_a_recent_successful_drill_is_proven():
    verdict = _one(_run("SALESDB_Prod", True, 11))
    assert (verdict["state"], verdict["status"], verdict["ageHours"]) == ("proven", "OK", 11.0)


def test_a_drill_older_than_its_deadline_is_a_warning_and_past_twice_it_no_evidence():
    assert (_one(_run("APPDB", True, 200))["state"], _one(_run("APPDB", True, 200))["status"]) == ("stale", "WARNING")
    assert (_one(_run("APPDB", True, 1031))["state"], _one(_run("APPDB", True, 1031))["status"]) == ("stale", "CRITICAL")
    assert _one(_run("APPDB", True, 200))["reason"] == "last restored 8d ago; one is asked every 7d"


def test_never_restored_is_not_the_same_as_never_drilled():
    """2.7.0.45: the store's own backup was tried nine times and read *not drilled yet*, as if nobody had got to it."""
    tried = _one(_run("STORE", False, 100, run=1), _run("STORE", False, 5, run=2, why="no space left on /restore"))
    assert (tried["state"], tried["status"], tried["ageHours"], tried["attempts"]) == ("never_restored", "CRITICAL", None, 2)
    assert "never restored with success: 2 drills, all failed" in tried["reason"]
    assert "no space left on /restore" in tried["reason"], "and why the newest one did"

    untried = _one(held=[("S1", "NEW_DB")])
    assert (untried["state"], untried["status"]) == ("never_drilled", "WARNING")
    assert "no drill of it has run" in untried["reason"] and "failed" not in untried["reason"]


def test_what_a_database_nobody_restored_is_worth_is_stated_and_never_assumed():
    stricter = {"defaults": {**POLICY["defaults"], "never_drilled_status": "CRITICAL"}}
    assert _one(held=[("S1", "NEW_DB")], policy=stricter)["status"] == "CRITICAL"
    with pytest.raises(ValueError, match="never_drilled_status"):
        _one(held=[("S1", "NEW_DB")], policy={"defaults": {"max_age_hours": 168}})


def test_a_newer_failure_is_not_covered_by_an_older_success():
    """Exactly when somebody believes they are protected and is not."""
    verdict = _one(_run("SALESDB_Prod", True, 20), _run("SALESDB_Prod", False, 2, why="tail-log missing"))
    assert (verdict["state"], verdict["status"], verdict["lastAttemptStatus"]) == ("failing", "CRITICAL", "FAILED")
    assert "the last restore failed" in verdict["reason"] and "tail-log missing" in verdict["reason"]
    assert "last restored 20h ago" in verdict["reason"], "and what is still proven, as of when"


def test_an_older_failure_does_not_spoil_a_newer_success():
    assert _one(_run("SALESDB_Prod", False, 200), _run("SALESDB_Prod", True, 5))["status"] == "OK"


def test_a_run_that_checked_its_database_and_then_ended_in_error_is_told_apart_and_not_called_a_success():
    """Run 21577: restored, checked, and refused by its own answer's declaration. ``catalog-correct-run`` is the
    operator's way to correct the row; the verdict reads what the row says and names it."""
    verdict = _one(_run("STORE", False, 5, run=21577, why="DeclarationError: ...", checked_ok=True))
    assert verdict["state"] == "never_restored" and verdict["checkedOk"] == [21577]
    assert "run 21577 had checked its database before ending in error" in verdict["reason"]


def test_a_drill_slower_than_its_objective_is_proven_and_late():
    verdict = _one(_run("SALESDB", True, 5, took=9000), rto=7200)
    assert (verdict["state"], verdict["status"]) == ("slow", "WARNING")
    assert "9,000s, which exceeds target 7200s" in verdict["reason"]


# --------------------------------------------------------------------------- whose number


def test_each_database_is_held_to_its_servers_tier():
    runs = [_run("DB", True, 240, server="CRIT"), _run("DB", True, 240, server="STD")]
    found = {one["server_id"]: one for one in _judge(runs, tiers=_tiers(CRIT="T1", STD="T2"))}
    assert (found["CRIT"]["status"], found["CRIT"]["maxAgeHours"], found["CRIT"]["tier"]) == ("WARNING", 168, "T1")
    assert (found["STD"]["status"], found["STD"]["maxAgeHours"], found["STD"]["tier"]) == ("OK", 720, "T2")


def test_a_databases_own_override_wins_over_its_tier():
    policy = {**POLICY, "overrides": [{"database_name": "app_archive", "max_age_hours": 2000}]}
    assert _one(_run("APP_ARCHIVE", True, 1000), policy=policy, tiers=_tiers(S1="T1"))["status"] == "OK"


def test_a_server_in_no_tier_is_not_judged_and_says_so():
    verdict = _one(_run("NEW_DB", True, 9000), tiers=_tiers())
    assert (verdict["state"], verdict["status"]) == ("not_judged", "NOT_JUDGED")
    assert "S1 is in no tier" in verdict["reason"]


def test_with_no_policy_file_nothing_is_judged_by_a_number_nobody_stated():
    assert _one(_run("DB", True, 9000), policy={})["status"] == "NOT_JUDGED"


def test_a_retired_database_is_not_judged_however_old_its_last_success():
    policy = {**POLICY, "overrides": [{"database_name": "ARCHIVE_BK", "required": False}]}
    verdicts = _judge([_run("archive_bk", True, 1255), _run("SALESDB_Prod", True, 11)], policy=policy)
    assert {one["database_name"]: one["status"] for one in verdicts} == {"archive_bk": "NOT_REQUIRED", "SALESDB_Prod": "OK"}
    assert rd.summarize(verdicts)["databases"] == 1


def test_the_deadline_can_be_asked_with_a_different_number():
    """The request object carries it, so a caller can ask a different question without editing config."""
    run = _run("SALESDB_Prod", True, 100)
    assert _one(run, override_hours=168)["status"] == "OK"
    assert _one(run, override_hours=6)["status"] == "CRITICAL"


# --------------------------------------------------------------------------- what is judged


def test_two_servers_with_one_database_name_are_two_drills():
    """Keyed by name alone, one server's success covered another's failure (audit 2026-11-05, D3)."""
    verdicts = _judge([_run("SALES", True, 10, server="S1"), _run("SALES", False, 5, server="S2")])
    assert {one["server_id"]: one["status"] for one in verdicts} == {"S1": "OK", "S2": "CRITICAL"}


def test_a_name_compares_without_case_and_a_database_no_backup_is_held_of_is_not_this_rules():
    runs = [_run("paydb_prod", True, 10), _run("GONE", True, 9000)]
    [verdict] = _judge(runs, held=[("S1", "PAYDB_PROD")])
    assert (verdict["database_name"], verdict["state"]) == ("PAYDB_PROD", "proven")


def test_a_server_switched_off_or_out_of_the_register_has_nothing_to_prove():
    verdicts = _judge([_run("DB", False, 5, server="RETIRED"), _run("DB", True, 5, server="S1")], servers=["s1"])
    assert [one["server_id"] for one in verdicts] == ["S1"]


def test_the_worst_verdict_is_listed_first_and_is_the_summarys():
    verdicts = _judge([_run("GOOD", True, 5), _run("STALE", True, 200), _run("DEAD", False, 1)])
    assert [one["status"] for one in verdicts] == ["CRITICAL", "WARNING", "OK"]
    assert rd.summarize(verdicts) == {"databases": 3, "compliant": 1, "warning": 1, "critical": 1, "not_judged": 0,
                                      "status": "CRITICAL"}
