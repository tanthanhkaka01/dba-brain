"""A database replaced under its backup entry is said, the hour it is seen - and nothing else is (2.1, G-21; 1.553).

After ORD 504's swap the live database under the backup entry was another database, and nothing said so. A
database restored over, swapped in, attached or recreated keeps its name. BACKUP_CHAIN_IDENTITY asks whether the
next DIFF and the next LOG taken here build on this server's own backups, from what SQL Server records: the
primary file's ``differential_base_guid`` (the FULL the next DIFF builds on) and ``last_log_backup_lsn`` (where
the next LOG starts), held to the backups a BACKUP wrote here.

Until 1.553 it held each database to the last FULL row msdb had under its name. A RESTORE writes such a row too -
the source's, with the source's ``database_guid`` - so a lab loaded by restores only, with no backup ever taken
on it, was CRITICAL on all 13 databases for a day (the operator, 2026-12-11: *a metric must collect and judge
100% right; it can never mark CRITICAL by mistake*). A false CRITICAL teaches its reader to ignore the real one.

The SQL was run old and new side by side on the 17 reachable SQL Servers, and over made-up system rows on a lab
(docs/04); these tests hold the shape that made it right.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"
SQL = ROOT / "dbabrain" / "metrics" / "collectors" / "sqlserver" / "111_sqlserver_backup_chain_identity.sql"


@pytest.fixture(scope="module")
def definition():
    metrics = json.loads(CATALOGUE.read_text(encoding="utf-8"))["metrics"]
    [found] = [m for m in metrics if m["metric_code"] == "BACKUP_CHAIN_IDENTITY"]
    return found


@pytest.fixture(scope="module")
def sql():
    return SQL.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def code(sql):
    """The SQL without its comments, so a word in a comment proves nothing."""
    return re.sub(r"--[^\n]*", "", sql)


def _when(code: str, verdict: str) -> str:
    """The condition of the CASE arm that names ``verdict``."""
    match = re.search(r"WHEN ([^\n]+?)\s+THEN '" + verdict + "'", code)
    assert match, verdict
    return match.group(1)


def test_it_ships_off_and_is_a_backup_metric(definition):
    assert definition["active"] is False and definition["category"] == "backup"
    assert definition["report_policy"]["label"] and definition["report_policy"]["action"]


def test_sql_server_2005_on_runs_the_file_and_every_other_engine_says_why_not(definition):
    variants = {v["name"]: v for v in definition["variants"]}
    assert variants["sqlserver_2005_plus"]["file"] == "sqlserver/111_sqlserver_backup_chain_identity.sql"
    assert variants["sqlserver_2005_plus"]["min_major_version"] == 9
    refused = [v for v in definition["variants"] if v.get("supported") is False]
    assert {v["db_type"] for v in refused} == {"sqlserver", "oracle", "mysql", "postgresql"}
    assert all(v["unsupported_reason"] for v in refused)


def test_a_row_a_restore_wrote_is_never_a_backup_of_this_server(code):
    # The lab case: every FULL in its msdb was a RESTORE's copy of 1.248's header.
    taken_here = code[code.index("taken_here AS"):code.index("last_full AS")]
    rule = re.sub(r"\s+", " ", taken_here)
    assert "NOT EXISTS (SELECT 1 FROM msdb.dbo.restorehistory AS rh WHERE rh.backup_set_id = bs.backup_set_id AND " in rule
    # Of another server's alone: a backup taken here and restored here has one row, the BACKUP's own (2.10.0).
    assert "bs.server_name COLLATE DATABASE_DEFAULT <> CAST(SERVERPROPERTY('ServerName') AS nvarchar(128))" in rule
    for cte in ("last_full AS", "last_log AS"):
        block = code[code.index(cte):]
        assert block.index("FROM taken_here") < block.index("),")
    # The base is looked up among the backups taken here before anything is said about it.
    assert code.count("FROM taken_here AS th") >= 4


def test_with_no_full_taken_here_nothing_is_judged(code):
    # The lab case: a FULL a RESTORE recorded is not one, so its databases are OK, whatever else they show.
    assert _when(code, "none") == "f.full_uuid IS NULL"
    arms = re.findall(r"THEN '(\w+)'", code[code.index("END AS diff_verdict") - 1500:code.index("END AS diff_verdict")])
    assert arms[0] == "none", arms


def test_the_next_diff_is_held_to_the_base_sql_server_records(code):
    assert "mf.differential_base_guid AS base_guid" in code and "mf.file_id = 1" in code
    assert _when(code, "no_base") == "f.base_guid IS NULL"
    assert "WHEN f.base_guid = f.full_uuid THEN 'same'" in code
    # A file or partial backup of the primary filegroup is a differential base as well.
    assert code.count("th.type IN ('D', 'F', 'P')") == 2


def test_only_a_base_this_server_never_took_or_none_is_critical(code):
    assert "WHEN j.diff_verdict IN ('no_base', 'foreign_base') THEN 'CRITICAL'" in code
    assert code.count("'CRITICAL'") == 1
    assert re.search(r"ELSE 'foreign_base'\s+END AS diff_verdict", code)
    # Every way out before it: the same base, an older own backup, a backup finishing, another replica.
    arms = re.findall(r"THEN '(\w+)'", code[code.index("AS diff_verdict") - 2500:code.index("AS diff_verdict")])
    assert arms == ["none", "unseen", "no_base", "same", "same", "older_base", "busy", "busy", "replica"], arms


def test_an_older_own_base_a_forked_chain_and_a_lost_chain_are_warnings(code):
    assert _when(code, "older_base") == "f.base_here_finish IS NOT NULL"
    assert _when(code, "log_chain") == "f.log_lsn IS NULL"
    assert _when(code, "log_fork") == "f.log_lsn < f.log_last_lsn"
    assert "WHEN j.diff_verdict = 'older_base' OR j.log_verdict IN ('log_chain', 'log_fork') THEN 'WARNING'" in code
    # A log just taken moves last_log_backup_lsn forward, never back: only "before the last LOG" is a fork.
    assert "f.log_lsn > f.log_last_lsn" not in code and "f.log_lsn <> f.log_last_lsn" not in code


def test_a_full_that_has_just_finished_is_judged_next_time(code):
    assert "er.command LIKE 'BACKUP%'" in code
    assert "WHEN f.base_seen_server IS NULL AND f.backup_running = 1 THEN 'busy'" in code
    # Without VIEW SERVER STATE the running backup cannot be seen: a base under a day old waits.
    assert "HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW SERVER STATE')" in code
    assert re.search(r"f\.sees_requests = 0\s+AND f\.base_time >= DATEADD\(hour, -24, GETDATE\(\)\) THEN 'busy'", code)


def test_what_cannot_be_seen_is_not_judged(code):
    assert _when(code, "unseen") == "f.primary_seen IS NULL"
    assert "SERVERPROPERTY('IsHadrEnabled')" in code and _when(code, "replica") == "f.hadr = 1"


def test_the_message_names_where_the_base_came_from(code):
    assert "'taken on ' + base_seen_server + ', restored here'" in code
    assert "'not in msdb'" in code


def test_it_only_reads(code):
    # Words only, outside the messages' text ("created" is said, never done; dm_exec_requests is read).
    words = re.sub(r"'[^']*'", "''", code).upper()
    for verb in ("INSERT", "UPDATE", "DELETE", "MERGE", "BACKUP", "RESTORE", "EXEC", "EXECUTE", "ALTER", "DROP", "CREATE", "INTO"):
        assert not re.search(r"\b" + verb + r"\b", words), verb


def test_it_runs_on_2005_without_the_2012_functions(code):
    upper = code.upper()
    assert "CONCAT(" not in upper and "FORMAT(" not in upper and "IIF(" not in upper
    assert "REPLICA_ID" not in upper and "DM_HADR" not in upper


def test_the_columns_are_the_collector_contract(code):
    for column in ("AS metric_item", "AS metric_value", "AS metric_unit", "status,", "AS message"):
        assert column in code


def test_the_note_says_how_it_judges(definition):
    note = definition["note"]
    assert "differential_base_guid" in note and "last_log_backup_lsn" in note and "RESTORE" in note
