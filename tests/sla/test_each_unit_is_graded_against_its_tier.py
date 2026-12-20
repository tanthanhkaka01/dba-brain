"""Each unit is graded against its own tier, and a unit nobody placed in a tier is not judged at all.

Until 2.1.0 every database was held to one availability objective (99.9 %), one RTO (7,200 s) and one drill
age (168 h): a lab VM was judged by production's numbers, and a lab outage on the page taught its reader to
ignore red (audit 2026-12-11, gap 2; AWS REL13-BP01 tiers recovery objectives by business impact). The tiers
are data - `tiers` and `tier_assignments` in sla_policies.json - and the code supplies no tier: a unit with
none reads "not judged: no tier", never "tier 2" (rules R50). A report-only tier (non-production) is
measured and shown, never red and never paged. An upgrade changes no verdict by itself: the switch that
turns tier grading on is written `false` into a node's own policies.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dbabrain.common import config_upgrade
from dbabrain.db.backup_restore_history import BackupRestoreHistory
from dbabrain.lib import sla_tiers
from dbabrain.metrics.models import MetricResult
from dbabrain.metrics.storage import MetricStore
from dbabrain.sla.compliance import validate_sla_policies
from dbabrain.sla.models import SlaPolicy, SlaValidationSummary
from dbabrain.sla.policies import parse_sla_policy
from dbabrain.sla.publish import render_html
from conftest import metric_run, whole
from conftest import present_copies

REPO = Path(__file__).resolve().parents[2]
WINDOW_END = "2026-12-07T07:00:00Z"

TIERS = {
    "T1": {"display_name": "Tier 1", "availability_objective_percent": 99.9, "rpo_objective_minutes": 30,
           "rto_objective_seconds": 7200, "restore_drill_max_age_hours": 168, "burn_rate_alerts": "page", "note": ""},
    "T2": {"display_name": "Tier 2", "availability_objective_percent": 98.0, "rpo_objective_minutes": 120,
           "rto_objective_seconds": 28800, "restore_drill_max_age_hours": 720, "burn_rate_alerts": "ticket",
           "note": ""},
    "T3": {"display_name": "Tier 3", "availability_objective_percent": None, "rpo_objective_minutes": 2880,
           "rto_objective_seconds": 86400, "restore_drill_max_age_hours": 2160, "burn_rate_alerts": "none",
           "note": ""},
}


def _tiers(**assigned: str) -> sla_tiers.TierConfig:
    return sla_tiers.parse_tiers({"tiers": TIERS, "tier_assignments": [
        {"server_id": server, "tier": tier} for server, tier in assigned.items()]})


def _data_dir(tmp_path: Path, *servers: str) -> Path:
    data_dir = tmp_path / "data"
    data_dir.mkdir(exist_ok=True)
    (data_dir / "db_instances.json").write_text(json.dumps({"db_instances": [
        whole("db_instance", {"server_id": server, "db_type": "sqlserver", "service_name": "app", "ip": "192.0.2.1",
                              "active": True, "metrics": {"enabled": True}}) for server in servers]}), encoding="utf-8")
    return data_dir


def _availability(**overrides) -> SlaPolicy:
    kwargs = dict(policy_id="INSTANCE_AVAILABILITY", name="Instance availability", db_types=("sqlserver",),
                  metric_codes=("INSTANCE_STATUS",), aggregation="minutes", policy_model="time_slo",
                  objective_percent=99.9, window_hours=1, minimum_sample_count=1, objective_from_tier=True)
    kwargs.update(overrides)
    return SlaPolicy(**kwargs)


def _hour_with_bad_minutes(server: str, bad: int) -> list[MetricResult]:
    """60 minutes of one instance, the first ``bad`` of them failing a measured check."""
    return [MetricResult(target_id=f"{server}/sqlserver/app", server_id=server, ip="192.0.2.1", db_type="sqlserver",
                         db_name="app", metric_code="INSTANCE_STATUS", metric_item="instance", metric_value="1",
                         metric_unit="", status="CRITICAL" if minute < bad else "OK", importance=5, message=None,
                         collected_at=f"2026-12-07T06:{minute:02d}:10Z",
                         error_type="CHECK_FAILED" if minute < bad else None)
            for minute in range(60)]


def _evaluate(tmp_path, servers_bad: dict[str, int], tiers, policy=None):
    store = MetricStore(tmp_path / "dbabrain.sqlite")
    store.initialize()
    samples = [sample for server, bad in servers_bad.items() for sample in _hour_with_bad_minutes(server, bad)]
    store.insert_results(run_id=metric_run(store, 1), results=samples)
    return validate_sla_policies(sqlite_path=tmp_path / "dbabrain.sqlite", policies=[policy or _availability()],
                                 window_end=WINDOW_END, data_dir=_data_dir(tmp_path, *servers_bad), tiers=tiers)


def _by_server(summary: SlaValidationSummary) -> dict[str, object]:
    return {result.target_id.split("/")[0]: result for result in summary.results}


def test_the_same_hour_fails_tier_1_and_passes_tier_2(tmp_path):
    """One bad minute in 60 is 98.33 %: under Tier 1's 99.9 %, over this test's Tier 2 at 98 %."""
    summary = _evaluate(tmp_path, {"CRIT": 1, "STD": 1}, _tiers(CRIT="T1", STD="T2"))
    results = _by_server(summary)

    assert results["CRIT"].status == "FAILED" and results["CRIT"].tier == "T1"
    assert results["CRIT"].objective_value == 99.9
    assert results["STD"].status in ("PASSED", "AT_RISK") and results["STD"].tier == "T2"
    assert results["STD"].objective_value == 98.0


def test_a_report_only_tier_is_measured_and_never_red(tmp_path):
    summary = _evaluate(tmp_path, {"LAB": 30}, _tiers(LAB="T3"))
    lab = _by_server(summary)["LAB"]

    assert lab.status == "REPORTED"
    assert lab.required is False and lab.actual_percent == 50.0
    assert lab.burn_alert == "" and lab.objective_value is None
    assert summary.status == "PASSED"


def test_a_unit_in_no_tier_is_not_judged_and_names_what_is_missing(tmp_path):
    summary = _evaluate(tmp_path, {"NEW": 30}, _tiers())
    new = _by_server(summary)["NEW"]

    assert new.status == "NOT_CONFIGURED"
    assert new.required is False
    assert "no tier is assigned to NEW" in new.reason
    assert summary.status == "PASSED"


def test_no_tier_config_at_all_judges_nobody_by_a_borrowed_number(tmp_path):
    summary = _evaluate(tmp_path, {"ANY": 0}, None)

    assert _by_server(summary)["ANY"].status == "NOT_CONFIGURED"


def test_a_policy_that_does_not_grade_by_tier_keeps_its_own_objective(tmp_path):
    summary = _evaluate(tmp_path, {"STD": 1}, _tiers(STD="T2"), _availability(objective_from_tier=False))
    std = _by_server(summary)["STD"]

    assert std.status == "FAILED" and std.objective_value == 99.9 and std.tier == ""


def test_a_ticket_tier_never_pages(tmp_path):
    burn = [{"severity": "page", "factor": 14.4, "short_window_minutes": 5, "long_window_minutes": 60}]
    policy = _availability(window_hours=24, burn_rate_alerts=tuple(burn))
    summary = _evaluate(tmp_path, {"CRIT": 60, "STD": 60}, _tiers(CRIT="T1", STD="T2"), policy)
    results = _by_server(summary)

    assert results["CRIT"].burn_alert == "page"
    assert results["STD"].burn_alert == "ticket"
    assert results["STD"].status != "BURNING"


def _restore_drill_policy() -> SlaPolicy:
    return SlaPolicy(policy_id="RESTORE_DRILL_RTO_30D", name="Restore drill", policy_model="restore_drill",
                     comparison_operator="<=", target_value=0.0, window_hours=720, rto_target_seconds=7200,
                     objective_from_tier=True)


def _drill_rows(monkeypatch, rows: list[dict]) -> None:
    """The two drill readers, answered from a list: the tier rule is under test, not the catalog's joins."""
    from dbabrain.db import backup_restore_history

    monkeypatch.setattr(backup_restore_history, "drill_rows", lambda conn: [r for r in rows if not r["server_id"]])
    monkeypatch.setattr(backup_restore_history, "catalog_drill_rows", lambda conn: [r for r in rows if r["server_id"]])


def _drill(server: str, database: str, start: str, duration: float) -> dict:
    return {"server_id": server, "database_name": database, "status": "SUCCESS", "restore_start": start,
            "duration_seconds": duration}


def _run_drills(tmp_path, monkeypatch, rows, tiers):
    BackupRestoreHistory(tmp_path / "dbabrain.sqlite").initialize()
    _drill_rows(monkeypatch, rows)
    data_dir = _data_dir(tmp_path, "CRIT", "STD")
    (data_dir / "restore_drill_policy.json").write_text(
        json.dumps({"restore_drill_policy": {"defaults": {"max_age_hours": 168}}}), encoding="utf-8")
    return validate_sla_policies(sqlite_path=tmp_path / "dbabrain.sqlite", policies=[_restore_drill_policy()],
                                 window_end=WINDOW_END, data_dir=data_dir, tiers=tiers).results[0]


def test_a_drill_ten_days_old_is_stale_for_tier_1_and_fresh_for_tier_2(tmp_path, monkeypatch):
    rows = [_drill("CRIT", "crit_db", "2026-11-27T06:00:00Z", 600),
            _drill("STD", "std_db", "2026-11-27T06:00:00Z", 600)]

    result = _run_drills(tmp_path, monkeypatch, rows, _tiers(CRIT="T1", STD="T2"))

    assert result.status == "FAILED" and result.bad_count == 1
    assert "CRIT / crit_db" in result.reason and "std_db" not in result.reason


def test_a_three_hour_restore_misses_tier_1s_rto_and_meets_tier_2s(tmp_path, monkeypatch):
    rows = [_drill("CRIT", "crit_db", "2026-12-06T06:00:00Z", 10800),
            _drill("STD", "std_db", "2026-12-06T06:00:00Z", 10800)]

    result = _run_drills(tmp_path, monkeypatch, rows, _tiers(CRIT="T1", STD="T2"))

    assert result.bad_count == 1
    assert "exceeds target 7200s (T1)" in result.reason


def test_a_drill_whose_row_names_no_server_keeps_the_files_defaults_and_says_its_target(tmp_path, monkeypatch):
    rows = [_drill("", "hist_db", "2026-12-06T06:00:00Z", 9000)]

    result = _run_drills(tmp_path, monkeypatch, rows, _tiers())

    assert result.bad_count == 1 and "exceeds target 7200s" in result.reason


def test_a_drill_of_a_server_in_no_tier_is_named_and_not_judged(tmp_path, monkeypatch):
    rows = [_drill("NEW", "new_db", "2026-01-01T00:00:00Z", 60)]

    result = _run_drills(tmp_path, monkeypatch, rows, _tiers())

    assert result.status == "NOT_CONFIGURED" and result.required is False
    assert "NEW / new_db" in result.reason


@pytest.mark.parametrize("broken, words", [
    ({"tiers": {"T1": {k: v for k, v in TIERS["T1"].items() if k != "rto_objective_seconds"}}},
     "must state rto_objective_seconds"),
    ({"tiers": TIERS, "tier_assignments": [{"server_id": "A", "tier": "T9"}]}, "names tier 'T9'"),
    ({"tiers": TIERS, "tier_assignments": [{"server_id": "A", "tier": "T1"}, {"server_id": "A", "tier": "T2"}]},
     "assigns A twice"),
    ({"tiers": {"T1": dict(TIERS["T1"], burn_rate_alerts="sms")}}, "burn_rate_alerts must be one of"),
])
def test_a_tier_or_an_assignment_that_is_wrong_is_refused_by_name(broken, words):
    with pytest.raises(ValueError, match=words):
        sla_tiers.parse_tiers(broken)


@pytest.mark.parametrize("raw, field", [
    ({"aggregation": "minutes"}, "objective_from_tier"),
    ({"aggregation": "minutes", "objective_from_tier": False}, "unreachable_is_down"),
    ({"policy_model": "restore_drill", "rto_target_seconds": 7200, "comparison_operator": "<=", "target_value": 0},
     "objective_from_tier"),
])
def test_a_policy_the_tiers_apply_to_must_state_its_switches(raw, field):
    policy = {"policy_id": "P", "db_types": ["sqlserver"], "metric_codes": ["INSTANCE_STATUS"], **raw}
    with pytest.raises(ValueError, match=f"must state {field}"):
        parse_sla_policy(policy)


def test_upgrade_config_judges_a_nodes_policies_as_before_and_assigns_nobody(tmp_path):
    (tmp_path / "sla_policies.json").write_text(json.dumps({"sla_policies": [
        {"policy_id": "AVAIL", "aggregation": "minutes"},
        {"policy_id": "DRILL", "policy_model": "restore_drill"},
        {"policy_id": "STATED", "aggregation": "minutes", "objective_from_tier": True, "unreachable_is_down": True},
        {"policy_id": "SAMPLES", "policy_model": "time_slo"},
    ]}), encoding="utf-8")

    config_upgrade.upgrade({"data_dir": str(tmp_path), "dry_run": False, "steps": ["sla-tiers"]})

    document = json.loads((tmp_path / "sla_policies.json").read_text(encoding="utf-8"))
    policies = {item["policy_id"]: item for item in document["sla_policies"]}
    assert (policies["AVAIL"]["objective_from_tier"], policies["AVAIL"]["unreachable_is_down"]) == (False, False)
    assert policies["DRILL"]["objective_from_tier"] is False and "unreachable_is_down" not in policies["DRILL"]
    assert (policies["STATED"]["objective_from_tier"], policies["STATED"]["unreachable_is_down"]) == (True, True)
    assert "objective_from_tier" not in policies["SAMPLES"]
    assert set(document["tiers"]) == {"T1", "T2", "T3"}
    assert document["tier_assignments"] == []
    # A second run finds nothing left to state.
    before = (tmp_path / "sla_policies.json").read_bytes()
    config_upgrade.upgrade({"data_dir": str(tmp_path), "dry_run": False, "steps": ["sla-tiers"]})
    assert (tmp_path / "sla_policies.json").read_bytes() == before


def test_the_page_shows_each_units_tier_and_keeps_a_report_only_unit_out_of_needs_attention(tmp_path):
    tiers = _tiers(CRIT="T1", LAB="T3")
    summary = _evaluate(tmp_path, {"CRIT": 0, "LAB": 30}, tiers)

    page = render_html(summary, recent_runs=[], tiers=tiers)

    assert "Service tiers" in page and "Tier 1" in page
    assert "report only · T3" in page
    attention = page.split("<h2>Needs attention", 1)[1].split("<h2>", 1)[0]
    assert "LAB" not in attention


def test_the_shipped_example_and_estate_files_define_the_same_tiers():
    documents = [json.loads((REPO / name).read_text(encoding="utf-8")) for name in
                 present_copies("data/sla_policies.json", "data/sla_policies.example.json",
                                "dbabrain/sla/catalogue/sla_policies.json")]
    assert all(document["tiers"] == documents[0]["tiers"] for document in documents)
    for document in documents:
        sla_tiers.parse_tiers(document)


def test_every_enabled_database_instance_of_the_estate_is_in_a_tier():
    """The estate's own file: a database added to the inventory gets a tier in the same pass."""
    if not (REPO / "data" / "db_instances.json").exists():
        pytest.skip("no estate in this checkout: data/db_instances.json is the operator's")
    instances = json.loads((REPO / "data" / "db_instances.json").read_text(encoding="utf-8"))["db_instances"]
    tiers = sla_tiers.parse_tiers(json.loads((REPO / "data" / "sla_policies.json").read_text(encoding="utf-8")))
    missing = [item["server_id"] for item in instances
               if str(item.get("db_type") or "").lower() not in ("", "host") and item["server_id"] not in tiers.assignments]
    assert missing == []
