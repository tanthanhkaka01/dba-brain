"""How a database instance is guarded and what it opens, on SQL Server, Oracle and PostgreSQL: the database's half of a server's state.

Tried on 2026-12-25 on SQL Server 2008 R2 RTM, 2012, 2022 and 2025 (Windows and Linux), Oracle 8i and 26ai and PostgreSQL 18; what is held here is what those
runs showed can go wrong: a view a version does not have stopping the whole file, a list cut by a missing right that reads as whole, a password on
its way into the store.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[2] / "dbabrain" / "metrics"
CATALOGUE = {metric["metric_code"]: metric for metric in json.loads((PACKAGE / "catalogue" / "metric_definitions.json").read_text(encoding="utf-8"))["metrics"]}
FILES = [variant["file"] for variant in CATALOGUE["SECURITY_INSTANCE_DEFENCES"]["variants"] if variant.get("file")]
SQLSERVER, ORACLE, ORACLE_8I, POSTGRESQL = FILES


def _code(relative):
    text = (PACKAGE / "collectors" / relative).read_text(encoding="utf-8")
    return re.sub(r"\s+", " ", " ".join(line.split("--", 1)[0] for line in text.splitlines()))


@pytest.mark.parametrize("relative", FILES)
def test_no_file_reads_a_password_and_none_grades(relative):
    code = _code(relative)
    assert not re.search(r"password_hash|rolpassword|link\$|umoptions|srvoptions|r\.options|, options\b", code, re.I), relative
    assert not re.search(r"'(WARNING|CRITICAL|ERROR|OK)'", code) and "'LOGGING'" in code
    for fact in ("kind=", "what=", "state=", "detail="):
        assert fact in code


def test_a_view_the_oldest_version_lacks_costs_its_own_row_alone():
    code = _code(SQLSERVER)
    assert "EXEC (N'SELECT ''service:'' + s.servicename" in code, "2008 R2 RTM has no dm_server_services: named outside a text it stops the file"
    assert code.count("BEGIN TRY") >= 8 and "('service', 'unreadable', 'unreadable'" in code


def test_a_login_that_sees_its_own_rows_alone_says_so():
    code = _code(SQLSERVER)
    assert "HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW ANY DEFINITION')" in code and "SELECT 0, v.section, 'unreadable', 'unreadable'" in code


def test_a_linked_server_says_as_whom_everybody_logs_on_over_there():
    assert "ELSE 'everybody as ' || l.username" in _code(ORACLE) and "ELSE 'everybody as ' + l.remote_name" in _code(SQLSERVER)


def test_the_number_of_sessions_is_no_part_of_the_comparison():
    """It is another one each hour: compared, every read would be a change."""
    for relative in FILES:
        assert re.search(r"'instance',.{0,80}'summary'", _code(relative)), relative


def test_the_8i_file_uses_nothing_8i_does_not_know():
    assert not re.search(r"\bJOIN\b|\bCASE\b|oracle_maintained|audit_unified|defpwd", _code(ORACLE_8I))


def test_the_rules_of_pg_hba_are_read_only_where_the_right_was_asked_first():
    code = _code(POSTGRESQL)
    outside = re.sub(r"'(?:[^']|'')*'", "''", code)
    assert "pg_hba_file_rules" not in outside, "PostgreSQL checks the right when the statement starts: the view stands in a text"
    assert "CASE WHEN may.read_rules THEN pg_catalog.query_to_xml(" in code and "WHERE NOT may.read_rules" in code


def test_a_rule_is_named_by_what_it_says_and_not_by_its_line():
    item = _code(POSTGRESQL).split("SELECT 'rule:'")[1].split(", 'state'")[0]
    assert "line" not in item and "from this host alone" in item


@pytest.mark.parametrize("code", ["SECURITY_HOST_LOGONS", "SECURITY_HOST_SHARES", "SECURITY_HOST_SHARES_CHANGE", "SECURITY_HOST_DEFENCES", "SECURITY_HOST_DEFENCES_CHANGE",
                                  "SECURITY_INSTANCE_DEFENCES", "SECURITY_INSTANCE_DEFENCES_CHANGE"])
def test_none_of_them_alerts_anybody(code):
    metric = CATALOGUE[code]
    assert (metric["connection_error_severity"], metric["execution_error_severity"]) == ("LOGGING", "LOGGING")
    assert {value for name, value in (metric.get("collector_env") or {}).items() if name.startswith("CHANGE_")} <= {"LOGGING", "NONE"}
