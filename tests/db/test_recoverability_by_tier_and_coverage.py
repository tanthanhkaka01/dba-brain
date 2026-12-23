"""What the catalog holds of each database and whether a restore of it is proven, as the backup and the restore page
print it (0.35.0, 1.248 / 1.252 / 1.253; one judgement with the other pages since 2.7.0.44 and 2.7.0.46).

* A restore entry states ``tier`` - daily, weekly, monthly - and every run records it (``restore_runs.tier``, added to an
  older catalog where missing). It says how often the drill is meant to run, and judges nothing.
* A proof is a ``restore`` run that ended ``done`` with no database failed and applied a file of the database. It does not
  end with the file: two Oracle servers restored that month read *not drilled yet* once retention had removed the dumps.
* The verdicts are not made here: ``lib.backup_policy`` judges the backups and ``db.restore_drill`` the restores, and the
  pages show an instance by the worst of its databases, every database that lacks something by name.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from conftest import restore_run

from dbabrain.db import restore_drill
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.lib import backup_policy, drill_tiers
from dbabrain.reports import backup_catalog_sections as S
from dbabrain.reports import backup_restore_report as page

NOW = datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc)
RULE = restore_drill.DrillRule(policy={"defaults": {"max_age_hours": 720, "never_drilled_status": "WARNING"}})
POLICY = {"evidence_late_after_intervals": 1.5, "evidence_late_status": "WARNING", "catalog_unread_status": "WARNING",
          "copy_failed_status": "CRITICAL", "system_databases": ["master"], "system_databases_at_most": "WARNING",
          "defaults": {"types": {"FULL": {"required": True, "warn_hours": 192, "critical_hours": 240},
                                 "LOG": {"required_for_recovery_models": ["FULL"], "warn_hours": 2, "critical_hours": 6}}},
          "overrides": [{"database_name": "master", "types": {"FULL": {"required": False},
                                                              "LOG": {"required_for_recovery_models": []}}}]}


def _at(hours_ago: float) -> str:
    return (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _judged(server: str, **databases: dict) -> dict[str, dict]:
    """The policy's answer for ``server`` whose databases' newest backups are ``{type: hours}`` - ``model``, and
    ``ours`` when dbabrain takes them."""
    rows = []
    for name, facts in databases.items():
        facts = dict(facts)
        model, ours = facts.pop("model", "FULL"), facts.pop("ours", True)
        for kind, hours in (facts or {"UNKNOWN": None}).items():
            when = "NULL" if hours is None else _at(hours)
            rows.append({"metric_code": "BACKUP_LAST_RESULT", "metric_item": f"{name} / {kind}", "collected_at": _at(0),
                         "metric_value": "-1" if hours is None else str(hours), "message":
                         f"database={name}, recovery_model={model}, backup_type={kind}, backup_finish_date={when}"
                         + ("" if hours is None else ", evidence=" + ("backup_catalog" if ours else "server_history"))})
    return {server: backup_policy.evaluate_backup_policy(rows, server_id=server, policy=POLICY, as_of_utc=NOW,
                                                         intervals={"BACKUP_LAST_RESULT": 1800})}


def _file(catalog, name: str, kind: str = "FULL", *, server="S1", database="SALES", hours=30.0, engine="sqlserver") -> int:
    return catalog.record_backup_file(
        server_id=server, backup_id="ENTRY", engine=engine, file_name=name, file_type=kind, database_name=database,
        file_path=f"/b/{name}", verdict="ok", size_bytes=10, checksum_after_backup="0" * 64, backup_ended_at=_at(hours))


def _used(catalog, file_id, name="SALES_FULL.bak", *, action="restore", phase="done", hours_ago=10.0, verdict="copied",
          failed=0, applied=True, tier=None, restore_id="SALES_DRILL", source="S1") -> int:
    run = catalog.start_restore_run(action=action, restore_id=restore_id, source_server_id=source, tier=tier,
                                    target_server_id="LAB", copy_max_retry=3, started_at=_at(hours_ago + 1), phase="copying")
    catalog.add_run_file(restore_run_id=run, file_id=file_id, source_server_id=source, target_server_id="LAB",
                         file_name=name, file_type="FULL", source_path=f"/b/{name}", target_path=f"/r/{name}",
                         copy_max_retry=3, verdict=verdict, checksum_after_backup="0" * 64,
                         checksum_source_before_copy="0" * 64, size_source_bytes=10, checksum_target_after_copy="0" * 64,
                         size_target_bytes=10, copy_attempts=1, chain_position=1)
    if action == "restore":
        catalog.plan_chain(run, [{"source_server_id": source, "target_server_id": "LAB", "step": "restore-full",
                                  "file_id": file_id, "file_name": name, "file_path": f"/r/{name}", "file_type": "FULL",
                                  "database_name": "SALES"}])
        if applied:
            catalog.set_chain_step(run, [1], result="applied")
    catalog.set_restore_run(run, phase=phase, databases_ok=0 if failed else 1, databases_failed=failed, ended_at=_at(hours_ago))
    return run


@pytest.fixture
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    return store


def _proofs(catalog, servers=("S1",)) -> list[dict]:
    with catalog.connect() as conn:
        return restore_drill.judged(conn, rule=RULE, servers=servers, now=NOW)


def _instances(catalog, judged=None, servers=("S1",)) -> list[dict]:
    return S.build_instances(catalog.coverage(), judged=judged or {}, proofs=_proofs(catalog, servers),
                             records={server.lower(): {"server_id": server, "db_type": "sqlserver"} for server in servers})


def _backups(catalog, judged=None, servers=("S1",)) -> str:
    return page.render_backups(_instances(catalog, judged, servers), retention=catalog.retention_by_entry(), minutes=0, now=NOW,
                               records={server.lower(): {"server_id": server, "db_type": "sqlserver"} for server in servers})


# --------------------------------------------------------------------------- the tier


@pytest.mark.parametrize("value, parsed", [("daily", "daily"), ("Weekly", "weekly"), (None, None), ("", None)])
def test_a_tier_is_one_of_three_or_none(value, parsed):
    assert drill_tiers.parse_tier(value) == parsed


def test_an_unknown_tier_is_refused():
    with pytest.raises(drill_tiers.TierError, match="daily, weekly, monthly"):
        drill_tiers.parse_tier("hourly")


def test_an_older_catalog_gets_the_tier_column(tmp_path):
    path = tmp_path / "old.sqlite"
    BackupCatalogStore(path).initialize()
    with sqlite3.connect(path) as conn:
        conn.execute("ALTER TABLE restore_runs DROP COLUMN tier")
        conn.execute("DELETE FROM dbabrain_schema_versions WHERE component = 'BackupCatalogStore'") \
            if conn.execute("SELECT name FROM sqlite_master WHERE name = 'dbabrain_schema_versions'").fetchone() else None
    BackupCatalogStore(path).initialize(force=True)
    with sqlite3.connect(path) as conn:
        assert "tier" in {row[1] for row in conn.execute("PRAGMA table_info(restore_runs)")}


def test_the_catalog_records_the_tier_and_the_page_shows_it_without_judging_by_it(catalog):
    """A weekly drill of 20 days ago: the entry says how often it is meant to run, and the one rule says proven."""
    _used(catalog, _file(catalog, "SALES_FULL.bak"), tier="weekly", hours_ago=24 * 20)
    assert catalog.drill_runs()[0]["tier"] == "weekly"
    html = page.render_drills(catalog, proofs=_proofs(catalog), now=NOW, minutes=0)
    assert "meant to run weekly" in html and "st-proven" in html
    assert not [word for word in ("OVERDUE", "UNTIERED", "held to a deadline") if word in html]


# --------------------------------------------------------------------------- what a proof is


def test_a_proof_does_not_end_with_the_file_it_was_made_from(catalog):
    """2.7.0.44: retention removed the dump on the server and on the repository, and the page forgot the restore."""
    old = _file(catalog, "LBR_1.dmp", "EXP_DUMP", hours=240, engine="oracle")
    _used(catalog, old, "LBR_1.dmp", hours_ago=200)
    catalog.set_backup_file(old, offload_state="verified", offload_server_id="REPO", offload_path="/r/LBR_1.dmp",
                            offload_run_id=restore_run(catalog, 1), offload_verified_at=_at(239))
    catalog.set_backup_file(old, state="pruned", offload_state="expired", offload_expired_at=_at(24))
    _file(catalog, "LBR_9.dmp", "EXP_DUMP", hours=20, engine="oracle")
    [proof] = _proofs(catalog)
    assert (proof["state"], proof["lastSuccessEnded"]) == ("proven", _at(200))


def test_a_copy_only_a_failed_and_a_failed_check_are_no_proof(catalog):
    file_id = _file(catalog, "SALES_FULL.bak")
    _used(catalog, file_id, action="copy_only", hours_ago=30)
    assert _proofs(catalog)[0]["state"] == "never_drilled", "a copy restored nothing and was never meant to"
    _used(catalog, file_id, phase="error", hours_ago=20)
    _used(catalog, file_id, failed=1, hours_ago=10)
    [proof] = _proofs(catalog)
    assert (proof["state"], proof["attempts"]) == ("never_restored", 2)
    _used(catalog, file_id, hours_ago=2)
    assert _proofs(catalog)[0]["state"] == "proven"


def test_a_database_whose_files_a_done_run_only_copied_is_neither_proven_nor_failed(catalog):
    _used(catalog, _file(catalog, "SALES_FULL.bak"), applied=False)
    assert _proofs(catalog)[0]["state"] == "never_drilled"


def test_a_store_without_the_catalog_has_no_drills_and_nothing_held(tmp_path):
    with sqlite3.connect(tmp_path / "empty.sqlite") as conn:
        conn.row_factory = sqlite3.Row
        assert restore_drill.drill_runs(conn) == [] and restore_drill.held_databases(conn) == []


# --------------------------------------------------------------------------- the drills that ran


def test_a_drills_row_counts_its_successes_and_a_failed_check_is_not_one():
    runs = [
        {"restore_id": "SALES_DAILY", "tier": "daily", "phase": "done", "databases_failed": 1,
         "started_at": _at(2), "ended_at": _at(1.5)},
        {"restore_id": "SALES_DAILY", "tier": "daily", "phase": "done", "databases_failed": 0,
         "started_at": _at(30), "ended_at": _at(29)},
        {"restore_id": "SALES_DAILY", "tier": "daily", "phase": "error", "started_at": _at(24 * 10)},
    ]
    row = S.build_drills(runs, now=NOW)[0]
    assert (row["ok_7"], row["runs_7"], row["ok_30"], row["runs_30"], row["last_success"]) == (1, 2, 1, 3, _at(29))


def test_a_configured_drill_never_run_is_listed_as_such():
    """C3 rest (audit 2026-11-05): such a drill was absent from the table, as if nothing were due."""
    entries = [{"restore_id": "SALES_MONTHLY", "tier": "monthly", "active": True, "server_id": "S1", "target_server_id": "LAB"},
               {"restore_id": "OFF_WEEKLY", "tier": "weekly", "active": False},
               {"restore_id": "COPIES", "active": True, "action": "copy_only"}]
    rows = S.build_drills([], now=NOW, entries=entries)
    assert [(row["restore_id"], row["last_phase"]) for row in rows] == [("SALES_MONTHLY", "never run")]


def test_retired_drills_and_unregistered_servers_are_folded_away_as_history(catalog):
    """The operator, 2026-11-17: drills on scratch copies and their servers sat among the estate's."""
    _used(catalog, _file(catalog, "SALES_FULL.bak"), restore_id="SALES_DRILL")
    _used(catalog, _file(catalog, "X_FULL.bak", server="SCRATCH-1", database="X"), "X_FULL.bak", restore_id="SCRATCH_DRILL",
          source="SCRATCH-1")
    entries = [{"restore_id": "SALES_DRILL", "server_id": "S1", "target_server_id": "LAB", "active": True}]

    backups = _backups(catalog)
    drills = page.render_drills(catalog, proofs=_proofs(catalog), now=NOW, entries=entries, minutes=0)
    live = "".join(section.split("<details class='br-gone'>", 1)[0] for section in (backups, drills))
    folds = "".join(section.split("<details class='br-gone'>", 1)[1] for section in (backups, drills))

    assert "SALES_DRILL" in live and "SCRATCH_DRILL" not in live and "SCRATCH-1" not in live
    assert "<summary>1 drill(s) no longer configured - history, not counted above</summary>" in drills
    assert "<summary>1 database(s) of servers switched off or no longer in the register - history" in backups
    assert "SCRATCH_DRILL" in folds and "SCRATCH-1" in folds, "kept, not lost"


# --------------------------------------------------------------------------- the backup page's rows


def test_an_instance_says_how_many_are_within_policy_and_names_every_one_nobody_backs_up(catalog):
    """2.7.0.42: twelve databases in an entry read *complete* on a server whose other eight nobody backs up."""
    for kind, hours in (("FULL", 30), ("LOG", 1)):
        _file(catalog, f"SALES_{kind}", kind, hours=hours)
    judged = _judged("S1", SALES={"FULL": 30, "LOG": 1}, AMS={}, inventory={"FULL": 406 * 24, "ours": False},
                     HR={"FULL": 20, "LOG": 1, "ours": False}, master={"model": "SIMPLE"})
    html = _backups(catalog, judged)
    head = html.split("br-inst")[1].split("</tr>")[0]
    assert "policy violated" in head and "2 of 4 databases within policy" in head
    assert "backed up 1 by dbabrain, 1 by its server, 2 by nobody" in head
    assert "Nobody backs up AMS: never backed up" in head
    assert "Nobody backs up inventory: last backed up 406 days ago" in head
    assert "complete" not in html and "master" not in head, "one not asked of is no gap"


def test_a_log_that_stopped_on_a_server_with_jobs_of_its_own_is_named_with_the_policys_reason(catalog):
    judged = _judged("S1", ARDB={"FULL": 10, "LOG": 267 * 24, "ours": False})
    html = _backups(catalog, judged)
    assert "policy violated" in html and "LOG 267d old" in html and "Nobody backs" not in html


def test_the_newest_of_an_instance_is_its_oldest_databases_and_says_whose_clock(catalog):
    _file(catalog, "D.bak", "DIFF", hours=20.05)
    _file(catalog, "F.bak", "FULL", hours=30)
    html = _backups(catalog, _judged("S1", SALES={"FULL": 30, "DIFF": 20, "LOG": 1}, HR={"FULL": 90, "ours": False}))
    assert "<th>Newest full</th><th>Newest diff / incr.</th><th>Newest log</th>" in html
    head = html.split("br-inst")[1].split("</tr>")[0]
    assert "oldest: HR; its server&#x27;s history and clock" in head
    assert "oldest: SALES; none in 1" in head, "a differential one of the two never had"


def test_a_server_whose_metrics_are_off_is_not_judged_and_its_backups_are_still_listed(catalog):
    """1.247: dbabrain backs it up and reads no metric of it, so what it lacks is not known - not *log backups missing*."""
    _file(catalog, "SALES_FULL.bak")
    html = _backups(catalog)
    assert "not judged" in html and "its databases and what is asked of them are not known" in html
    assert "policy violated" not in html and "log" not in html.split("br-inst")[1].split("What is missing")[0].split("Retention")[0].lower().replace("catalog", "")


def test_a_database_server_nothing_is_known_of_is_named(catalog):
    _file(catalog, "SALES_FULL.bak")
    records = {"s1": {"server_id": "S1", "db_type": "sqlserver"}, "blind": {"server_id": "BLIND", "db_type": "oracle"},
               "host": {"server_id": "A-HOST", "db_type": "host"}}
    html = page.render_backups(_instances(catalog), retention=[], records=records, minutes=0, now=NOW)
    assert "Not known for 1 server(s)" in html and "BLIND" in html and "A-HOST" not in html


def test_an_export_and_a_simple_database_say_why_no_log_is_asked(catalog):
    _file(catalog, "LBR.dmp", "EXP_DUMP", database="LBR", engine="oracle")
    judged = _judged("S1", LBR={"FULL": 20, "model": "SIMPLE"})
    judged["S1"]["databases"][0]["types"]["FULL"]["taken_as"] = "export"
    assert "backed up by an export (exp / expdp)" in _backups(catalog, judged)
    simple = _judged("S1", LBR={"FULL": 20, "model": "SIMPLE"})
    html = _backups(catalog, simple)
    assert "SIMPLE recovery: no log" in html and "compliant" in html


def test_not_drilled_yet_never_reads_as_a_failing_backup_and_failed_drills_never_as_not_drilled(catalog):
    """The operator, 2026-12-08, of a backup nobody had restored: *do not let it look like a backup error*. Nine failed
    drills under the same words was the other half (2.7.0.45)."""
    file_id = _file(catalog, "SALES_FULL.bak")
    judged = _judged("S1", SALES={"FULL": 30, "model": "SIMPLE"})
    html = _backups(catalog, judged)
    assert "compliant" in html and "bg-azure-lt st-never_drilled" in html and "not drilled yet</span>" in html
    _used(catalog, file_id, phase="error")
    html = _backups(catalog, judged)
    assert "bg-red-lt st-never_restored" in html and "never restored - drills failed" in html
    assert "not drilled yet</span>" not in html and "compliant" in html, "the backups themselves are as they were"


def test_an_instance_shows_its_worst_databases_proof_and_how_many_share_it(catalog):
    for name in ("A", "B", "C"):
        _file(catalog, f"{name}.bak", database=name)
    first = next(row["file_id"] for row in catalog.server_backup_files("S1") if row["database_name"] == "A")
    _used(catalog, first, "A.bak")
    html = _backups(catalog)
    assert "2 of 3 databases" in html and "Restore of B, C (2): never restored: no drill of it has run" in html


def test_a_postgresql_cluster_is_one_row_whatever_the_collector_calls_it(catalog):
    _file(catalog, "base", "FULL_BASE", server="PG", database="cluster", engine="postgresql")
    [instance] = _instances(catalog, _judged("PG", the_store_db={"FULL": 30, "LOG": 1}), servers=("PG",))
    [unit] = instance["databases"]
    assert (unit["database_name"], unit["status"], unit["by"]) == ("cluster", "OK", "dbabrain")
    assert unit["proof"]["state"] == "never_drilled"


def test_a_backup_released_at_its_source_still_covers_its_database(catalog):
    """0.37.0: once the store's FULL went to the repository and left the server, it read *a full backup missing*."""
    file_id = _file(catalog, "F", "FULL_BASE", server="SRV", database="cluster", engine="postgresql")
    catalog.set_backup_file(file_id, offload_state="verified", offload_server_id="REPO", offload_path="/r/F",
                            offload_run_id=restore_run(catalog, 1), offload_verified_at=_at(29))
    catalog.set_backup_file(file_id, state="pruned", on_disk=0, source_deleted_at=_at(28))
    [instance] = _instances(catalog, servers=("SRV",))
    held = instance["databases"][0]["held"]
    assert (held["full"], held["offloaded"], held["files"]) == (_at(30), 1, 1)
