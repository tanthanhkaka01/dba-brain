"""A trial of the metrics on a target ends with the rights its login lacks - before it is switched on.

G-13 (2.1): 100.197 was switched on and seven WARNINGs followed that were all rights its login lacked there,
read one by one off the alerts. `collect --test-run` reaches a switched-off target and stores nothing; it now
ends with READINESS - each right to grant, with the metrics that need it. The messages below are the ones
100.197 gave (2026-12-07), its database name made up.
"""

from __future__ import annotations

import dataclasses

import pytest

from dbabrain.lib.rights_gaps import rights_gap
from dbabrain.metrics import collector
from dbabrain.metrics.collector import collect_metrics

from test_a_metric_test_run_writes_nothing import TARGET_ID, _row, wired  # noqa: F401 - the fixture

SQLSERVER = {
    'The server principal "dba_login" is not able to access the database "Sales_Old" under the current security '
    'context. (916)': "a user in database Sales_Old",
    "The EXECUTE permission was denied on the object 'xp_readerrorlog', database 'mssqlsystemresource', "
    "schema 'sys'. (229)": "EXECUTE on mssqlsystemresource.xp_readerrorlog",
    "The SELECT permission was denied on the object 'sysjobservers', database 'msdb', schema 'dbo'. (229)":
        "SELECT on msdb.sysjobservers",
}


@pytest.mark.parametrize("message, right", list(SQLSERVER.items()) + [
    ('permission denied for table pg_authid', "table pg_authid"),
    ('must be superuser or have privileges of the "pg_read_all_settings" role', "membership in pg_read_all_settings"),
    ("ORA-01031: insufficient privileges", "a privilege this view needs (ORA-01031 insufficient privileges)"),
    ("Access denied; you need (at least one of) the PROCESS privilege(s) for this operation", "PROCESS"),
])
def test_each_engine_says_the_right_in_its_own_words(message, right):
    assert rights_gap(message) == right


@pytest.mark.parametrize("message", [
    "Connection failed: sqlserver connect to 192.0.2.5:1433 failed: Connection refused (111)",
    "No full or differential backup found for database Sales.",
    "Query timeout expired",
])
def test_an_error_that_is_not_about_rights_is_no_gap(message):
    assert rights_gap(message) == ""


def test_the_trial_ends_with_the_rights_to_grant(wired, monkeypatch, capsys):  # noqa: F811 - pytest fixture
    message = next(iter(SQLSERVER))

    def batch(*, target, planned, secrets):
        row = dataclasses.replace(_row(target, "WARNING"), message=message, metric_item="")
        return [[row] for _metric, _importance in planned]

    monkeypatch.setattr(collector, "_collect_metric_batch", batch)
    collect_metrics(config=wired["config"], target_id=TARGET_ID, test_run=True)
    out = capsys.readouterr().out
    assert f"READINESS target={TARGET_ID} rights the login lacks: 1" in out
    assert "  a user in database Sales_Old <- INSTANCE_STATUS" in out


def test_a_trial_with_no_rights_error_says_none(wired, capsys):  # noqa: F811 - pytest fixture
    collect_metrics(config=wired["config"], target_id=TARGET_ID, test_run=True)
    assert "READINESS rights the login lacks: none" in capsys.readouterr().out
