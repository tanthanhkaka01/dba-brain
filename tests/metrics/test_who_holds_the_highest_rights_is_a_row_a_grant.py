"""Who holds an instance's highest rights is a row a grant, so that a login made sysadmin is a new row.

``SECURITY_SERVER_PRINCIPALS`` lists the logins with their roles inside the message, and the comparison of two reads
(``store/inventory_change.py``) reads an item, its value and its unit: a login given sysadmin changed none of them. ``SECURITY_PRIVILEGED_ACCESS``
has the right in the item, on SQL Server, Oracle (8i too) and PostgreSQL.

The files were run on 2026-12-25 on SQL Server 2008 R2, 2022 and 2025, Oracle 8i and 23ai and PostgreSQL 18; what is held here is their form.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from dbabrain.metrics.collectors.store.inventory_change import evaluate

PACKAGE = Path(__file__).resolve().parents[2] / "dbabrain" / "metrics"
CATALOGUE = {metric["metric_code"]: metric for metric in json.loads((PACKAGE / "catalogue" / "metric_definitions.json").read_text(encoding="utf-8"))["metrics"]}
METRIC = CATALOGUE["SECURITY_PRIVILEGED_ACCESS"]
FILES = [variant["file"] for variant in METRIC["variants"] if variant.get("file")]
NEW = ("SECURITY_HOST_LISTENERS", "SECURITY_HOST_LISTENERS_CHANGE", "SECURITY_PRIVILEGED_ACCESS", "SECURITY_PRIVILEGED_ACCESS_CHANGE", "SQL_CONFIGURATION_CHANGE")


def _code(relative):
    text = (PACKAGE / "collectors" / relative).read_text(encoding="utf-8")
    return re.sub(r"\s+", " ", " ".join(line.split("--", 1)[0] for line in text.splitlines()))


def test_every_engine_and_version_of_an_estate_has_its_file():
    assert FILES == ["sqlserver/125_sqlserver_privileged_access.sql", "oracle/132_oracle_privileged_access.sql",
                     "oracle/legacy_8i/132_oracle_privileged_access.sql", "postgresql/091_postgresql_privileged_access.sql"]


@pytest.mark.parametrize("relative", FILES)
def test_no_file_reads_a_password_or_grades_a_holder(relative):
    code = _code(relative)
    assert not re.search(r"password_hash|rolpassword|sql_logins|\bpg_authid\b|user\$|\.password\b", code, re.I), relative
    assert not re.search(r"'(WARNING|CRITICAL|ERROR|OK)'", code), "who holds a right is not wrong by holding it"
    assert "'LOGGING'" in code and "'summary'" in code and "| holder=" in code and "| right=" in code


def test_a_login_that_sees_only_itself_says_so_of_each_section():
    code = _code("sqlserver/125_sqlserver_privileged_access.sql")
    assert "HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW ANY DEFINITION')" in code
    assert "SELECT 0, v.section, 'unreadable', 'unreadable', 'LOGGING'" in code and "WHERE @sees_all = 0" in code
    for section in ("server_role", "server_permission", "impersonate"):
        assert f"'{section}'" in code and f"'{section}:'" in code


def test_sa_is_known_by_its_id_whatever_it_is_called():
    assert "SELECT 'login:sa', s.principal_id" in _code(FILES[0]) and "WHERE s.principal_id = 1" in _code(FILES[0])


@pytest.mark.parametrize("relative", FILES[1:3])
def test_oracle_reads_the_password_file_for_sysdba(relative):
    """SYSDBA is in no view of privileges: it was looked for in dba_sys_privs, where it never is."""
    code = _code(relative)
    assert "v$pwfile_users" in code and "'password_file:'" in code


def test_the_8i_file_uses_nothing_8i_does_not_know():
    code = _code("oracle/legacy_8i/132_oracle_privileged_access.sql")
    assert not re.search(r"\bJOIN\b|\bWITH [a-z_]+ AS\b|\bCASE\b|oracle_maintained", code)


def test_postgresql_names_its_catalog():
    code = _code("postgresql/091_postgresql_privileged_access.sql")
    assert not re.search(r"(?:FROM|JOIN) pg_(?!catalog)", code)


def test_a_login_made_sysadmin_is_a_change():
    row = {"metric_value": "enabled", "metric_unit": "privilege", "result_id": 1}
    before = {"server_role:sysadmin:sa": row, "server_role:dbcreator:helpdesk": row}
    reads = [{"collected_at": "2026-12-25T10:00:00Z", "items": {**before, "server_role:sysadmin:helpdesk": row}}, {"collected_at": "2026-12-25T09:00:00Z", "items": before}]
    env = {name: str(value) for name, value in CATALOGUE["SECURITY_PRIVILEGED_ACCESS_CHANGE"]["collector_env"].items()}
    rows = evaluate({"metric_code": "SECURITY_PRIVILEGED_ACCESS", "as_of": "2026-12-25T10:00:05Z", "state": "ok", "reads": reads}, env)
    assert [(one["metric_item"], one["status"]) for one in rows if one["metric_unit"] == "change"] == [("change:added:server_role:sysadmin:helpdesk", "LOGGING")]


@pytest.mark.parametrize("code", NEW)
def test_the_new_lists_alert_nobody(code):
    """The operator: no alert; they are read on the server's page."""
    metric = CATALOGUE[code]
    assert (metric["connection_error_severity"], metric["execution_error_severity"]) == ("LOGGING", "LOGGING")
    assert set(value for name, value in (metric.get("collector_env") or {}).items() if name.startswith("CHANGE_") and name.endswith("_STATUS")) <= {"LOGGING", "NONE"}


def test_a_setting_of_sql_server_is_told_when_its_value_changes_and_not_when_the_list_grows():
    env = CATALOGUE["SQL_CONFIGURATION_CHANGE"]["collector_env"]
    assert (env["CHANGE_ADDED_STATUS"], env["CHANGE_REMOVED_STATUS"], env["CHANGE_CHANGED_STATUS"]) == ("NONE", "NONE", "LOGGING")
    code = _code("sqlserver/050_sqlserver_configuration.sql")
    for option in ("xp_cmdshell", "Ole Automation Procedures", "Ad Hoc Distributed Queries", "cross db ownership chaining", "external scripts enabled", "default trace enabled"):
        assert f"'{option}'" in code
