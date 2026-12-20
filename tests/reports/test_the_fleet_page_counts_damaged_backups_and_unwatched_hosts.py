"""The fleet inventory page counts damaged backup files and hosts whose OS nobody watches (2.4.0.2).

The server page's verdict counts both beside the metrics; the fleet page renders from the merged inventory file, so the
two facts travel in it as blocks of their own (``damaged_backups``, ``os_unwatched``) and the fleet page reads them the
way the server page does: a damaged file within its restore window is CRITICAL even on a server whose samples are old,
an unwatched OS is a WARNING (the operator: *no more states*), and each has a card in Priority Attention, a count at
the top and a column.
"""

from __future__ import annotations

from datetime import datetime, timezone

from dbabrain.lib import inventory_render
from dbabrain.reports import server_health
from dbabrain.reports.inventory_report import build_models, build_triage, render_html

ITEM = {"file": "SALES_LOG_2", "database": "SALES", "type": "LOG", "at": "2026-12-18T01:50:46Z",
        "why": "Data error (cyclic redundancy check).", "gap": "", "reach": 86400}
DAMAGED = [{**ITEM, "said": server_health.damaged_said(ITEM)}]
OFF = {"reason": "the cmd collector is switched off", "collector": "cmd", "since": "2026-12-01T00:00:00Z", "why": "noisy"}
UNWATCHED = {**OFF, "said": server_health.unwatched_said(OFF)}


def _srv(server_id, **extra):
    return {"server_id": server_id, "company_code": "ACME", "ip": "10.0.0.1", "databases": [],
            "inventory_status": {}, **extra}


def test_both_blocks_travel_in_the_merged_inventory_file():
    assert {"damaged_backups", "os_unwatched"} <= set(inventory_render.HEALTH_BLOCKS)


def test_a_damaged_backup_makes_the_server_critical_even_when_its_samples_are_old():
    _scope, [model] = build_models({"servers": [_srv("S1", damaged_backups=DAMAGED)]})

    assert model["status"] == "crit"


def test_an_unwatched_os_is_a_warning_and_no_state_of_its_own():
    fresh = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    watched = _srv("S1", health_as_of=fresh, os_health={"cpu": {"usage_percent": 5, "status": "OK"}})

    _scope, models = build_models({"servers": [watched, {**watched, "server_id": "S2", "os_unwatched": UNWATCHED}]})

    assert [m["status"] for m in models] == ["ok", "warn"]


def test_the_scope_counts_damaged_files_and_unwatched_servers():
    scope, _models = build_models({"servers": [_srv("S1", damaged_backups=DAMAGED + DAMAGED),
                                               _srv("S2", os_unwatched=UNWATCHED), _srv("S3")]})

    assert (scope["damaged_files"], scope["damaged_servers"], scope["os_unwatched"]) == (2, 1, 1)


def test_priority_attention_has_a_card_for_each_naming_the_server_and_the_file():
    _scope, models = build_models({"servers": [_srv("S1", damaged_backups=DAMAGED), _srv("S2", os_unwatched=UNWATCHED)]})

    cards = {card["sev"]: card for card in build_triage(models)[:2]}

    assert "SALES_LOG_2" in cards["crit"]["body"] and "S1" in cards["crit"]["body"]
    assert "OS not watched - the cmd collector is switched off" in cards["warn"]["body"]


def test_the_page_renders_both_columns_and_both_counts():
    scope, models = build_models({"servers": [_srv("S1", damaged_backups=DAMAGED)]})

    html = render_html(scope, models, build_triage(models), "2026-12-18")

    assert "Damaged backups" in html and "OS not watched" in html and "damagedCell" in html
