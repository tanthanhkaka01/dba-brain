"""A policy that counts databases counts the ones its file says it counts (1.525).

The incident: one SQL Server's CHECKDB row read 3 / 8 FAILED. The five databases its backups protect had
not been checked for 121 days - all five bad - and master, model and msdb, never checked, were read as
LOGGING, which the policy counts as good. The three "good" were system databases and the eight were
nobody's count of the server: the operator counts five. A counting policy (``current_state``,
``finding_inventory``) therefore states its ``database_scope`` in ``data/sla_policies.json`` - ``user``
or ``all`` - and the code supplies none. The system databases ``user`` leaves out are named on a line
of their own: out of the count, never out of sight.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dbabrain.common import config_upgrade
from dbabrain.lib import sla_scope
from dbabrain.sla import compliance
from dbabrain.sla.models import SlaPolicy
from dbabrain.sla.policies import parse_sla_policy
from conftest import present_copies

ROOT = Path(__file__).resolve().parents[2]
WINDOW = ("2026-12-09T09:24:00Z", "2026-12-10T09:24:00Z")
TARGET = "SRV-1/sqlserver/SALES"
USER_DATABASES = ("ACME_Prod", "ACME_STG", "SALES_BK", "SALES_Prod", "SHOP_Prod")


def _row(item, status):
    return {"status": status, "error_type": "", "collected_at": "2026-12-09T18:00:11Z",
            "metric_code": "DATABASE_CHECKDB", "metric_value": "", "metric_item": item,
            "db_type": "sqlserver", "target_id": TARGET}


def _the_server_of_the_incident():
    return ([_row(name, "WARNING") for name in USER_DATABASES]
            + [_row(name, "LOGGING") for name in ("master", "model", "msdb")])


def _checkdb(scope):
    return SlaPolicy(policy_id="SQLSERVER_RECOVERY_CHECKDB_7D", name="CHECKDB",
                     metric_codes=("DATABASE_CHECKDB",), policy_model="current_state",
                     minimum_sample_count=1, database_scope=scope)


def test_a_user_scoped_checkdb_row_counts_the_five_databases_not_eight():
    result = compliance._build_result(_checkdb("user"), TARGET, _the_server_of_the_incident(), *WINDOW)

    assert (result.good_count, result.total_count) == (0, 5)
    assert result.status == "FAILED"
    assert result.affected_objects == 5


def test_the_system_databases_left_out_are_named_on_a_line_of_their_own():
    result = compliance._build_result(_checkdb("user"), TARGET, _the_server_of_the_incident(), *WINDOW)

    assert result.not_counted == "system databases master LOGGING, model LOGGING, msdb LOGGING"


def test_an_all_scoped_policy_counts_every_item_as_before():
    result = compliance._build_result(_checkdb("all"), TARGET, _the_server_of_the_incident(), *WINDOW)

    assert (result.good_count, result.total_count) == (3, 8)
    assert result.not_counted == ""


def test_an_item_naming_a_system_database_as_its_last_part_is_a_system_database():
    assert sla_scope.is_system_database("sqlserver", "PLACEMENT | msdb")
    assert not sla_scope.is_system_database("sqlserver", "PLACEMENT | ACME_PROD")
    assert sla_scope.is_system_database("postgresql", "template1")


def test_a_counting_policy_that_states_no_scope_is_refused():
    raw = {"policy_id": "P", "db_types": ["sqlserver"], "metric_codes": ["DATABASE_CHECKDB"],
           "policy_model": "current_state"}

    with pytest.raises(ValueError, match="must state database_scope"):
        parse_sla_policy(raw)


def test_an_unknown_scope_is_refused():
    raw = {"policy_id": "P", "db_types": ["sqlserver"], "metric_codes": ["DATABASE_CHECKDB"],
           "policy_model": "current_state", "database_scope": "protected"}

    with pytest.raises(ValueError, match="invalid database_scope"):
        parse_sla_policy(raw)


def test_a_time_slo_needs_no_scope():
    raw = {"policy_id": "P", "db_types": ["sqlserver"], "metric_codes": ["INSTANCE_STATUS"]}

    assert parse_sla_policy(raw).database_scope == "all"


@pytest.mark.parametrize("name", present_copies("data/sla_policies.json", "data/sla_policies.example.json",
                                                "dbabrain/sla/catalogue/sla_policies.json"))
def test_every_counting_policy_this_tree_ships_states_its_scope(name):
    document = json.loads((ROOT / name).read_bytes().decode("utf-8-sig"))
    missing = [item["policy_id"] for item in document["sla_policies"]
               if sla_scope.needs_scope(item.get("policy_model") or "time_slo")
               and item.get("database_scope") not in sla_scope.DATABASE_SCOPES]

    assert missing == []


def test_upgrade_config_writes_how_a_policy_counted_into_one_that_states_none(tmp_path):
    (tmp_path / "sla_policies.json").write_text(json.dumps({"sla_policies": [
        {"policy_id": "STATE", "policy_model": "current_state"},
        {"policy_id": "STATED", "policy_model": "finding_inventory", "database_scope": "user"},
        {"policy_id": "TIME", "policy_model": "time_slo"},
    ]}), encoding="utf-8")

    _message, answer = config_upgrade.upgrade({"data_dir": str(tmp_path), "dry_run": False,
                                               "steps": ["sla-database-scope"]})

    policies = {item["policy_id"]: item for item in
                json.loads((tmp_path / "sla_policies.json").read_text(encoding="utf-8"))["sla_policies"]}
    assert policies["STATE"]["database_scope"] == "all"
    assert policies["STATED"]["database_scope"] == "user"
    assert "database_scope" not in policies["TIME"]
    assert answer["records_changed"] == 1
