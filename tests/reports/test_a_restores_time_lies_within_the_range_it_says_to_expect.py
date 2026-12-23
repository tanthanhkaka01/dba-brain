"""The restore page's RTO: what a restore took lies within what the page says to expect, and is held to its server's tier.

On 2026-12-22 the page printed *RTO 9,893s (10,938s-27,335s)*: a time outside its own range (2.7.0.48). Since 2.6 a restore
applies every full, then every differential, then the logs, and each step was timed from its own database's step before,
so it also counted the others' work in between. The copy was part of it too: the job's lines are written by
``restore-workflow`` and named by the step's function now, and the page knew only the older names, so no restore of the
schedule's had a copy, a check or a clearing. Every server was held to one objective, 7,200 s, whatever its tier; and a
restore of one database of seven was shown as the instance's RTO, in green.

The restore is played as it runs - the run's row, its job's lines, its steps with the moment each was applied - into a
catalog the page then reads.
"""

from __future__ import annotations

import html
import json
import re
from datetime import datetime, timedelta, timezone

import pytest

from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.db.restore_drill import DrillRule
from dbabrain.lib import backup_policy, sla_tiers
from dbabrain.reports import backup_catalog_sections as sections
from dbabrain.reports import backup_restore_report as page
from test_one_server_has_one_answer_on_every_page import TIERS

NOW = datetime(2026, 12, 22, 6, 0, tzinfo=timezone.utc)
BEGAN = NOW - timedelta(days=1)
#: The names the two commands write a job's lines under: since 2.6, and before.
SINCE_2_6 = ("restore-workflow", {"copy_done": "restore_copy_done", "check_start": "restore_check_start",
                                  "check_done": "restore_check_done", "plain_done": "restore_plain_files_cleared_done"})
BEFORE = ("restore-by-id", {})
#: One restore as 2.6 runs it, in seconds after its start: the copy, every full, every differential, then the logs.
STAGED = [("APP", "full", 1060), ("HR", "full", 1100), ("APP", "diff", 1130), ("HR", "diff", 1150),
          *(("APP", "log", 1150 + 10 * n) for n in range(1, 5)), *(("HR", "log", 1190 + 5 * n) for n in range(1, 5))]


def _text(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


class Lab:
    """A catalog holding the backups of two databases and the restores played into it."""

    def __init__(self, tmp_path, databases=("APP", "HR")) -> None:
        self.catalog = BackupCatalogStore(tmp_path / "catalog.sqlite")
        self.catalog.initialize()
        self.databases = databases
        with self.catalog.connect() as conn:
            conn.execute("CREATE TABLE job_runs (log_id INTEGER PRIMARY KEY AUTOINCREMENT, job_code TEXT, status TEXT, "
                         "started_at TEXT, created_at TEXT, metadata_json TEXT)")
        for name in databases:
            self.catalog.record_backup_file(
                server_id="S1", backup_id="S1_FULL", engine="sqlserver", file_name=f"{name}.bak", file_type="FULL",
                database_name=name, file_path=f"/b/{name}.bak", verdict="ok", size_bytes=10, checksum_after_backup="0" * 64,
                backup_ended_at=_text(NOW - timedelta(hours=9)))

    def restore(self, steps, *, copied: int = 1000, lines=SINCE_2_6, row_opened: int = 1, began: datetime = BEGAN) -> int:
        """``steps``: ``(database, kind, seconds after the start)``. ``row_opened``: when the run's row was, likewise."""
        ended = max(at for _name, _kind, at in steps)
        run = self.catalog.start_restore_run(
            action="restore", restore_id="S1_TO_LAB", source_server_id="S1", target_server_id="LAB", copy_max_retry=3,
            phase="copying", started_at=_text(began + timedelta(seconds=row_opened)))
        self.catalog.set_restore_run(run, phase="done", databases_ok=1, databases_failed=0,
                                     ended_at=_text(began + timedelta(seconds=ended + 90)))
        command, named = lines
        with self.catalog.connect() as conn:
            for step, at in (("start", 0), ("copy_done", copied), ("check_start", ended), ("check_done", ended + 60),
                             ("plain_done", ended + 90)):
                conn.execute("INSERT INTO job_runs (job_code, status, started_at, created_at, metadata_json) VALUES (?, ?, ?, ?, ?)",
                             (f"backup_restore.{command}.{named.get(step, step)}", step.upper(), _text(began),
                              _text(began + timedelta(seconds=at)), json.dumps({"restore_id": "S1_TO_LAB"})))
            for position, (name, kind, at) in enumerate(steps, 1):
                conn.execute(
                    "INSERT INTO restore_chain_files (restore_run_id, position, source_server_id, target_server_id, database_name, "
                    "step, file_name, file_type, file_path, result, applied_at) VALUES (?, ?, 'S1', 'LAB', ?, ?, ?, ?, '/x', "
                    "'applied', ?)", (run, position, name, f"restore-{kind}", f"{name}_{position}", kind.upper(),
                                      _text(began + timedelta(seconds=at))))
        return run

    def head(self, *, rule: DrillRule | None = None) -> str:
        """The instance's card header, as a person reads it."""
        section = page.render_calendars(self.catalog, servers={"S1"}, now=NOW, minutes=0, rule=rule)
        return html.unescape(section.split("<h3 class='card-title'>S1</h3>")[1].split("card-body")[0])


@pytest.fixture
def lab(tmp_path):
    return Lab(tmp_path)


def _seconds(text: str) -> int:
    return int(text.replace(",", ""))


def _said(head: str) -> tuple[int, int, int]:
    took, low, high = re.search(r">RTO ([\d,]+)s \(([\d,]+)s-([\d,]+)s\)<", head).groups()
    return _seconds(took), _seconds(low), _seconds(high)


def test_a_staged_restore_took_a_time_within_the_range_it_says_to_expect(lab):
    """The case that failed. Copy 1,000, fulls 60 + 40, differentials 30 + 20, eight logs in 60 seconds."""
    lab.restore(STAGED)
    assert _said(lab.head()) == (1210, 1150, 1210)


def test_each_step_is_timed_from_the_step_before_it_in_the_run_whichever_database_that_was(lab):
    lab.restore(STAGED)
    rows = {row["database_name"]: row for row in lab.catalog.restore_online_times()}
    assert [rows["APP"][key] for key in ("full_seconds", "diff_seconds", "log_seconds", "logs")] == [60, 30, 40, 4]
    assert [rows["HR"][key] for key in ("full_seconds", "diff_seconds", "log_seconds", "logs")] == [40, 20, 20, 4]
    assert sum(row[key] for row in rows.values() for key in ("full_seconds", "diff_seconds", "log_seconds")) + 1000 == 1210


@pytest.mark.parametrize(("lines", "row_opened"), [(SINCE_2_6, 1), (BEFORE, 1000), (("restore-workflow", {}), 1000)])
def test_the_copy_the_check_and_the_clearing_are_read_under_every_name_they_were_written_by(lab, lines, row_opened):
    """The run's row opened after the copy until 2.5 and before it since; the lines have had two commands and two names."""
    lab.restore(STAGED, lines=lines, row_opened=row_opened)
    head = lab.head()
    assert _said(head)[0] == 1210 and "its copy and decryption from the repository 1,000s included" in head
    assert "check 60s · clear files 30s · job 1,300s" in head


def test_a_restore_that_applied_more_logs_than_the_catalog_holds_today_is_still_within_its_range(lab):
    lab.restore([("APP", "full", 1010), ("HR", "full", 1020), *(("APP", "log", 1020 + 10 * n) for n in range(1, 31))])
    took, low, high = _said(lab.head())
    assert (took, low) == (1320, 1020) and high >= took


def test_a_restore_with_no_log_has_one_time_and_no_range(lab):
    lab.restore([("APP", "full", 1010), ("HR", "full", 1020)])
    head = lab.head()
    assert ">RTO 1,020s<" in head and "To expect" not in head


def test_a_restore_of_some_of_the_databases_is_not_the_instances_rto(tmp_path):
    """1.245: *RTO 66s for 1/7* stood in green."""
    lab = Lab(tmp_path, databases=("APP", "HR", "CRM"))
    lab.restore([("APP", "full", 1050)])
    head = lab.head(rule=_tier("T2"))
    [badge] = re.findall(r"<span class='badge bg-(\w+)-lt rp-obj' title='[^']*(?:'s[^']*)*'>(RTO[^<]*)<", head)
    assert badge == ("secondary", "RTO not measured whole: 1 of 3 databases back in 1,050s")


def _tier(name: str) -> DrillRule:
    document = {**TIERS, "tiers": {name: {**TIERS["tiers"]["T2"], "rto_objective_seconds": {"T1": 600, "T2": 28800}[name]}},
                "tier_assignments": [{"server_id": "S1", "tier": name, "note": ""}]}
    return DrillRule(tiers=sla_tiers.parse_tiers(document), rto_target_seconds=7200.0)


@pytest.mark.parametrize(("tier", "colour", "said"), [("T2", "green", "28,800s (T2)"), ("T1", "red", "600s (T1)")])
def test_a_server_is_held_to_its_own_tiers_objective(lab, tier, colour, said):
    """Every server was shown Tier 1's 7,200 s, and one at 9,893 s was red under a tier that allows eight hours."""
    lab.restore(STAGED)
    head = lab.head(rule=_tier(tier))
    assert f"RTO {said}</span>" in head and f"bg-{colour}-lt rp-obj' title='Last restore" in head


def test_a_server_in_no_tier_is_held_to_nothing_and_says_so(lab):
    lab.restore(STAGED)
    rule = DrillRule(tiers=sla_tiers.parse_tiers({**TIERS, "tier_assignments": []}))
    head = lab.head(rule=rule)
    assert "RTO objective: none stated - it is in no tier of sla_policies.json" in head
    assert "bg-secondary-lt rp-obj' title='Last restore" in head


def test_the_servers_dbabrain_takes_no_backup_of_are_one_table_with_what_their_own_jobs_left(lab):
    """Fourteen cards of a header and nothing under it, amber alike for a log every half hour and for no backup at all."""
    policy = {"defaults": {"types": {"FULL": {"required": True, "warn_hours": 30, "critical_hours": 48},
                                     "LOG": {"required_for_recovery_models": ["FULL"], "warn_hours": 1.5, "critical_hours": 2}}}}

    def rows(name: str, **hours: float) -> list[dict]:
        return [{"metric_code": "BACKUP_LAST_RESULT", "metric_item": f"{name} / {kind}", "metric_value": str(age),
                 "message": f"database={name}, recovery_model=FULL, backup_type={kind}, backup_finish_date=NULL, "
                            f"age_minutes={age * 60:.0f}"} for kind, age in (hours or {"UNKNOWN": -1}).items()]

    judged = {server: backup_policy.evaluate_backup_policy(found, server_id=server, policy=policy, now=NOW.replace(tzinfo=None))
              for server, found in {"S2": rows("ARDB", FULL=4, LOG=0.5) + rows("CRM", FULL=9) + rows("ARDW"),
                                    "S3": rows("Export")}.items()}
    instances = sections.build_instances(lab.catalog.coverage(), judged=judged, proofs=[],
                                         records={one.lower(): {"server_id": one, "db_type": "sqlserver"} for one in ("S1", "S2", "S3")})
    section = page.render_calendars(lab.catalog, servers={"S1", "S2", "S3"}, now=NOW, minutes=0, instances=instances)
    assert section.count("class='card rp-card'") == 1, "one card: the server with a calendar"
    cells = [re.findall(r"<td[^>]*>(.*?)</td>", row) for row in section.split("id='not-ours'")[1].split("<tr>")[2:]]
    assert cells[0] == ["S2", "sqlserver", "ARDB, CRM", "4h - 9h old", "30 min old; none on record of 1 that needs one", "ARDW"]
    assert cells[1] == ["S3", "sqlserver", "-", "-", "-", "Export"]
