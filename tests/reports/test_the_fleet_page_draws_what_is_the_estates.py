"""The fleet page says what is wrong across the estate; what is wrong with one server is on that server's page.

It had 60 cards, 38 of them about one to three servers, and under its matrix each of 77 servers again: its databases, settings, linked
servers, backups. 2.8 MB, and what was wrong everywhere could not be told from what was wrong somewhere. The operator: *the
fleet report is long and too much, only what is common should be there*. What stays is ``page_rules.fleet_cards``.

What must hold: a critical finding is never left out in silence; what is left to the servers' pages is counted; and the row of a
server still says how bad it is and opens its page.
"""

from __future__ import annotations

import copy
import json
import re

import pytest

from dbabrain.lib import page_rules
from dbabrain.reports import inventory_report, page_texts

SHIPPED = json.loads(page_texts.SHIPPED_REPORTS_CONFIG.read_text(encoding="utf-8"))
RULES = SHIPPED["page_rules"]


def _card(sev, servers, key="metric_problem"):
    return {"key": key, "sev": sev, "title": f"{sev} on {servers}", "body": "b", "action": "a", "tags": [f"192.0.2.{n}" for n in range(servers)]}


def _page(models, cards):
    html = inventory_report.render_html({"servers": len(models)}, models, cards, "2026-12-25")
    return html, {name: json.loads(re.search(rf"const {name} = (.*);", html).group(1)) for name in ("SCOPE", "SERVERS", "TRIAGE")}


def test_a_critical_finding_is_a_card_though_it_is_one_servers():
    assert page_rules.on_the_fleet_page(RULES, key="x", severity="crit", servers=1)


@pytest.mark.parametrize("servers, drawn", [(3, False), (10, False), (11, True), (59, True)])
def test_a_warning_is_a_card_when_it_is_the_estates(servers, drawn):
    assert page_rules.on_the_fleet_page(RULES, key="x", severity="warn", servers=servers) is drawn


def test_a_note_is_no_card_but_the_one_the_file_names():
    assert not page_rules.on_the_fleet_page(RULES, key="inventory_notes", severity="info", servers=70)
    assert page_rules.on_the_fleet_page(RULES, key="config_drift", severity="info", servers=1)


def test_the_page_counts_what_it_leaves_to_the_servers_pages():
    _html, data = _page([], [_card("crit", 1), _card("warn", 2), _card("warn", 20), _card("info", 30), _card("info", 2, key="config_drift")])
    assert [card["title"] for card in data["TRIAGE"]] == ["crit on 1", "warn on 20", "info on 2"] and data["SCOPE"]["cards_left"] == 2


def test_two_cards_of_one_address_are_one_server():
    card = {**_card("warn", 1), "tags": ["192.0.2.1"] * 12}
    assert inventory_report.fleet_cards([card]) == ([], 1)


def test_a_server_is_one_row_with_its_verdict_and_its_link_and_not_its_whole_record():
    model = {"server_id": "ACME-1", "server_order": 1, "ip": "192.0.2.1", "role": "ACME-1", "status": "crit", "reportUrl": "server-metrics.html?server=acme-1",
             "backup": {"cov": "Full", "status": "CRITICAL", "worstDatabases": ["SALES"]}, "cfg": {"warns": 3, "xpcmd": 1},
             "os_health": {"cpuPct": 5, "memPct": 80, "services": [{"name": "W32Time", "state": "Stopped", "status": "CRITICAL"}], "topCpu": ["x"]},
             "damaged": [{"said": "a.bak is damaged", "file_id": 7}], "databases": [{"name": "SALES"}], "problems": [{"code": "X"}], "workload": {"a": 1}, "security": {"b": 2}}
    _html, data = _page([model], [])
    [row] = data["SERVERS"]
    assert (row["status"], row["reportUrl"], row["backup"], row["cfg"]) == ("crit", model["reportUrl"], {"cov": "Full", "status": "CRITICAL"}, {"warns": 3})
    assert row["os_health"] == {"cpuPct": 5, "memPct": 80, "services": [{"status": "CRITICAL"}]} and row["damaged"] == [{"said": "a.bak is damaged"}]
    assert not {"databases", "problems", "workload", "security"} & set(row)


def test_every_field_the_matrix_reads_is_in_the_row():
    script = inventory_report.TEMPLATE_HTML.read_text(encoding="utf-8")
    assert set(re.findall(r"\bs\.([A-Za-z_]+)", script)) <= {*inventory_report._ROW_FIELDS, "cfg"}


def test_the_sections_of_one_server_are_gone_and_the_page_says_where_they_are():
    html, _data = _page([], [])
    for gone in ("Server Detail", "Linked Servers", "SQL Configuration Baseline", "Backup &amp; Recovery Posture"):
        assert gone not in html
    assert 'href="backup.html"' in html and "linked servers, services and" in html


def test_a_card_names_the_first_servers_and_counts_the_rest():
    assert inventory_report._named([f"s{n}" for n in range(10)]) == "s0; s1; s2; s3; s4; s5; s6; s7 (+2 more server(s))"
    assert inventory_report._named(["a", "b"]) == "a; b"


@pytest.mark.parametrize("field, value, said", [
    ("critical_from_servers", 0, "whole number, 1 or more"), ("warning_from_servers", True, "whole number"), ("always", "config_drift", "list of texts"), ("extra", 1, "extra is not a field")])
def test_the_rule_said_wrongly_is_refused_by_name(field, value, said):
    document = copy.deepcopy(SHIPPED)
    document["page_rules"]["fleet_cards"][field] = value
    with pytest.raises(ValueError, match=said):
        page_rules.stated_page_rules(document)


def test_a_file_without_the_rule_names_the_step_that_writes_it_and_the_step_does():
    document = copy.deepcopy(SHIPPED)
    del document["page_rules"]["fleet_cards"]
    with pytest.raises(ValueError, match="fleet_cards.*upgrade-config"):
        page_rules.stated_page_rules(document)
    page_rules.state_page_rules(document, SHIPPED)
    assert page_rules.stated_page_rules(document)["fleet_cards"] == RULES["fleet_cards"]
