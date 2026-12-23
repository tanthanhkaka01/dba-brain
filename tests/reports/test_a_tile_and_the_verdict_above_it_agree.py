"""A tile and the verdict above it say one thing, on the server page and on the fleet page (2.7.0.51).

On 2026-12-22 a server read WARNING, no critical, over a Backup tile that was CRITICAL: the verdict counted metric rows,
and no row carries what the backup policy says. The other way round, seven servers read CRITICAL whose every critical
finding had its alert silenced by the operator, and nothing beside the word said so. And a backup's age was held to two
limits: the collector's SQL warned at 24 hours, ``backup_policy.json`` at 30, so a nightly backup was amber for an hour
every night under a tile that was green.

The pages are built from one store as a node builds them, and read as a person reads them.
"""

from __future__ import annotations

import json

import pytest

from dbabrain.lib import backup_policy
from dbabrain.reports import server_health
from test_a_backup_card_says_what_is_true_from_the_rows_to_the_reader import DAY, POLICY, SERVER
from test_one_server_has_one_answer_on_every_page import WHOLE, Node, _whole

TO_LOGGING = {"CRITICAL": "LOGGING", "WARNING": "LOGGING"}
CPU = {"metric_item": "cpu_usage", "metric_value": "99", "metric_unit": "percent", "status": "CRITICAL", "message": "cpu 99%"}


class _Node(Node):
    def silence(self, **maps: dict) -> None:
        """The operator's ``severity_map`` of each metric, in the inventory every reader takes it from."""
        path = self.data / "db_instances.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        document["db_instances"][0]["metrics"]["metric_overrides"] = maps
        path.write_text(json.dumps(document), encoding="utf-8")

    def read(self, *databases) -> None:
        """The backup metric, and a host sample beside it: a page without one describes nothing current."""
        super().read(*databases)
        self.often("OS_CPU_USAGE", [{**CPU, "metric_value": "9", "status": "OK", "message": "cpu 9%"}])

    def often(self, code: str, rows: list[dict]) -> None:
        """Three collections an hour apart: a page draws no series of a single sample."""
        for minutes in (120, 60, 0):
            self.collect(code, rows, at=minutes)

    def ages(self, **hours: float | None) -> None:
        """``005``'s rows as its SQL grades them: WARNING at 24 hours, CRITICAL at 48, WARNING for none at all."""
        self.often("BACKUP_AGE", _ages(hours))

    def both(self) -> tuple[dict, dict, dict]:
        """The server page's verdict, its Backup tile, and the server's row on the fleet page."""
        page = self.server_page()
        _scope, [model] = self.models()
        return page["health"], next(area for area in page["areas"] if area["key"] == "backup"), model


def _ages(hours: dict[str, float | None]) -> list[dict]:
    return [{"metric_item": name, "metric_value": None if age is None else str(int(age)), "metric_unit": "hours",
             "status": "WARNING" if age is None else "CRITICAL" if age >= 48 else "WARNING" if age >= 24 else "OK",
             "message": f"Last full/differential backup {age} hours ago for database {name}."} for name, age in hours.items()]


@pytest.fixture
def node(tmp_path, monkeypatch):
    return _Node(tmp_path, monkeypatch)


def test_a_critical_backup_tile_stands_under_a_critical_verdict_that_counts_each_database_once(node):
    """The case that failed: WARNING, 0 critical, over a CRITICAL tile."""
    _whole(node, "PAYDB")
    node.read(("PAYDB", WHOLE), ("AMS", {}), ("ITM", {}))
    node.ages(PAYDB=9, AMS=None, ITM=None)

    verdict, tile, fleet = node.both()
    assert (verdict["status"], tile["status"], fleet["status"]) == ("CRITICAL", "CRITICAL", "crit")
    assert (verdict["critical"], verdict["warning"]) == (2, 0), "two databases, not four rows of them"
    [said] = [found["text"] for found in verdict["findings"]]
    assert said == "Backups outside the policy: Nobody backs up AMS, ITM (2): never backed up"
    assert not verdict["silenced"] and not fleet["silencedOnly"]


def test_a_backup_that_ages_is_a_warning_in_both(node):
    node.backup("full", WHOLE["FULL"])
    node.backup("log", 100)
    node.read(("PAYDB", {"FULL": WHOLE["FULL"], "DIFF": WHOLE["DIFF"], "LOG": 100}))

    verdict, tile, fleet = node.both()
    assert (verdict["status"], tile["status"], fleet["status"]) == ("WARNING", "WARNING", "warn")
    assert (verdict["critical"], verdict["warning"]) == (0, 1)


def test_a_server_within_policy_has_nothing_to_say_beside_its_verdict(node):
    _whole(node, "PAYDB")
    node.read(("PAYDB", WHOLE))
    node.ages(PAYDB=9)

    verdict, tile, fleet = node.both()
    assert (verdict["status"], tile["status"], verdict["findings"]) == ("HEALTHY", "OK", [])
    assert fleet["status"] not in ("crit", "warn")


def test_a_nightly_backup_of_twenty_five_hours_is_held_to_the_policys_thirty(node):
    """The collector's SQL warns at 24 hours: the card, the timeline, the problem list and the fleet were amber by it."""
    late = {**WHOLE, "DIFF": 25 * 60}
    node.backup("full", WHOLE["FULL"])
    node.backup("diff", 25 * 60)
    node.backup("log", WHOLE["LOG"])
    node.read(("PAYDB", late))
    node.ages(PAYDB=25)

    page = node.server_page()
    [card] = [entry for entry in page["series"] + page["cards"] if entry["code"] == "BACKUP_AGE"]
    assert card["severity"] == "OK"
    assert page["problems"] == [] and page["timeline"] == []
    verdict, tile, fleet = node.both()
    assert (verdict["status"], tile["status"]) == ("HEALTHY", "OK") and fleet["severity"]["worst"] == "OK"


def test_the_timeline_keeps_the_night_the_policy_was_broken(node):
    """The counterweight: what the policy calls critical is still on record after it cleared."""
    _whole(node, "PAYDB")
    for hours_ago, age in ((60, 9), (40, 60), (20, 9)):
        node.collect("BACKUP_AGE", _ages({"PAYDB": age}), at=hours_ago * 60)
    node.read(("PAYDB", WHOLE))
    node.ages(PAYDB=9)

    [incident] = node.server_page()["timeline"]
    assert (incident["item"], incident["severity"]) == ("PAYDB", "CRITICAL") and incident["end"]


def test_a_database_the_policy_leaves_out_is_red_nowhere(node):
    """``ReportServerTempDB``: in ``exclude_databases``, so in no tile, and CRITICAL in the problem list by its age."""
    _whole(node, "PAYDB")
    node.read(("PAYDB", WHOLE))
    node.ages(PAYDB=9, ReportServerTempDB=25941)

    page = node.server_page()
    assert page["problems"] == [] and page["health"]["status"] == "HEALTHY"
    _scope, [fleet] = node.models()
    assert fleet["severity"]["worst"] == "OK"


def test_without_a_policy_the_collectors_own_grade_is_all_there_is_and_stays(node):
    node.monkeypatch.setattr("dbabrain.lib.data_sources.load_backup_policy", lambda *_a, **_k: {})
    node.ages(PAYDB=99)

    verdict, tile, fleet = node.both()
    assert (verdict["status"], verdict["critical"]) == ("CRITICAL", 1) and tile["status"] == "UNKNOWN"
    assert fleet["status"] == "crit"


def test_a_server_whose_every_critical_is_silenced_says_so_beside_the_word(node):
    """Graded as it is (2.4.0.3) and told to nobody: the reader has to see both."""
    _whole(node, "PAYDB")
    node.read(("PAYDB", WHOLE), ("AMS", {}))
    node.often("OS_CPU_USAGE", [CPU])
    node.silence(BACKUP_AGE={"severity_map": TO_LOGGING}, OS_CPU_USAGE={"severity_map": TO_LOGGING})

    verdict, tile, fleet = node.both()
    assert (verdict["status"], verdict["silenced"]) == ("CRITICAL", True)
    assert (verdict["critical"], verdict["criticalSilenced"]) == (2, 2)
    assert [found["silencedTo"] for found in verdict["findings"]] == ["LOGGING"]
    assert (fleet["status"], fleet["silencedOnly"], fleet["silenced"]) == ("crit", True, 2)


def test_one_critical_that_is_told_takes_the_mark_away(node):
    _whole(node, "PAYDB")
    node.read(("PAYDB", WHOLE), ("AMS", {}))
    node.often("OS_CPU_USAGE", [CPU])
    node.silence(OS_CPU_USAGE={"severity_map": TO_LOGGING})

    verdict, _tile, fleet = node.both()
    assert (verdict["status"], verdict["silenced"], verdict["criticalSilenced"]) == ("CRITICAL", False, 1)
    assert (fleet["status"], fleet["silencedOnly"], fleet["silenced"]) == ("crit", False, 1)


def test_a_database_silenced_by_name_is_said_apart_from_one_that_is_told(node):
    """192.0.2.53's map names databases one by one."""
    _whole(node, "PAYDB")
    node.read(("PAYDB", WHOLE), ("AMS", {}), ("ITM", {}))
    node.silence(BACKUP_AGE={"metric_item_overrides": {"AMS": {"severity_map": TO_LOGGING}}})

    findings = {found["silencedTo"]: found for found in node.server_page()["health"]["findings"]}
    assert "AMS" in findings["LOGGING"]["text"] and "ITM" not in findings["LOGGING"]["text"]
    assert "ITM" in findings[""]["text"] and "AMS" not in findings[""]["text"]


def test_a_page_whose_samples_are_old_does_not_say_critical_by_them():
    """A damaged file is read from the catalog and holds on a stale page (2.4.0.2); a backup's age is a sample."""
    late = [{"severity": "CRITICAL", "area": "backup", "text": "x", "count": 3, "silencedTo": ""}]
    assert server_health.build_health([], [], now=2_000_000_000, findings=late)["status"] == "UNKNOWN"
    assert server_health.build_health([], [], now=2_000_000_000, findings=[{**late[0], "fromCatalog": True}])["status"] == "CRITICAL"


def test_a_plan_that_asks_no_differential_leaves_its_age_uncoloured_and_unexcused(node):
    """A type the policy does not ask of a database it does judge: no grade, and no word that nothing is asked of it."""
    assert POLICY["defaults"]["types"]["DIFF"]["required"] is False
    _whole(node, "PAYDB")
    node.read(("PAYDB", WHOLE))
    judged = node.server_page()["backup"]

    rule = backup_policy.rule_of_row(judged, "BACKUP_LAST_RESULT", "PAYDB / DIFF")
    assert (rule["state"], rule["asked"]) == ("NOT_REQUIRED", True)
    assert backup_policy.rule_of_row(judged, "BACKUP_LAST_RESULT", "PAYDB / LOG")["critical_hours"] == 2
    [entry] = server_health.leave_to_the_policy([{"code": "BACKUP_LAST_RESULT", "item": "PAYDB / DIFF", "status": "WARNING",
                                                  "message": "9 days", "points": [[1, 216.0, "WARNING"]]}], judged)
    assert (entry["status"], entry["message"], entry["points"]) == ("OK", "9 days", [[1, 216.0, "OK"]])


def test_a_sample_the_hour_does_not_bear_out_holds_neither_page_red(node):
    """The CPU is judged on its window: one reading of 99 % in a quiet hour was CRITICAL on the fleet page, which counted the
    stored status, and no finding on the server's own."""
    _whole(node, "PAYDB")
    node.read(("PAYDB", WHOLE))
    for minutes in range(55, 0, -5):
        node.collect("OS_CPU_USAGE", [{**CPU, "metric_value": "9", "status": "OK"}], at=minutes)
    node.collect("OS_CPU_USAGE", [CPU])

    verdict, _tile, fleet = node.both()
    assert verdict["status"] == "HEALTHY" and fleet["severity"]["critical_codes"] == [] and fleet["status"] != "crit"
