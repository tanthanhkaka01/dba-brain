"""A finding the operator calls a standing debt is listed and scored, and does not hold a server CRITICAL (2.7.0.47).

On 2026-12-23, 70 of 77 servers read CRITICAL, 47 of them by the age of their patches alone: true, and the same every day,
so the server that broke that morning stood among them. Which findings are a debt is not the page's to say.
``reports_config.json`` ``page_rules.standing_debt`` names them, and names none as shipped; an SLA policy says it with
``report_only``.
"""

from __future__ import annotations

import json

import pytest

from dbabrain.common import config_upgrade
from dbabrain.lib import page_rules
from dbabrain.reports import page_texts
from test_a_tile_and_the_verdict_above_it_agree import CPU, TO_LOGGING, _Node


def shipped_reports_config() -> dict:
    return json.loads(page_texts.SHIPPED_REPORTS_CONFIG.read_text(encoding="utf-8"))


PATCHES = {"metric_item": "patch_age", "metric_value": "382", "metric_unit": "days", "status": "CRITICAL",
           "message": "days_since_last_update=382, warn_at_days=45, critical_at_days=90"}


class _Debtor(_Node):
    """A node whose reports_config.json is its own."""

    def debt(self, *metrics: str, at_most: str = "WARNING") -> None:
        document = shipped_reports_config()
        document["page_rules"]["standing_debt"] = {"metrics": list(metrics), "verdict_at_most": at_most}
        path = self.data / f"reports_config_{len(metrics)}_{at_most}.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        self.monkeypatch.setattr(page_texts, "REPORTS_CONFIG", path)

    def page_and_row(self) -> tuple[dict, dict, list[dict]]:
        from dbabrain.reports import inventory_report

        _scope, models = self.models()
        return self.server_page(), models[0], inventory_report.build_triage(models)


@pytest.fixture
def node(tmp_path, monkeypatch):
    found = _Debtor(tmp_path, monkeypatch)
    found.often("OS_CPU_USAGE", [{**CPU, "metric_value": "9", "status": "OK"}])
    found.often("OS_PATCH_AGE", [PATCHES])
    return found


def test_as_shipped_nothing_is_a_debt_and_patch_age_holds_the_server_critical(node):
    """No level is changed by this version: which finding is a debt is the operator's."""
    assert shipped_reports_config()["page_rules"]["standing_debt"] == {"metrics": [], "verdict_at_most": "WARNING"}
    node.debt()
    page, fleet, cards = node.page_and_row()
    assert (page["health"]["status"], page["health"]["critical"], fleet["status"]) == ("CRITICAL", 1, "crit")
    assert [card["sev"] for card in cards if card["title"].startswith("Patch age")] == ["crit"]


def test_a_debt_is_a_warning_to_the_verdict_and_counted_apart_on_both_pages(node):
    node.debt("OS_PATCH_AGE")
    page, fleet, cards = node.page_and_row()
    health = page["health"]
    assert (health["status"], health["critical"], health["warning"], health["standingDebt"]) == ("WARNING", 0, 0, 1)
    assert fleet["status"] == "warn" and fleet["severity"]["critical_codes"] == [] and fleet["severity"]["debt_rows"] == 1
    [problem] = page["problems"]
    assert (problem["code"], problem["severity"]) == ("OS_PATCH_AGE", "CRITICAL"), "its grade is what it was"
    [card] = [card for card in cards if "Patch age" in card["body"]]
    assert card["title"] == "Standing debt - 1 item(s) on 1 server(s)" and card["sev"] == "info"


def test_a_debt_costs_the_score_what_it_did(node):
    node.debt()
    before = node.server_page()["health"]["score"]
    node.debt("OS_PATCH_AGE")
    assert node.server_page()["health"]["score"] == before < 100


def test_the_operator_may_take_it_out_of_the_verdict_altogether(node):
    node.debt("OS_PATCH_AGE", at_most="OK")
    page, fleet, _cards = node.page_and_row()
    assert page["health"]["status"] == "HEALTHY" and fleet["severity"]["worst"] == "OK"


def test_a_server_that_broke_is_critical_beside_its_debt(node):
    """The reason for all of it."""
    node.debt("OS_PATCH_AGE")
    node.often("OS_CPU_USAGE", [CPU])
    page, fleet, _cards = node.page_and_row()
    assert (page["health"]["status"], page["health"]["critical"], page["health"]["standingDebt"]) == ("CRITICAL", 1, 1)
    assert fleet["status"] == "crit" and fleet["severity"]["critical_codes"] == ["OS_CPU_USAGE"]


def test_a_debt_that_is_told_does_not_hide_that_every_critical_is_silenced(node):
    node.debt("OS_PATCH_AGE")
    node.often("OS_CPU_USAGE", [CPU])
    node.silence(OS_CPU_USAGE={"severity_map": TO_LOGGING})
    page, fleet, _cards = node.page_and_row()
    assert page["health"]["silenced"] and fleet["silencedOnly"]


@pytest.mark.parametrize(("stated", "named"), [
    (None, "standing_debt"), ({"metrics": []}, "verdict_at_most"), ({"metrics": "OS_PATCH_AGE", "verdict_at_most": "WARNING"}, "metrics"),
    ({"metrics": [], "verdict_at_most": "CRITICAL"}, "verdict_at_most")])
def test_a_setting_that_is_missing_or_no_answer_is_refused_by_name(stated, named):
    document = shipped_reports_config()
    document["page_rules"].pop("standing_debt")
    if stated is not None:
        document["page_rules"]["standing_debt"] = stated
    with pytest.raises(ValueError, match=named):
        page_rules.stated_page_rules(document)


def test_an_upgraded_node_gets_the_setting_with_no_metric_in_it(tmp_path):
    document = shipped_reports_config()
    document["page_rules"].pop("standing_debt")
    document["page_texts"]["fleet_cards"].pop("standing_debt")
    path = tmp_path / "reports_config.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    config_upgrade.upgrade({"data_dir": str(tmp_path), "dry_run": False, "steps": ["report-texts"]})
    written = json.loads(path.read_text(encoding="utf-8"))
    assert written["page_rules"]["standing_debt"]["metrics"] == [] and "standing_debt" in written["page_texts"]["fleet_cards"]
