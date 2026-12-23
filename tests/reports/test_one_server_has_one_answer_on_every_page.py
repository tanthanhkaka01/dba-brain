"""One server gets one answer: the server page, the fleet page, the backup page, the restore page and the SLA (2.7.0.46).

On 2026-12-22 one production server read CRITICAL with 12 of 23 databases on its own page, *12 databases - complete* on
the backup page, 12 of 21 on the restore page, and failed the SLA with 12 of 20. Eight of its databases nobody backs up,
and the one page about backups did not say so (2.7.0.42). The fleet page raised a card for 11 servers over a table that
called 16 red. Each page had its own list of databases and its own idea of what was missing.

There is one judgement of the backups (``lib.backup_policy``) and one of the restores (``db.restore_drill``). So the pages
are built here from one store, as a node builds them, and what a person reads on each is held against the others. The
estate is played at its outermost edge: the rows the server answers and the runs the catalog recorded.
"""

from __future__ import annotations

import html
import json
import re

import pytest

from dbabrain.lib import data_sources
from dbabrain.reports import backup_restore_report
from dbabrain.sla.compliance import validate_sla_policies
from dbabrain.sla.models import SlaPolicy
from test_a_backup_card_says_what_is_true_from_the_rows_to_the_reader import DAY, POLICY, SERVER, Estate, _text

TIERS = {"tiers": {"T2": {
    "display_name": "Tier 2", "availability_objective_percent": 99.5, "rpo_objective_minutes": 120, "rto_objective_seconds": 28800,
    "restore_drill_max_age_hours": 720, "burn_rate_alerts": "ticket", "note": ""}},
    "tier_assignments": [{"server_id": SERVER, "tier": "T2", "note": ""}],
    "sla_policies": [{"policy_id": "RESTORE_DRILL_RTO_30D", "policy_model": "restore_drill", "display_name": "Drills", "active": True,
                      "rto_target_seconds": 7200, "objective_from_tier": True, "comparison_operator": "<=", "target_value": 0,
                      "window_hours": 720}]}
SYSTEM_OFF = [{"database_name": name, "note": "asked of nobody", "data_backup": {"required": False},
               "types": {"FULL": {"required": False}, "LOG": {"required_for_recovery_models": []}}}
              for name in ("master", "model", "msdb")]


class Node(Estate):
    """The estate with the two pages of the backup app beside the others, read from one ``data/``."""

    def __init__(self, tmp_path, monkeypatch) -> None:
        super().__init__(tmp_path, monkeypatch)
        (self.data / "sla_policies.json").write_text(json.dumps(TIERS), encoding="utf-8")
        self.policy({**POLICY, "exclude_databases": ["ReportServerTempDB"], "overrides": SYSTEM_OFF})
        self.file_of: dict[str, int] = {}

    def read(self, *databases: tuple[str, dict[str, float]]) -> None:
        """One collection of the backup metric: each database's newest backups in minutes, none at all for ``{}``."""
        rows = []
        for name, types in databases:
            rows += self.last_result(types, database=name, at=0) or [{
                "metric_item": f"{name} / UNKNOWN", "metric_value": "-1", "metric_unit": "hours_since_last_backup", "status": "OK",
                "message": f"database={name}, recovery_model=FULL, backup_type=UNKNOWN, backup_finish_date=NULL, age_minutes=NULL"}]
        self.collect("BACKUP_LAST_RESULT", rows)

    def restore(self, database: str, hours: float, *, phase: str = "done", why: str = "", checked: bool = False) -> int:
        """One drill of ``database`` that started ``hours`` ago and took ten minutes."""
        file = next(row for row in self.catalog.server_backup_files(SERVER) if row["database_name"] == database)
        run = self.catalog.start_restore_run(action="restore", restore_id="DRILL", source_server_id=SERVER, target_server_id="LAB",
                                             copy_max_retry=3, started_at=_text(self.ago(hours * 60)), phase="copying")
        self.catalog.add_run_file(
            restore_run_id=run, file_id=file["file_id"], source_server_id=SERVER, target_server_id="LAB", copy_max_retry=3,
            file_name=file["file_name"], file_type=file["file_type"], source_path="/b/x", target_path="/r/x", verdict="copied",
            checksum_after_backup="a" * 64, checksum_source_before_copy="a" * 64, checksum_target_after_copy="a" * 64,
            size_source_bytes=10, size_target_bytes=10, copy_attempts=1)
        self.catalog.set_restore_run(run, phase=phase, databases_ok=1 if phase == "done" or checked else None,
                                     databases_failed=0 if phase == "done" or checked else None, error_text=why,
                                     ended_at=_text(self.ago(hours * 60 - 10)))
        return run

    def pages(self) -> dict[str, str]:
        """``backup.html`` and ``restore.html`` as they are written: the text of this server's row and of its card."""
        out = self.tmp / "pages"
        assert backup_restore_report.build_page(sqlite_path=self.path, output_dir=out, stamp="20261222_120000",
                                                snapshot_date="2026-12-22", days=7)
        backup = (out / "backup.html").read_text(encoding="utf-8")
        restore = (out / "restore.html").read_text(encoding="utf-8")
        row = backup.split("id='backups'")[1].split("<tr class='br-inst'>")[1].split("</tr>")[0]
        card = restore.split("<div class='card rp-card'>")[1:]
        drill = restore.split("id='drills'")[1].split("<tr class='br-inst'>")
        others = [part for part in "".join(restore.split("id='not-ours'")[1:]).split("<tr>") if SERVER in part]
        return {"backup": _words(row),
                "restore": " ".join(_words(part.split("card-body")[0]) for part in card if SERVER in part.split("card-body")[0]),
                "not ours": _words(others[0].split("</tr>")[0]) if others else "",
                "drill": _words(drill[1].split("</tr>")[0]) if len(drill) > 1 else ""}

    def drill_sla(self):
        policy = SlaPolicy(policy_id="RESTORE_DRILL_RTO_30D", name="Drills", policy_model="restore_drill", comparison_operator="<=",
                           target_value=0.0, window_hours=720, rto_target_seconds=7200, objective_from_tier=True)
        from dbabrain.lib import sla_tiers

        [result] = validate_sla_policies(sqlite_path=self.path, window_end=_text(self.now), data_dir=self.data, policies=[policy],
                                         tiers=sla_tiers.parse_tiers(TIERS)).results
        return result

    def health_sla(self):
        policy = SlaPolicy(policy_id="ALL_BACKUP_HEALTH_7D", name="Health", metric_codes=("BACKUP_AGE", "BACKUP_LAST_RESULT"),
                           objective_percent=99.0, window_hours=168, target_ids=(self.target.target_id,), minimum_sample_count=1)
        [result] = validate_sla_policies(sqlite_path=self.path, window_end=_text(self.now), data_dir=self.data,
                                         policies=[policy]).results
        return result


def _words(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


@pytest.fixture
def node(tmp_path, monkeypatch):
    return Node(tmp_path, monkeypatch)


WHOLE = {"FULL": 3 * DAY, "DIFF": 9 * 60, "LOG": 12}


def _whole(node, *databases: str) -> None:
    node.backup("full", WHOLE["FULL"], databases=databases)
    node.backup("diff", WHOLE["DIFF"], databases=databases)
    node.backup("log", WHOLE["LOG"], databases=databases)


# ------------------------------------------------------------------------------- the backups


def test_a_database_nobody_backs_up_is_said_on_every_page_with_one_count(node):
    """The case that failed: two databases in an entry, and three nobody backs up - one never, one not any more."""
    _whole(node, "PAYDB", "APP")
    node.read(("PAYDB", WHOLE), ("APP", WHOLE), ("AMS", {}), ("ITM", {}), ("inventory", {"FULL": 406 * DAY}),
              ("ReportServerTempDB", {}))
    node.collect("BACKUP_AGE", node.system_ages())

    fleet, cards = node.fleet()
    tile, sla, pages = node.tile(), node.sla(), node.pages()
    assert (tile["status"], tile["value"]) == ("CRITICAL", "2/5 compliant")
    assert (fleet["status"], fleet["compliant"], fleet["eligible"]) == ("CRITICAL", 2, 5)
    assert (sla.status, sla.good_count, sla.total_count) == ("FAILED", 2, 5)
    assert "policy violated 2 of 5 databases within policy" in pages["backup"]
    assert "2 / 5 databases" in pages["restore"]

    assert "Nobody backs up AMS, ITM (2): never backed up" in pages["backup"]
    assert "Nobody backs up inventory: last backed up 406 days ago" in pages["backup"]
    assert "Nobody backs up (3): AMS, inventory, ITM" in pages["restore"]
    [card] = [card for card in cards if "Backup policy violated on 1 server" in card["title"]]
    assert "2 of 5 databases within policy. Nobody backs up AMS, ITM (2): never backed up" in card["body"]
    for page in pages.values():
        assert "complete" not in page and "ReportServerTempDB" not in page


def test_a_server_whose_every_database_is_kept_is_within_policy_on_every_page(node):
    """The counterweight: its system databases are let off and one more is left out, and nothing is missing anywhere."""
    _whole(node, "PAYDB", "APP")
    node.read(("PAYDB", WHOLE), ("APP", WHOLE), ("ReportServerTempDB", {}))
    for minutes in (120, 60, 0):
        node.collect("BACKUP_AGE", node.system_ages(), at=minutes)
    node.restore("PAYDB", 30)
    node.restore("APP", 31)

    fleet, cards = node.fleet()
    tile, sla, pages = node.tile(), node.sla(), node.pages()
    assert (tile["status"], tile["value"], fleet["status"], fleet["eligible"]) == ("OK", "2/2 compliant", "OK", 2)
    assert (sla.status, sla.good_count, sla.total_count) == ("PASSED", 2, 2)
    assert "compliant 2 of 2 databases within policy backed up 2 by dbabrain" in pages["backup"]
    assert "2 / 2 databases" in pages["restore"] and "Nobody" not in pages["restore"] + pages["backup"]
    assert not [card for card in cards if "Backup policy" in card["title"]]
    assert (node.health_sla().status, node.health_sla().bad_count) == ("PASSED", 0), \
        "nine samples of three databases no backup is asked of failed the SLA of a server whose page said OK"


def test_a_database_that_is_only_late_is_counted_alike_and_named(node):
    """Past its warning and not its limit: *1/2* on the tile and *2 of 2* in the SLA were both said of it."""
    _whole(node, "PAYDB", "APP")
    node.read(("PAYDB", WHOLE), ("OWN", {**WHOLE, "LOG": 100}))
    tile, sla, pages, (fleet, cards) = node.tile(), node.sla(), node.pages(), node.fleet()
    assert (tile["status"], tile["value"]) == ("WARNING", "1/2 compliant")
    assert (sla.status, sla.good_count, sla.total_count) == ("AT_RISK", 1, 2)
    assert "aging 1 of 2 databases within policy" in pages["backup"] and "OWN: LOG 100 min old" in pages["backup"]
    assert (fleet["compliant"], fleet["eligible"]) == (1, 2)
    assert not [card for card in cards if "Backup policy violated" in card["title"]], "late is not violated"


def test_a_server_that_only_lacks_a_full_is_in_the_fleets_card(node):
    """The card was raised on a late log alone: a server whose one gap was a database never backed up was in no card."""
    node.read(("PAYDB", {"FULL": 60, "LOG": 12}), ("DBBK", {}))
    node.policy({**POLICY, "overrides": [*SYSTEM_OFF, {"server_id": SERVER, "types": {"LOG": {"required_for_recovery_models": []}}}]})
    fleet, cards = node.fleet()
    assert fleet["status"] == "CRITICAL" and fleet["logStale"] is False
    assert [card for card in cards if "Backup policy violated on 1 server" in card["title"] and "DBBK" in card["body"]]


def test_a_log_that_stopped_on_a_server_with_its_own_jobs_is_said_on_the_backup_page(node):
    """70.115: its jobs still take the full, and the log stopped nine months ago. It was not on the backup page at all."""
    node.read(("ARDB", {"FULL": 10 * 60, "LOG": 267 * DAY}))
    pages = node.pages()
    assert "backed up 1 by its server" in pages["backup"] and "LOG 267d old" in pages["backup"]
    assert "Nobody backs" not in pages["backup"]
    assert pages["not ours"] == f"{SERVER} sqlserver ARDB 10h old 267d old -" and not pages["restore"]


def test_the_share_the_sla_stores_is_the_share_of_the_databases_within_policy(node):
    """2.7.0.54, SL-7: 0 % stood for a server with 12 of its 20 databases within policy."""
    _whole(node, "PAYDB", "APP")
    node.read(("PAYDB", WHOLE), ("APP", WHOLE), ("AMS", {}), ("ITM", {}), ("CRM", {}))
    result = node.sla()
    assert (result.status, result.good_count, result.total_count, result.actual_percent) == ("FAILED", 2, 5, 40.0)
    assert result.actual_value > result.objective_value == 0.0, "judged by the number of findings, as before"


def test_a_server_whose_every_database_is_within_policy_stores_a_whole_share(node):
    _whole(node, "PAYDB")
    node.read(("PAYDB", WHOLE))
    assert node.sla().actual_percent == 100.0


def test_the_files_without_a_copy_are_waiting_failed_or_never_asked_one(node):
    """2.7.0.54, B-6: *16922 of 16994* did not say whether the rest was on its way or lost."""
    node.backup("full", WHOLE["FULL"])
    node.backup("diff", WHOLE["DIFF"], offload="failed")
    node.backup("log", 20, offload="pending")
    node.backup("log", 12, offload="pending")
    node.backup("full", 40 * DAY, offload=None)
    node.read(("PAYDB", WHOLE))
    assert "1 of 5 1 failed, 2 waiting, 1 taken when its entry copied nothing" in node.pages()["backup"]


def test_a_server_whose_every_file_is_copied_has_nothing_to_add(node):
    _whole(node, "PAYDB")
    node.read(("PAYDB", WHOLE))
    assert "3 of 3" in node.pages()["backup"] and "waiting" not in node.pages()["backup"]


def test_a_server_with_no_log_asked_says_who_decided_that(node):
    """2.7.0.54, I-10: the card asked its reader to confirm a SIMPLE recovery model where an override had said why."""
    note = "a dev server restored from production every night"
    node.policy({**POLICY, "overrides": [{"server_id": SERVER, "note": note, "types": {"LOG": {"required_for_recovery_models": []}}}]})
    _whole(node, "PAYDB")
    node.read(("PAYDB", WHOLE))
    _fleet, cards = node.fleet()
    [card] = [card for card in cards if "no LOG backup requirement" in card["title"]]
    assert f"by policy override: {note}" in card["body"] and "SIMPLE" not in card["body"]


def test_a_server_of_simple_databases_says_that_is_why_it_has_no_log(node):
    node.backup("full", WHOLE["FULL"])
    node.backup("diff", WHOLE["DIFF"])
    rows = node.last_result({"FULL": WHOLE["FULL"], "DIFF": WHOLE["DIFF"]}, at=0)
    node.collect("BACKUP_LAST_RESULT", [{**row, "message": row["message"].replace("recovery_model=FULL", "recovery_model=SIMPLE")} for row in rows])
    _fleet, cards = node.fleet()
    [card] = [card for card in cards if "no LOG backup requirement" in card["title"]]
    assert "SIMPLE recovery model" in card["body"] and "override" not in card["body"]


# ------------------------------------------------------------------------------- the restores


def test_drills_that_never_succeeded_are_said_so_everywhere_with_the_reason(node):
    """2.7.0.45: the store's own backup, tried nine times, read *not drilled yet*."""
    _whole(node, "PAYDB")
    node.read(("PAYDB", WHOLE))
    node.restore("PAYDB", 50, phase="error", why="pg_combinebackup: could not write: no space left")
    node.restore("PAYDB", 5, phase="error", why="SSH command timed out after 60 seconds")

    pages, sla = node.pages(), node.drill_sla()
    for text in (pages["backup"], pages["drill"], sla.reason):
        assert "never restored with success: 2 drills, all failed" in text and "SSH command timed out" in text
    assert "never restored - drills failed" in pages["backup"] and "not drilled yet" not in pages["backup"]
    assert "compliant 1 of 1" in pages["backup"], "the backups themselves are whole"
    assert (sla.status, sla.bad_count, sla.total_count) == ("FAILED", 1, 1)


def test_a_backup_nobody_restored_is_not_called_failed(node):
    _whole(node, "PAYDB")
    node.read(("PAYDB", WHOLE))
    pages, sla = node.pages(), node.drill_sla()
    assert "not drilled yet" in pages["backup"] and "not drilled yet" in pages["drill"] and "failed" not in pages["backup"]
    assert "never restored: no drill of it has run" in sla.reason


def test_one_deadline_is_held_on_every_page_the_servers_tier(node):
    """35 days, asked every 30: *complete* on one page, no deadline on another, late in the SLA."""
    _whole(node, "PAYDB")
    node.read(("PAYDB", WHOLE))
    node.restore("PAYDB", 35 * 24)
    pages, sla = node.pages(), node.drill_sla()
    for text in (pages["backup"], pages["drill"], sla.reason):
        assert "last restored 35d ago; one is asked every 30d" in text
    node.restore("PAYDB", 29 * 24)
    pages, sla = node.pages(), node.drill_sla()
    assert "proven" in pages["backup"] and "proven" in pages["drill"] and sla.status == "PASSED"


def test_a_proof_outlives_the_file_it_was_made_from_on_every_page(node):
    """An Oracle server restored that month read *not drilled yet* once retention had removed the dump."""
    node.backup("full", 20 * DAY)
    node.restore("PAYDB", 19 * 24)
    old = node.catalog.server_backup_files(SERVER)[0]["file_id"]
    node.catalog.set_backup_file(old, state="pruned", offload_state="expired", offload_expired_at=_text(node.ago(DAY)))
    _whole(node, "PAYDB")
    node.read(("PAYDB", WHOLE))
    pages, sla = node.pages(), node.drill_sla()
    assert "proven" in pages["backup"] and "proven" in pages["drill"] and sla.status == "PASSED"


def test_a_page_that_cannot_be_judged_is_not_written_and_says_why(node, capsys):
    """A policy file refused by a field's name left the backup page as it was, and nothing said so."""
    _whole(node, "PAYDB")
    node.read(("PAYDB", WHOLE))
    node.policy({key: value for key, value in POLICY.items() if key != "copy_failed_status"})
    assert backup_restore_report.build_page(sqlite_path=node.path, output_dir=node.tmp / "p", stamp="s", snapshot_date="d", days=7) == ""
    assert "copy_failed_status" in capsys.readouterr().err
