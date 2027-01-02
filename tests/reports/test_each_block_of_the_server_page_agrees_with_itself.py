"""Each block of the server page, one by one: what it says in its head is what it lists, on every kind of server.

The operator, 2026-12-31: *check the page block by block, each with its use case*. A block is held to its own rule
(``server_block_rules``): on three servers of three kinds with data, on the same three before anything of them is collected,
and with one figure of it made wrong, which has to be told - a rule that lets everything pass is no rule. A block added to the
page without a rule is red here. The same rules are run on the pages of real servers by ``tests_estate``.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
import server_block_rules as rules
from published_case import ENGINES, SQL, published, read, series_of

from dbabrain.lib import report_blocks
from dbabrain.reports import inventory_health, server_sections

CODES = report_blocks.codes("server_metrics")


@pytest.fixture
def folders(tmp_path_factory, monkeypatch):
    return published(tmp_path_factory, monkeypatch)


def _of(folder, server: str) -> tuple[dict, dict]:
    page = read(folder, "server-metrics.html")
    at = page.index("const SERVERS = ") + len("const SERVERS = ")
    servers, _end = json.JSONDecoder().raw_decode(page[at:])
    return json.loads(read(folder, series_of(server))), next(one for one in servers if one["name"] == server)


def test_every_block_of_the_server_page_has_a_rule():
    assert set(rules.RULES) == set(CODES), "a block is given its rule in server_block_rules as it is added"


@pytest.mark.parametrize("server", list(ENGINES))
@pytest.mark.parametrize("code", CODES)
def test_a_block_agrees_with_itself(folders, code, server):
    assert rules.faults(code, *_of(folders.open, server)) == []


@pytest.mark.parametrize("server", list(ENGINES))
@pytest.mark.parametrize("code", CODES)
def test_a_block_of_a_server_nothing_is_collected_of_agrees_with_itself(folders, code, server):
    assert rules.faults(code, *_of(folders.fresh, server)) == []


# ------------------------------------------------------------------------------- one figure of it made wrong
LOGIN = {"name": "sa", "disabled": False, "high": False, "roles": ["sysadmin"]}
POOL = {"name": "shared pool"}
WINDOW = {"key": "now", "label": "latest interval", "seconds": 900}


def _put(*path, value):
    """Set one figure of the page's data: ``_put("health", "score", value=140)``."""
    def spoil(data, _server):
        at = data
        for step in path[:-1]:
            at = at[step]
        at[path[-1]] = value(at[path[-1]]) if callable(value) else value
    return spoil


def _workload(data, _server):
    data["workload"].update(available=True, windows=[WINDOW], shownWindows=["now"], waits=[], groups=[
        {"name": "CPU", "rows": [{"key": "cpu_pct", "label": "Database CPU", "unit": "pct", "values": {"now": {"total": 180.0}}}]}])


def _memory(data, _server):
    data["workload"]["memory"] = {"groups": [{"name": "m", "rows": [
        {"label": "Page life expectancy", "values": {"now": {"min": 5.0, "avg": 90.0, "max": 10.0, "latest": 7.0}}}]}]}


def _files(data, _server):
    data["files"].update(kinds=[{"kind": "data", "files": 3, "sizeMB": 10}], physicalFiles=[
        {"kind": "data", "path": "D:\\a.mdf", "sizeMB": 10, "usedMB": 4}])


SPOILT = {
    "title": lambda data, server: server.update(file="server-metrics_another.json"),
    "restarts": lambda data, server: server.update(restart="<b>Restarted in the last 24 h - 1 server</b> another server"),
    "picker": lambda data, server: server.update(status="UNKNOWN"),
    "collection": _put("collection", value={"off": False, "collectorsOff": [], "since": ""}),
    "verdict": _put("health", "metricsSeen", value=lambda seen: seen + 1),
    "server": _put("serverDetail", "facts", value=lambda facts: [*facts, facts[0]]),
    "status": lambda data, server: data["areas"][0].update(status="CRITICAL", value=""),
    "problems": _put("problems", value=[{"code": "A", "severity": "WARNING", "count": 25, "action": "do", "items": [{"severity": "WARNING"}] * 20}]),
    "coverage": _put("freshness", "expected", value=lambda expected: expected + 3),
    "workload": _workload,
    "log": _put("attribution", "log", value={"windows": [{"key": "now", "databases": [{"database": "A", "logMb": 9, "sharePct": 80.0},
                                                                                      {"database": "B", "logMb": 5, "sharePct": 70.0}]}]}),
    "queries": _put("attribution", "queries", value={"available": True, "topN": 1, "rankings": [{"key": "cpu_ms"}], "windows": [
        {"key": "now", "rankings": {"cpu_ms": [{}, {}]}}]}),
    "memory": _memory,
    "latency": _put("latency", "probe", "targets", value=[{"target": "t", "p50_ms": 9.0, "p95_ms": 4.0, "p99_ms": 12.0, "max_ms": 20.0}]),
    "query_store_findings": _put("queryStoreFindings", value={"findings": [], "summary": {
        "count": 2, "now": 0, "cleared": 0, "criticalNow": 0}}),
    "query_store": _put("queryStore", value={"summary": {"databases": 1, "capturing": 1, "off": 0}, "databases": [
        {"name": "A", "on": True, "capturing": True, "storageMB": 500.0, "maxStorageMB": 1000.0, "storagePct": 5.0}]}),
    "diagnostics": _put("diagnostics", value={"worst": "OK", "sources": [{"code": "L", "label": "Error log", "status": "CRITICAL", "findings": []}]}),
    "oracle_instance": _put("oracleInstance", "pools", value=[POOL]),
    "oracle_objects": _put("oracleObjects", "invalidObjects", value=[POOL]),
    "oracle_top_sql": _put("oracleTopSql", "byDiskReads", value=[POOL]),
    "tablespaces": _put("tablespaces", "tablespaces", value=[POOL]),
    "redo": _put("oracleRedo", "destinations", value=[POOL]),
    "databases": _put("databases", "summary", "online", value=lambda online: online + 1),
    "volumes": lambda data, server: data["volumes"]["summary"].update(count=len(data["volumes"]["volumes"]) + 1),
    "files": _files,
    "capacity": _put("capacity", value=[{"item": "E:", "enough": True, "perDay": -1.0, "freeGb": 64.0, "reserveGb": 0, "daysToFull": 640.0}]),
    "backup": _put("backup", "summary", "compliant", value=lambda compliant: compliant + 1),
    "backup_files": _put("backupFiles", "shown", value=lambda shown: shown + 1),
    "restores": _put("restores", "shown", value=lambda shown: shown + 1),
    "jobs": _put("jobs", value={"summary": {"enabled": 1, "disabled": 0, "failing": 0, "neverRun": 0}, "jobs": [
        {"schema": "", "name": "nightly", "failed": 3, "lastOutcome": "SUCCEEDED", "lastRun": "2026-12-31 01:00:00"}]}),
    "linked_servers": _put("linkedServers", value=[{"name": "L", "verdict": "FIX", "why": " ", "usable": False, "error": "x"}]),
    "access": _put("access", value={"databaseUsers": [], "logins": [LOGIN], "summary": {
        "logins": 1, "highPrivilegeLogins": 0, "disabledLogins": 0, "databaseUsers": 0, "orphanedUsers": 0}}),
    "refused": _put("refused", value={"times": 50, "addresses": 1, "rows": [{"address": "192.0.2.9", "times": 5, "first": 1, "last": 2}]}),
    "protection": _put("serverDetail", "protection", value={"encryption": {"items": [
        {"scope": "database", "name": "A", "encrypted": True, "notEncrypted": True}]}}),
    "tables": _put("tables", value=[{"key": "ports", "under": "", "title": "Host: open ports", "remarked": 0, "columns": [{"field": "port"}],
                                     "rows": [{"cells": {"port": 1433}, "remark": "open to everybody"}]}]),
    "incidents": _put("timeline", value=[{"code": "A", "item": "x", "state": "cleared", "end": None, "start": 5, "first": 5, "last": 6, "times": 1}]),
    "checks": lambda data, server: data["cards"].append({**data["series"][0]}),
    "not_charted": _put("omitted", value=[{"code": "A", "dropped": 0}]),
    **{code: (lambda data, server, tier=tier: data["series"].append({
        "code": "OS_CPU_USAGE", "item": "one more", "tier": tier, "points": [[1, 5.0], [2, 99.0]], "observedMin": 5.0, "observedMax": 10.0, "last": 7.0}))
       for code, tier in (("indicators", "primary"), ("database_sizes", "database_size"), ("performance", "diagnostics"), ("raw", "detail"))},
}


@pytest.mark.parametrize("code", CODES)
def test_a_figure_that_is_not_so_is_told(folders, code):
    data, server = copy.deepcopy(_of(folders.open, SQL))
    SPOILT[code](data, server)
    assert rules.faults(code, data, server) != []


# ------------------------------------------------------------------------------- found on real servers, 2026-12-31
def test_a_server_states_no_fact_twice_under_one_name():
    detail = server_sections.build_server_detail({"server_id": "PG", "platform": "PostgreSQL", "dbType": "postgresql",
                                                  "instance": {"platform": "x86_64-pc-linux-gnu"}, "detail": [
                                                      *inventory_health.engine_own_facts({"platform": "x86_64-pc-linux-gnu"})]})
    names = [fact[0] for fact in detail["facts"]]
    assert names and [name for name in names if names.count(name) > 1] == []


def test_a_log_is_as_large_as_its_newest_reading_says():
    """A log of 77 GB, 99.7 % used, was *18.67 GB* on its page: the size of the morning before beside the share of now."""
    [row] = inventory_health.build_database_health({
        ("DATABASE_STATUS", "APP"): {"metric_value": "ONLINE", "message": "", "collected_at": "2026-12-31T03:00:00Z", "status": "OK"},
        ("DATABASE_LOG_SIZE", "APP"): {"metric_value": "18.67", "message": "log_files=1", "collected_at": "2026-12-30T08:28:51Z", "status": "OK"},
        ("LOG_FILE_SPACE", "APP"): {"metric_value": "99.72", "message": "database=APP, log_used_pct=99.72, log_size_mb=77119.99",
                                    "collected_at": "2026-12-31T03:08:34Z", "status": "LOGGING"}})
    assert row["log_size_gb"] == pytest.approx(75.3, abs=.1)


@pytest.mark.parametrize("space", [
    None, {"metric_value": None, "message": "database=APP, not_read=the login may not enter this database", "collected_at": "2026-12-31T03:08:34Z", "status": "LOGGING"},
    {"metric_value": "10", "message": "database=APP, log_used_pct=10, log_size_mb=1024.00", "collected_at": "2026-12-29T03:08:34Z", "status": "OK"}],
    ids=["never read", "not entered", "read before the other"])
def test_a_log_whose_newest_size_is_the_one_of_the_morning_keeps_it(space):
    """A secondary's log, one of a database the login may not enter: only the reading of once a day has its size."""
    [row] = inventory_health.build_database_health({
        ("DATABASE_LOG_SIZE", "APP"): {"metric_value": "18.67", "message": "log_files=1", "collected_at": "2026-12-30T08:28:51Z", "status": "OK"},
        **({("LOG_FILE_SPACE", "APP"): space} if space else {})})
    assert row["log_size_gb"] == 18.67


def test_tempdb_is_read_where_its_size_is_the_one_of_now():
    """38 GB of data and 25 GB of log were 0.06 and 0.01 GB in *Databases*, and right in *Files* of the same page."""
    for name in ("064_sqlserver_database_data_size.sql", "065_sqlserver_database_log_size.sql"):
        [path] = Path(inventory_health.__file__).parents[1].joinpath("metrics", "collectors", "sqlserver").glob(name)
        assert "tempdb.sys.database_files" in path.read_text(encoding="utf-8"), name
