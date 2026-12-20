"""Switching a scheduled job off, and the four ways that must not go wrong.

`disable-job` exists because of `OptimizeIndex_Weekly`: five collapses of 192.0.2.115 in nine
weeks, and every time the only
way to stop the next run was to reach a workstation and untick a box.

What these tests hold:

* **The right statement reaches the right engine.** A job is one of the few dangerous objects all
  three engines have, and they disagree about what it is — Agent, DBMS_SCHEDULER, the older
  DBMS_JOB, pg_cron. Sending SQL Server's `sp_update_job` to Oracle fails loudly, but sending a
  DBMS_SCHEDULER call for a name that DBMS_JOB actually owns fails *quietly*: `ORA-27475` looks
  like a typo rather than a wrong mechanism.
* **The gate holds.** Nothing runs without `confirm`, and `dry_run` runs nothing at all.
* **An already-disabled job is OK, not FAIL.** The desired state is the actual state; a retry
  after a Telegram timeout must not read as an error.
* **A missing job changes nothing** and says what is actually there.
"""

from __future__ import annotations

import pytest

from dbabrain.common import db_catalog, job_control


def _jobs(*rows):
    return {"server_id": "ACME-192-0-2-115", "db_type": "sqlserver", "ip": "192.0.2.115",
            "credential_name": "", "jobs": list(rows), "count": len(rows),
            "enabled_count": sum(1 for r in rows if r["enabled"]),
            "disabled_hidden": 0, "note": ""}


def _job(name="OptimizeIndex_Weekly", *, enabled=True, source="agent", owner="sa"):
    return {"name": name, "enabled": enabled, "category": "Maintenance", "owner": owner,
            "description": "", "source": source}


@pytest.fixture
def executed(monkeypatch):
    """Record the SQL `disable_job` would run, and pretend it succeeded."""
    seen: dict = {}

    def fake_run_sql(request):
        seen.clear()
        seen.update(request)
        return {"columns": [], "rows": [], "row_count": 0}

    monkeypatch.setattr(job_control.sql_run, "run_sql", fake_run_sql)
    return seen


def _listing(monkeypatch, data):
    monkeypatch.setattr(db_catalog, "list_jobs", lambda request: data)


def _request(**overrides):
    base = {"target": "ACME-192-0-2-115", "job_name": "OptimizeIndex_Weekly",
            "confirm": True, "assume_yes": True, "reason": "test"}
    base.update(overrides)
    return base


# --- the statement per engine ------------------------------------------------------------

def test_sqlserver_disables_through_the_agent(monkeypatch, executed):
    _listing(monkeypatch, _jobs(_job()))

    job_control.disable_job(_request())

    assert "sp_update_job" in executed["sql_text"]
    assert "@enabled = 0" in executed["sql_text"]
    assert executed["database_name"] == "msdb"       # sysjobs lives in msdb, not the user database
    assert executed["commit"] is True


def test_oracle_scheduler_job_uses_dbms_scheduler_naming_its_owner(monkeypatch, executed):
    """A bare name is resolved in the login's own schema: a DBA login reached nobody else's job (ORA-27476).
    Named with its owner it is the job list-jobs showed (ORD 516, E5 - proven on the Oracle 23ai lab)."""
    data = _jobs(_job("NIGHTLY_STATS", source="scheduler", owner="APPUSER"))
    data["db_type"] = "oracle"
    _listing(monkeypatch, data)

    job_control.disable_job(_request(job_name="NIGHTLY_STATS"))

    assert executed["sql_text"] == """BEGIN DBMS_SCHEDULER.DISABLE('"APPUSER"."NIGHTLY_STATS"'); END;"""


def test_an_old_dbms_job_uses_broken_not_the_scheduler(monkeypatch, executed):
    """The quiet failure this guards: DBMS_SCHEDULER.DISABLE on a DBMS_JOB name raises ORA-27475,
    which reads like a typo rather than the wrong mechanism. This estate still runs 8i/9i hosts."""
    data = _jobs(_job("DBMS_JOB:42", source="dbms_job", owner="LTR"))
    data["db_type"] = "oracle"
    _listing(monkeypatch, data)

    job_control.disable_job(_request(job_name="DBMS_JOB:42"))

    assert executed["sql_text"] == "BEGIN DBMS_JOB.BROKEN(42, TRUE); END;"


def test_postgresql_disables_the_pg_cron_row(monkeypatch, executed):
    data = _jobs(_job("vacuum_nightly", source="pg_cron", owner="postgres"))
    data["db_type"] = "postgresql"
    _listing(monkeypatch, data)

    job_control.disable_job(_request(job_name="vacuum_nightly"))

    assert executed["sql_text"] == (
        "UPDATE cron.job SET active = false WHERE jobname = 'vacuum_nightly';")


# --- the gate ----------------------------------------------------------------------------

def test_dry_run_executes_nothing(monkeypatch, executed):
    _listing(monkeypatch, _jobs(_job()))

    report = job_control.disable_job(_request(dry_run=True, confirm=False))

    assert executed == {}
    assert report["status"] == "OK"
    assert any(gate["name"] == "dry-run" for gate in report["gates"])


def test_without_confirmation_nothing_runs(monkeypatch, executed):
    _listing(monkeypatch, _jobs(_job()))

    report = job_control.disable_job(
        {"target": "ACME-192-0-2-115", "job_name": "OptimizeIndex_Weekly"})

    assert executed == {}
    assert report["status"] == "FAIL"


# --- states that are not failures ---------------------------------------------------------

def test_an_already_disabled_job_is_ok_and_changes_nothing(monkeypatch, executed):
    """A retry after a Telegram timeout must not look like an error."""
    _listing(monkeypatch, _jobs(_job(enabled=False)))

    report = job_control.disable_job(_request())

    assert executed == {}
    assert report["status"] == "OK"
    assert "already disabled" in report["gates"][0]["detail"]


def test_a_missing_job_changes_nothing_and_says_what_is_there(monkeypatch, executed):
    _listing(monkeypatch, _jobs(_job("Backup_Log"), _job("CommandLog Cleanup")))

    report = job_control.disable_job(_request(job_name="Typo_Job"))

    assert executed == {}
    assert report["status"] == "FAIL"
    assert "2 job(s)" in report["gates"][0]["detail"]


def test_the_reply_warns_that_a_running_job_is_not_stopped(monkeypatch, executed):
    """Disabling affects the schedule, not the execution in flight — the difference an operator
    watching a volume fill needs stated, not implied."""
    _listing(monkeypatch, _jobs(_job()))

    report = job_control.disable_job(_request())

    running = next(g for g in report["gates"] if g["name"] == "running")
    assert "NOT stopped" in running["detail"]


# --- input refusal -------------------------------------------------------------------------

@pytest.mark.parametrize("bad", ["", "  ", "job'; DROP TABLE x--", "a" * 200])
def test_a_name_that_is_not_a_plain_job_name_is_refused(bad):
    with pytest.raises(job_control.JobControlError):
        job_control.disable_job(_request(job_name=bad))


def test_an_unknown_engine_is_refused_by_name():
    with pytest.raises(job_control.JobControlError, match="does not know engine"):
        job_control._disable_statement("db2", "whatever", "")


# --- MySQL events (ORD 516, E5 - 2026-12-08) --------------------------------------------------------------------
# On the MySQL 8.4 lab a bare `ALTER EVENT ... DISABLE` run by root made root the definer of an event that
# `ord516_noproc@%` defined: from then on it would have run with root's rights. The statement restates it.
def test_a_mysql_event_is_disabled_keeping_its_definer(monkeypatch, executed):
    data = _jobs(_job("ord516_lab.ord516_tick", source="event", owner="ord516_noproc@%"))
    data["db_type"] = "mysql"
    _listing(monkeypatch, data)

    job_control.disable_job(_request(job_name="ord516_lab.ord516_tick"))

    assert executed["sql_text"] == ("ALTER DEFINER = 'ord516_noproc'@'%' EVENT `ord516_lab`.`ord516_tick` DISABLE")
    assert executed["commit"] is True


def test_a_definer_whose_name_holds_an_at_sign_splits_at_the_last_one():
    assert job_control._mysql_event("s.e", "svc@corp@10.0.%").startswith("DEFINER = 'svc@corp'@'10.0.%' EVENT")


def test_a_mysql_name_without_its_schema_is_refused():
    with pytest.raises(job_control.JobControlError, match="schema.event"):
        job_control._disable_statement("mysql", "ord516_tick", "event", owner="root@localhost")


def test_list_jobs_reads_mysql_events_with_the_definer_as_owner():
    sql = db_catalog._JOBS_SQL["mysql"]
    assert "information_schema.events" in sql and "definer AS owner" in sql and "'event' AS source" in sql


# --- starting an Oracle job (ORD 516, E5) -----------------------------------------------------------------------
# Proven on the Oracle 23ai Free lab: RUN_JOB with use_current_session => FALSE returned at once and the job's
# row appeared; on a running job it answered ORA-27478; a disabled job ran once and stayed disabled;
# DBMS_JOB.NEXT_DATE(n, SYSDATE) had the queue run the entry within seconds.
@pytest.fixture
def oracle_started(monkeypatch):
    """What start_job ran, with the running-check answering `running`."""
    seen = {"sql": [], "running": 0}

    def fake_run_sql(request):
        seen["sql"].append(request["sql_text"])
        if "running" in request["sql_text"]:
            return {"columns": ["N"], "rows": [[seen["running"]]]}
        seen["commit"] = request.get("commit")
        return {"columns": [], "rows": [], "row_count": 0}

    monkeypatch.setattr(job_control.sql_run, "run_sql", fake_run_sql)
    return seen


def _oracle(*rows):
    data = _jobs(*rows)
    data["db_type"] = "oracle"
    return data


def test_an_oracle_scheduler_job_is_handed_to_the_scheduler_not_run_in_the_session(monkeypatch, oracle_started):
    _listing(monkeypatch, _oracle(_job("ORD516_SCHED", source="scheduler", owner="APP")))

    report = job_control.start_job(_request(job_name="ORD516_SCHED"))

    assert oracle_started["sql"][-1] == ("""BEGIN DBMS_SCHEDULER.RUN_JOB('"APP"."ORD516_SCHED"', """
                                         "use_current_session => FALSE); END;")
    assert oracle_started["commit"] is True and report["ok"]
    assert "started, not finished" in report["gates"][-1]["detail"]


def test_a_dbms_job_entry_is_queued_for_now_rather_than_run_in_the_session(monkeypatch, oracle_started):
    _listing(monkeypatch, _oracle(_job("DBMS_JOB:1", source="dbms_job", owner="APP")))

    job_control.start_job(_request(job_name="DBMS_JOB:1"))

    assert "dba_jobs_running WHERE job = 1" in oracle_started["sql"][0]
    assert oracle_started["sql"][-1] == "BEGIN DBMS_JOB.NEXT_DATE(1, SYSDATE); END;"


def test_a_running_job_is_not_started_again(monkeypatch, oracle_started):
    oracle_started["running"] = 1
    _listing(monkeypatch, _oracle(_job("ORD516_SCHED", source="scheduler", owner="APP")))

    report = job_control.start_job(_request(job_name="ORD516_SCHED"))

    assert not report["ok"] and "running now" in report["gates"][-1]["detail"] and len(oracle_started["sql"]) == 1


def test_a_disabled_scheduler_job_is_started_and_the_banner_says_it_stays_disabled(monkeypatch, oracle_started):
    _listing(monkeypatch, _oracle(_job("ORD516_OFF", enabled=False, source="scheduler", owner="APP")))

    report = job_control.start_job(_request(job_name="ORD516_OFF", dry_run=True))

    assert "DISABLED - it runs once now and stays disabled" in report["gates"][0]["detail"]
    assert report["gates"][-1]["detail"].startswith("would run BEGIN DBMS_SCHEDULER.RUN_JOB")


def test_a_broken_dbms_job_entry_is_refused(monkeypatch, oracle_started):
    _listing(monkeypatch, _oracle(_job("DBMS_JOB:7", enabled=False, source="dbms_job", owner="APP")))

    report = job_control.start_job(_request(job_name="DBMS_JOB:7"))

    assert not report["ok"] and "broken" in report["gates"][-1]["detail"] and not oracle_started["sql"]


def test_a_name_two_schemas_share_starts_nothing(monkeypatch, oracle_started):
    _listing(monkeypatch, _oracle(_job("STATS", source="scheduler", owner="APP"),
                                  _job("STATS", source="scheduler", owner="HR")))

    report = job_control.start_job(_request(job_name="STATS"))

    assert not report["ok"] and "APP, HR" in report["gates"][-1]["detail"] and not oracle_started["sql"]


def test_without_confirmation_no_job_starts(monkeypatch, oracle_started):
    _listing(monkeypatch, _oracle(_job("ORD516_SCHED", source="scheduler", owner="APP")))

    job_control.start_job({"target": "ACME-192-0-2-115", "job_name": "ORD516_SCHED"})

    assert not any("RUN_JOB" in sql for sql in oracle_started["sql"])
