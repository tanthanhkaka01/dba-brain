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


def test_a_server_that_did_not_answer_is_not_a_login_that_lacks_nothing(wired, monkeypatch, capsys):  # noqa: F811 - pytest fixture
    """The case that failed (2.10.0.27): *rights the login lacks: none*, exit 0, of a server that was down."""
    refused = "Connection failed: sqlserver connect to 192.0.2.5:1433 failed: Connection refused (111)"

    def batch(*, target, planned, secrets):
        return [[dataclasses.replace(_row(target, "CRITICAL"), message=refused, metric_item=None, metric_value=None)] for _ in planned]

    monkeypatch.setattr(collector, "_collect_metric_batch", batch)
    summary = collect_metrics(config=wired["config"], target_id=TARGET_ID, test_run=True)
    out = capsys.readouterr().out
    assert "READINESS not read: LAB-192-0-2-20-ORA-1521 was not signed in to" in out and "Connection refused (111)" in out
    assert "lacks: none" not in out and summary.unreachable == refused


@pytest.mark.parametrize("unreachable, trial, code", [("Connection failed: refused", True, 1), ("", True, 0), ("Connection failed: refused", False, 0)])
def test_the_trial_of_a_server_that_did_not_answer_ends_with_an_error_and_a_pass_does_not(monkeypatch, tmp_path, unreachable, trial, code):
    from types import SimpleNamespace

    from dbabrain.metrics import cli

    summary = SimpleNamespace(run_id=None, target_count=1, metric_count=1, executed_count=1, skipped_interval_count=0, skipped_claimed_count=0,
                              skipped_window_count=0, disabled_count=0, result_count=1, ok_count=0, error_count=0, warning_count=0, critical_count=1,
                              no_data_count=0, duration_seconds=0.1, message="", longest_timeout=0, started_at="", finished_at="", unreachable=unreachable)
    monkeypatch.setattr(cli, "collect_metrics", lambda **_: summary)
    monkeypatch.setattr(cli, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_print_collect_summary", lambda *_: None)
    monkeypatch.setattr(cli, "_resolve_target_id_arg", lambda **_: TARGET_ID)
    args = cli.parse_args(["collect", "--target-id", TARGET_ID, *(["--test-run"] if trial else ["--force"])])
    assert cli._collect(args, config=SimpleNamespace(log_dir=tmp_path, runtime_dir=tmp_path), logger=None) == code


def test_a_metric_outside_its_window_is_named_as_not_tried(wired, monkeypatch, capsys):  # noqa: F811 - pytest fixture
    monkeypatch.setattr(collector, "_metric_window_open", lambda **_: False)
    collect_metrics(config=wired["config"], target_id=TARGET_ID, test_run=True)
    out = capsys.readouterr().out
    assert "READINESS not tried, outside their window: 1 metric(s) - INSTANCE_STATUS. --include-windowed tries them too" in out
    assert "nothing was tried" in out and "lacks: none" not in out


def test_a_trial_with_no_rights_error_says_none(wired, capsys):  # noqa: F811 - pytest fixture
    collect_metrics(config=wired["config"], target_id=TARGET_ID, test_run=True)
    assert "READINESS rights the login lacks: none" in capsys.readouterr().out
