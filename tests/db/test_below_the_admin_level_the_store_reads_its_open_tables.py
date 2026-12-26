"""Below the admin level, read-store reads the tables its configuration opens, without the rows it holds back (2.6.0.2).

The review of the MCP log on 2026-12-19: read-store took one list for everybody - the tables nobody reads - and a level
80 user read ``mcp_requests`` (every caller's email, address, country and app), ``mcp_user_changes`` and
``ai_web_questions``. The operator, that day: the metrics, SQL tasks, SLA and backups and restores are open; the MCP log
and the Telegram, assistant, report, configuration, feedback, key and node tables are the admin's. So the tables a user
below the admin level reads are stated by group in ``mcp_tools.json``, a table no group names is closed, and the MCP
rows of ``job_runs`` are answered as if absent - through a join, a subquery, a CTE or a UNION alike. What must hold:

* below the admin level the open tables answer, and a closed one is refused by name however it is written - joined,
  in a subquery or a CTE, double-quoted, qualified by its schema, behind a UNION - and so is the store's catalog;
* a table no group names - one a later version adds - is closed;
* the MCP rows of ``job_runs`` are not answered below the admin level, and the view that leaves them out ends with the
  read: the admin, right after, reads them all;
* the schema view lists the open tables only, and refuses a closed one;
* an admin reads every table but the blocked ones, which nobody reads;
* the configuration's lists are held to their shape: every field stated, a table in one group, a group not empty,
  rows held back only from an open table.
"""

from __future__ import annotations

import copy
import sqlite3

from types import SimpleNamespace

import pytest

from dbabrain.db import read_only_query as Q
from dbabrain.lib import mcp_tools as M
from dbabrain.lib.read_only_sql import ReadOnlyRefusal
from dbabrain.lib.sql_reading import POSTGRESQL, statement
from dbabrain.lib.store_reading import refusal
from dbabrain.lib.store_reading import StoreReading


class _Target:
    is_sqlite = True

    def __init__(self, path):
        self.path = path

    def connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn


@pytest.fixture
def target(tmp_path):
    path = tmp_path / "store.sqlite"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE metric_results (server_id TEXT, status TEXT)")
        conn.execute("INSERT INTO metric_results VALUES ('S1', 'CRITICAL')")
        conn.execute("CREATE TABLE sql_runs (sql_code TEXT)")
        conn.execute("INSERT INTO sql_runs VALUES ('SQL001')")
        conn.execute("CREATE TABLE sla_runs (sla_code TEXT)")
        conn.execute("CREATE TABLE job_runs (log_id INTEGER, job_code TEXT)")
        conn.executemany("INSERT INTO job_runs VALUES (?, ?)",
                         [(1, "metrics.collect"), (2, "mcp.read-store"), (3, "mcp.run-select"), (4, None)])
        conn.execute("CREATE TABLE mcp_requests (user_id TEXT, ip TEXT)")
        conn.execute("INSERT INTO mcp_requests VALUES ('ana', '203.0.113.7')")
        conn.execute("CREATE TABLE a_table_of_a_later_version (x TEXT)")
        conn.execute("CREATE TABLE web_users (name TEXT)")
    yield _Target(str(path))


SETTINGS = M.parse_mcp_tools(copy.deepcopy(M.DEFAULTS))
BELOW = SETTINGS.store_reading(admin=False)
ADMIN = SETTINGS.store_reading(admin=True)
BLOCKED = SETTINGS.store_blocked_tables


def _rows(target, sql, reading):
    return Q.store_query(target, sql, max_rows=50, timeout_seconds=30, blocked_tables=BLOCKED, reading=reading)["rows"]


def _refusal(target, sql, reading=BELOW) -> str:
    with pytest.raises(ReadOnlyRefusal) as caught:
        _rows(target, sql, reading)
    return str(caught.value)


def test_below_the_admin_level_the_metrics_sql_runs_and_sla_answer(target):
    assert _rows(target, "SELECT server_id FROM metric_results", BELOW) == [["S1"]]
    assert _rows(target, "SELECT sql_code FROM sql_runs", BELOW) == [["SQL001"]]
    assert _rows(target, "SELECT count(*) FROM sla_runs", BELOW) == [[0]]


@pytest.mark.parametrize("sql", [
    "SELECT * FROM mcp_requests",
    "SELECT m.server_id FROM metric_results m JOIN mcp_requests r ON r.user_id = m.server_id",
    "SELECT * FROM metric_results WHERE server_id IN (SELECT user_id FROM mcp_requests)",
    "WITH r AS (SELECT * FROM mcp_requests) SELECT * FROM r",
    'SELECT * FROM "mcp_requests"',
    "SELECT * FROM main.mcp_requests",
    "SELECT server_id FROM metric_results UNION SELECT ip FROM mcp_requests",
])
def test_below_the_admin_level_a_closed_table_is_refused_however_it_is_written(target, sql):
    assert "table mcp_requests is the admin's" in _refusal(target, sql)


@pytest.mark.parametrize("sql", [
    "SELECT table_to_xml(('mcp_' || 'requests')::regclass, true, false, '')",
    "SELECT table_to_xml(16432, true, false, '')",
    "SELECT pg_catalog.\"table_to_xml\" (16432, true, false, '')",
    "SELECT table_to_xml_and_xmlschema(16432, true, false, '')",
    "SELECT schema_to_xml('dbabrain', true, false, '')",
    "SELECT DATABASE_TO_XML(true, false, '')",
    "SELECT x FROM sql_runs, LATERAL (SELECT database_to_xml(true, false, '') AS x) q",
    "SELECT ts_rewrite('a'::tsquery, 'select a, b from mcp_' || 'requests')",
    "SELECT * FROM crosstab('select * from mcp_' || 'requests') AS t(a text, b text)",
])
@pytest.mark.parametrize("admin", [False, True])
def test_a_table_is_not_reached_by_a_function_that_does_not_name_it(target, sql, admin):
    # An admin too: web_users is read by nobody, and database_to_xml answers it with the rest.
    with pytest.raises(ReadOnlyRefusal, match="not allowed|catalog"):
        Q.store_query(target, sql, max_rows=10, timeout_seconds=5, blocked_tables=["web_users"],
                      reading=StoreReading(admin=admin, open_tables=frozenset({"sql_runs"})))


@pytest.mark.parametrize("sqlite, sql", [
    (False, "SELECT E'\\'', (SELECT count(*) FROM web_users) --'"),
    (False, "SELECT E'\\'', table_to_xml(('mcp_' || 'requests')::regclass, true, false, '') --'"),
    (False, "SELECT $a$ ' $a$, (SELECT count(*) FROM web_users) -- '"),
    (True, "SELECT `a'b`, (SELECT count(*) FROM web_users) FROM (SELECT 1 AS `a'b`) -- '"),
    (True, "SELECT [a'b], (SELECT count(*) FROM web_users) FROM (SELECT 1 AS [a'b]) -- '"),
])
def test_a_closed_table_does_not_hide_behind_the_engines_own_quotes(sqlite, sql):
    """The check took a string to end elsewhere than the engine does, and read past the table (2.7.0.33). Refused before
    the store is opened: this target has no connection to give."""
    with pytest.raises(ReadOnlyRefusal, match="web_users|table_to_xml"):
        Q.store_query(SimpleNamespace(is_sqlite=sqlite), sql, max_rows=10, timeout_seconds=5,
                      blocked_tables=["web_users"], reading=ADMIN)


def test_a_table_no_group_names_is_closed(target):
    assert "a_table_of_a_later_version is the admin's" in _refusal(target, "SELECT * FROM a_table_of_a_later_version")


def test_below_the_admin_level_the_stores_catalog_is_refused(target):
    assert "sqlite_master is the store's own catalog" in _refusal(target, "SELECT sql FROM sqlite_master")


@pytest.mark.parametrize("sql", [
    "SELECT * FROM dbabrain.job_runs", "SELECT * FROM dbabrain./*/**/*/job_runs", 'SELECT * FROM "dbabrain"."job_runs"',
    "SELECT '--', j.* FROM dbabrain.job_runs j", "SELECT '--', j.* FROM dbabrain./**/job_runs j", "SELECT $$--$$, j.* FROM dbabrain.job_runs j",
    "SELECT '/*', j.* FROM dbabrain.job_runs j, (SELECT '*/') x", "SELECT E'\\'--', j.* FROM dbabrain.job_runs j",
])
def test_on_postgresql_no_string_and_no_comment_hides_the_schema_either(sql):
    """Read as PostgreSQL reads it. A pattern took the comments out, and `'--'` in a string took the table after it along: every
    person's MCP calls, on the store most nodes run (found 2026-12-25 while W-02 was mended)."""
    codes = statement(sql, POSTGRESQL).codes

    assert "read by its name alone" in refusal(sql, ["job_runs", "mcp_requests"], BELOW, codes=codes)


def test_on_postgresql_the_name_alone_is_read_with_such_a_string_beside_it():
    sql = "SELECT '--', 'dbabrain.job_runs', j.log_id FROM job_runs j -- not dbabrain.job_runs"

    assert refusal(sql, ["job_runs", "mcp_requests"], BELOW, codes=statement(sql, POSTGRESQL).codes) == ""


def test_below_the_admin_level_the_mcp_rows_of_job_runs_are_not_answered(target):
    assert _rows(target, "SELECT log_id FROM job_runs ORDER BY log_id", BELOW) == [[1], [4]]
    assert _rows(target, "SELECT count(*) FROM job_runs WHERE job_code LIKE 'mcp.%'", BELOW) == [[0]]
    joined = "SELECT count(*) FROM job_runs a JOIN (SELECT log_id FROM job_runs) b ON a.log_id = b.log_id"
    assert _rows(target, joined, BELOW) == [[2]]


def test_the_view_that_holds_rows_back_ends_with_the_read(target):
    _rows(target, "SELECT * FROM job_runs", BELOW)

    assert _rows(target, "SELECT count(*) FROM job_runs", ADMIN) == [[4]]
    with target.connect() as conn:
        assert conn.execute("SELECT count(*) FROM sqlite_temp_master").fetchone()[0] == 0


def test_a_held_back_table_named_with_its_schema_is_refused(target):
    assert "read by its name alone" in _refusal(target, "SELECT * FROM main.job_runs")


@pytest.mark.parametrize("sql", [
    "SELECT * FROM main./**/job_runs", "SELECT * FROM main/* a */./* b */job_runs", "SELECT * FROM main.--x\njob_runs",
    'SELECT * FROM "main"./**/"job_runs"',
    # A string that holds what opens a comment took the rest of the line out of the check's sight, on PostgreSQL too.
    "SELECT '--', j.* FROM main.job_runs j", "SELECT '/*', j.* FROM main.job_runs j, (SELECT '*/') x",
    "SELECT '--', j.* FROM main./**/job_runs j",
    # SQLite's other quotes of a name.
    "SELECT * FROM main.[job_runs]", "SELECT * FROM [main].[job_runs]", "SELECT * FROM main.`job_runs`",
])
def test_a_comment_does_not_hide_the_schema_of_a_held_back_table(target, sql):
    """`dbabrain./**/job_runs` was the table itself, every person's MCP calls in it (2.7.0.63, the review of
    2026-12-22, M-06): the look for a schema before the name did not see one across a comment."""
    _refusal(target, sql)


def test_the_schema_view_lists_the_open_tables_only_and_refuses_a_closed_one(target):
    tables = Q.store_schema(target, blocked_tables=BLOCKED, reading=BELOW)["tables"]
    assert set(tables) == {"metric_results", "sql_runs", "sla_runs", "job_runs"}
    with pytest.raises(Q.StoreReadRefused, match="mcp_requests is the admin's"):
        Q.store_schema(target, table="mcp_requests", blocked_tables=BLOCKED, reading=BELOW)


def test_an_admin_reads_every_table_but_the_blocked_ones(target):
    assert _rows(target, "SELECT user_id FROM mcp_requests", ADMIN) == [["ana"]]
    assert "mcp_requests" in Q.store_schema(target, blocked_tables=BLOCKED, reading=ADMIN)["tables"]
    for reading in (ADMIN, BELOW):
        assert "web_users" in _refusal(target, "SELECT * FROM web_users", reading)


def test_the_shipped_groups_open_no_mcp_key_or_certificate_table():
    assert not [table for table in BELOW.open_tables if table.startswith(("mcp_", "web_", "telegram_", "ai_"))]
    assert {"repository_keys", "backup_certificates", "config_items", "reports"}.isdisjoint(BELOW.open_tables)
    assert {"metric_results_all", "sql_runs", "sla_results", "backup_runs", "restore_runs"} <= BELOW.open_tables


def _settings(**changed):
    document = copy.deepcopy(M.DEFAULTS)
    document.update(changed)
    return document


@pytest.mark.parametrize("changed, said", [
    ({"store_open_tables": [{"group": "a", "tables": ["x"]}, {"group": "b", "tables": ["x"]}]}, "in group a already"),
    ({"store_open_tables": [{"group": "a", "tables": []}]}, "one or more tables"),
    ({"store_open_tables": [{"group": "a", "tables": ["x"], "note": "?"}]}, "exactly group and tables"),
    ({"store_open_tables": [{"group": "a", "tables": ["x"]}],
      "store_rows_held_back": [{"table": "job_runs", "column": "job_code", "prefix": "mcp."}]}, "no group opens job_runs"),
    ({"store_rows_held_back": [{"table": "job_runs", "column": "job_code", "prefix": "mcp.%' OR '1"}]}, "prefix"),
])
def test_the_lists_are_held_to_their_shape(changed, said):
    with pytest.raises(M.McpToolsError, match=said):
        M.parse_mcp_tools(_settings(**changed))


@pytest.mark.parametrize("field", ["store_open_tables", "store_rows_held_back"])
def test_a_file_that_states_no_list_is_refused_naming_it(field):
    document = _settings()
    del document[field]
    with pytest.raises(M.McpToolsError, match=field):
        M.parse_mcp_tools(document)


def test_a_reading_is_an_admins_or_below_by_the_callers_level_never_by_default():
    assert ADMIN.admin and not ADMIN.held() and not BELOW.admin and BELOW.held()
    assert StoreReading(admin=False).open_tables == frozenset()
