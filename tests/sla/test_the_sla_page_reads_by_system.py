"""The SLA page is read by system: the service or cluster a machine belongs to, as its record states it.

The operator, 2026-12-21 (ORD 552): *the SLA page should be viewable by cluster, because an SLA usually
belongs to a service or a cluster; today it is hard to read - lots of information, not organised
sensibly*; and *dbabrain is common to every database and VM - nothing made for one estate's cluster*.
The page grouped by engine only, so one D365 cluster sat under SQL Server, Host only and Other at once,
and every instance with a finding was open: 54 of 54 blocks, 49,512 px of page.

What these hold: one field on the instance record, ``system``, is the grouping; a record that states
none is *No system set* and a server with no record is *Not in the inventory* - each a state the page
says, never a system guessed from a site, an environment or a host name; a machine of a system that no
policy graded is named; the engine is read from the record. The code names no system at all.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from dbabrain.lib import models
from dbabrain.sla import cli as sla_cli
from dbabrain.sla import publish
from dbabrain.sla.models import SlaPolicyResult, SlaValidationSummary
from dbabrain.sla.publish import publish_html, render_html

REPO = Path(__file__).resolve().parents[2]


def _result(target_id, status="PASSED", *, policy_id="AVAIL", domain="availability", current_status="OK"):
    return SlaPolicyResult(
        policy_id=policy_id, name=policy_id, target_id=target_id, scope="instance",
        category=domain, domain=domain, status=status, objective_percent=99.0, actual_percent=100.0,
        error_budget_percent=1.0, budget_consumed_percent=0.0, budget_remaining_percent=100.0,
        total_count=10, good_count=10, bad_count=0, no_data=False,
        window_hours=24, window_start="2026-12-20T00:00:00Z", window_end="2026-12-21T00:00:00Z",
        current_status=current_status,
    )


def _summary(results) -> SlaValidationSummary:
    return SlaValidationSummary(
        status="FAILED" if any(r.status == "FAILED" for r in results) else "PASSED",
        policy_count=2, result_count=len(results),
        passed_count=sum(1 for r in results if r.status == "PASSED"),
        at_risk_count=0, failed_count=sum(1 for r in results if r.status == "FAILED"),
        no_data_count=0, window_end="2026-12-21T00:00:00Z", results=tuple(results),
    )


def _record(server_id, db_type, *, system=None, active=True, **extra):
    record = {"server_id": server_id, "site": "ACME", "environment": "prod", "ip": "192.0.2.1",
              "db_type": db_type, "active": active, "owner": "DBA", "note": ""}
    if system is not None:
        record["system"] = system
    record.update(extra)
    return record


#: ERP-MAIN is a database and two application hosts, one host not graded by anything; HR has one
#: failing instance; LONE states no system; GHOST has results but no record.
INVENTORY = [
    _record("ERP-DB", "sqlserver", system="ERP-MAIN"),
    _record("ERP-APP1", "host", system="ERP-MAIN", server_name="ERP-APP01", target_id="ERP-APP1/ERP-APP01"),
    _record("ERP-APP2", "host", system="ERP-MAIN"),
    _record("ERP-OLD", "host", system="ERP-MAIN", active=False),
    _record("HR-DB", "sqlserver", system="HR"),
    # Named like an ERP machine, on the ERP's site: still no system - a name is not a statement.
    _record("LONE", "postgresql", server_name="ERP-AOS09"),
]

RESULTS = [
    _result("ERP-DB/sqlserver/ARDB"),
    _result("ERP-DB/sqlserver/ARDB", "FAILED", policy_id="BACKUP_RPO", domain="backup", current_status="BAD"),
    # The host registered with target_id <server_id>/<host name>: the middle segment is not an engine.
    _result("ERP-APP1/ERP-APP01", policy_id="CPU", domain="capacity"),
    _result("HR-DB/sqlserver/HR", "FAILED", policy_id="AVAIL"),
    _result("HR-DB/sqlserver/HR", "FAILED", policy_id="BLOCKING", domain="performance", current_status="BAD"),
    _result("LONE/postgresql/store"),
    _result("GHOST/oracle/SALES"),
]


def _page(results=RESULTS, inventory=INVENTORY) -> str:
    return render_html(_summary(results), recent_runs=[], inventory=inventory)


def _section(page: str, key: str) -> str:
    start = page.index(f'<section class="sys" id="{key}"')
    return page[start:page.index("</section>", start)]


def _system_row(page: str, label: str) -> str:
    table = page[page.index('<table id="by-system">'):]
    start = table.index(f">{label}<")
    return table[start:table.index("</tr>", start)]


def test_the_machines_of_one_system_are_read_together_whatever_their_engine():
    erp = _section(_page(), "sys-erp-main")
    assert "ERP-DB" in erp and "ERP-APP1" in erp
    assert "SQL Server" in erp and "Host only" in erp
    assert "HR-DB" not in erp and "LONE" not in erp


def test_a_record_that_states_no_system_is_said_to_have_none_never_given_one_by_its_name():
    page = _page()
    unset = _section(page, "sys-no-system-set")
    assert "LONE" in unset
    assert "state no <code>system</code>" in unset
    assert "LONE" not in _section(page, "sys-erp-main")


def test_a_server_with_no_record_is_not_in_the_inventory():
    unlisted = _section(_page(), "sys-not-in-the-inventory")
    assert "GHOST" in unlisted and "no record in db_instances.json" in unlisted


def test_without_the_inventory_every_instance_is_not_in_the_inventory():
    page = _page(inventory=None)
    assert '<section class="sys" id="sys-not-in-the-inventory"' in page
    assert "sys-erp-main" not in page and "sys-no-system-set" not in page


def test_an_active_machine_of_a_system_that_no_policy_graded_is_named():
    erp = _section(_page(), "sys-erp-main")
    assert "Graded by no SLA policy this run (1):" in erp
    assert "ERP-APP2" in erp
    assert "ERP-OLD" not in erp, "a switched-off machine is not a gap"
    assert "2 instances graded" in erp and "3 active in the inventory" in erp


def test_the_engine_is_the_records_db_type_not_a_host_name_in_the_target_id():
    page = _page()
    row = page[page.index('data-inst="ERP-APP1"'):]
    row = row[:row.index("</tr>")]
    assert "Host only" in row and "Other" not in row


def test_the_system_table_puts_the_worst_system_first_and_the_states_after_the_systems():
    page = _page()
    table = page[page.index('<table id="by-system">'):page.index("</table>", page.index('<table id="by-system">'))]
    order = [table.index(f">{label}<") for label in ("HR", "ERP-MAIN", "No system set", "Not in the inventory")]
    assert order == sorted(order)
    hr = _system_row(page, "HR")
    assert '<span class="crit-text">2</span>' in hr, "two failed checks"
    assert "0 of 2" in hr


def test_the_filter_offers_every_system_and_a_link_can_name_one():
    page = _page()
    bar = page[page.index('<div class="ffilters fbar"'):page.index("</div>", page.index('<div class="ffilters fbar"'))]
    for label in ("ERP-MAIN", "HR", "No system set", "Not in the inventory"):
        assert f'data-name="{label}"' in bar
    assert 'new URLSearchParams(location.search).get("system")' in page


def test_no_instance_block_is_open_when_the_page_is_drawn():
    assert re.search(r'<details class="inst"[^>]*\sopen', _page()) is None


def test_a_system_name_from_the_estate_is_escaped():
    inventory = [_record("X-DB", "sqlserver", system='<b onmouseover="x">')]
    page = _page(results=[_result("X-DB/sqlserver/x")], inventory=inventory)
    assert '<b onmouseover="x">' not in page
    assert "&lt;b onmouseover=&quot;x&quot;&gt;" in page


def test_the_code_names_no_system_the_estate_states():
    """dbabrain is common to every estate: no system of one is written in the page's code."""
    inventory = REPO / "data" / "db_instances.json"
    if not inventory.exists():
        pytest.skip("no estate in this checkout: data/db_instances.json is the operator's")
    systems = {str(record.get("system")) for record in json.loads(inventory.read_text(encoding="utf-8"))["db_instances"]
               if record.get("system")}
    source = Path(publish.__file__).read_text(encoding="utf-8")
    if not systems:
        pytest.skip("the estate states no system on any record")
    assert [system for system in systems if system in source] == []


def test_publishing_writes_the_page_read_by_system(tmp_path):
    path = publish_html(_summary(RESULTS), recent_runs=[], out_dir=tmp_path, inventory=INVENTORY)
    assert '<section class="sys" id="sys-erp-main"' in path.read_text(encoding="utf-8")


def test_the_scheduled_run_hands_the_page_the_nodes_inventory(tmp_path, monkeypatch):
    (tmp_path / "db_instances.json").write_text(json.dumps({"db_instances": INVENTORY}), encoding="utf-8")
    seen = {}

    class _Store:
        def fetch_recent_runs(self, *, limit):
            return []

        def fetch_previous_state(self, *, before_run_id):
            return None

    monkeypatch.setattr(sla_cli.SlaStore, "from_config", classmethod(lambda cls, config: _Store()))
    monkeypatch.setattr(sla_cli, "publish_html", lambda summary, **kwargs: seen.update(kwargs) or tmp_path / "sla.html")
    config = SimpleNamespace(runtime_dir=tmp_path, data_dir=tmp_path)
    sla_cli._maybe_publish_web(SimpleNamespace(web_dir=str(tmp_path)), config, _summary(RESULTS))
    assert [record["server_id"] for record in seen["inventory"]] == [record["server_id"] for record in INVENTORY]
    assert seen["inventory"][0]["system"] == "ERP-MAIN"


@pytest.mark.parametrize("path", ["data/shared_config_objects.json", "data/shared_config_objects.example.json",
                                  "dbabrain/common/catalogue/shared_config_objects.json"])
def test_the_field_is_declared_optional_for_every_engine_in_each_copy_of_the_reference(path):
    file = REPO / path
    if not file.exists():
        pytest.skip(f"{path} is not in this checkout")
    entry = next(item for item in json.loads(file.read_text(encoding="utf-8"))["shared_config_objects"]
                 if item["object"] == "db_instance")
    field = next(item for item in entry["fields"] if item["field"] == "system")
    assert field["type"] == "string" and field["required"] is False
    assert set(field["required_by"].values()) == {"optional"}


def test_the_record_model_takes_a_system_and_refuses_a_blank_one():
    model = models.MODELS["db_instance"]
    base = {key: value for key, value in _record("M-1", "sqlserver").items() if key != "note"}
    assert model.model_validate({**base, "system": "ERP-MAIN"}).system == "ERP-MAIN"
    assert model.model_validate(base).system is None
    with pytest.raises(ValueError):
        model.model_validate({**base, "system": "  "})
