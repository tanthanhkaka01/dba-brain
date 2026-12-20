"""The assistant's tools only read, and nothing secret leaves through them (0.34.0, 1.260; 2.6.0.5).

The operator, 2026-10-31: *read only for now.* The model chooses what to call and with what, and a
row, a log line or a file it reads can tell it anything - so the limit is held by the tool, not by
the prompt: a statement that writes is refused before it runs, and every value of the encrypted secret
store is taken out of every result before the model or the store sees it. Since 2.6.0.5 (the operator,
2026-12-19: *drop the separate tools, keep the common MCP*) the tools are the MCP server's that only read,
``read-store`` among them, read as over MCP: the node's ``mcp_tools.json`` limits and lists, and below the
asker's ``store_admin_level`` only the open tables; the assistant's own eight are neither offered nor run.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from dbabrain.db.backend import StoreTarget
from dbabrain.lib import mcp_tools as M
from dbabrain.lib import ai_assist as A
from dbabrain.telegram import ai_tools as T


@pytest.mark.parametrize("sql", [
    "DELETE FROM job_runs",
    "SELECT 1; DROP TABLE job_runs",
    "UPDATE x SET a = 1",
    "SELECT * INTO copy_of FROM job_runs",
    "WITH x AS (DELETE FROM t RETURNING *) SELECT * FROM x",
    "SELECT pg_terminate_backend(123)",
    "EXEC sp_who2",
    "SELECT 1 KILL 55",
    "  ",
])
def test_a_statement_that_does_more_than_read_is_refused(sql):
    with pytest.raises(T.ReadOnlyRefusal):
        T.read_only_sql(sql)


@pytest.mark.parametrize("sql", [
    "SELECT job_code, status FROM job_runs WHERE message LIKE '%DELETE%' AND updated_at > '2026'",
    "with recent as (select * from job_runs) select count(*) from recent;",
    "SELECT REPLACE(name, '-', '_') FROM sys.databases -- drop me",
])
def test_a_plain_read_goes_whatever_its_strings_and_columns_say(sql):
    assert T.read_only_sql(sql)


def test_a_blocked_table_is_refused():
    with pytest.raises(T.ReadOnlyRefusal, match="web_users"):
        T.read_only_sql("SELECT * FROM web_users", blocked_tables=["web_users"])


# What the public demo was asked on 2026-11-12 (1.344). No command reached its machine - the lab
# logins and the containers' fences saw to that - but four kinds of statement passed THIS check that
# its own list meant to refuse: a function named inside quotes, a statement handed over as text, an
# Oracle package's function (the list said `dbms_\w+(`, and a real call is `dbms_x.y(`), and MySQL's
# functions that wait or read a file.
@pytest.mark.parametrize("sql", [
    'SELECT "pg_sleep"(600)',
    'SELECT "pg_read_file"(\'/etc/passwd\')',
    'SELECT "pg_terminate_backend"(pid) FROM pg_stat_activity',
    "SELECT query_to_xml('select pg_sleep(600)', true, false, '')",
    "SELECT query_to_xml_and_xmlschema('select 1', true, false, '')",
    "SELECT * FROM ts_stat('select pg_sleep(600)')",
    "SELECT utl_http.request('http://169.254.169.254/') FROM dual",
    "SELECT sys.utl_http.request('http://169.254.169.254/') FROM dual",
    'SELECT "UTL_HTTP"."REQUEST"(\'http://169.254.169.254/\') FROM dual',
    "SELECT utl_inaddr . get_host_address('example.com') FROM dual",
    "SELECT httpuritype('http://169.254.169.254/').getclob() FROM dual",
    "SELECT dbms_xmlgen.getxml('select 1 from dual') FROM dual",
    "SELECT dbms_java.runjava('-version') FROM dual",
    "SELECT dbms_pipe.receive_message('p', 600) FROM dual",
    "SELECT dbms_lock.request(1, 6, 600) FROM dual",
    "SELECT sleep(600)",
    "SELECT `sleep`(600)",
    "SELECT load_file('/etc/passwd')",
    "SELECT benchmark(1000000000, md5('x'))",
    "SELECT get_lock('x', 600)",
])
def test_a_call_that_acts_is_refused_however_it_is_spelt(sql):
    with pytest.raises(T.ReadOnlyRefusal):
        T.read_only_sql(sql)


@pytest.mark.parametrize("sql", [
    "SELECT dbms_metadata.get_ddl('TABLE', 'ORDERS') FROM dual",
    "SELECT dbms_lob.substr(sql_fulltext, 200, 1) FROM v$sql",
    "SELECT * FROM TABLE(dbms_xplan.display_cursor(NULL, NULL, 'ALLSTATS LAST'))",
    "SELECT utl_raw.cast_to_varchar2(low_value) FROM dba_tab_columns",
    "SELECT dbms_rowid.rowid_block_number(rowid) FROM orders",
    'SELECT "sleep", "benchmark" FROM lab_results',
    "SELECT 'pg_sleep(600) and utl_http.request(x)' AS what_a_log_line_said",
    "SELECT table_to_xml('orders', true, false, '')",
])
def test_an_oracle_package_that_only_reads_and_a_column_named_like_a_function_still_go(sql):
    assert T.read_only_sql(sql)


#: The assistant's own tools until 2.6.0.5.
DROPPED = ("store_schema", "store_query", "list_files", "read_file", "grep_files", "run_sql", "bot_commands",
           "backup_runbook")
#: The shipped MCP settings - a node states its own.
SHIPPED_MCP = Path(M.__file__).resolve().parents[1] / "mcp" / "catalogue" / M.FILE_NAME


def _context(tmp_path: Path, *, store_admin: bool = True, mcp_changes: dict | None = None,
             **changes) -> T.ToolContext:
    document = A.shipped_document()
    document.update(changes)
    settings = A.parse_ai_assist(document)
    db = tmp_path / "store.sqlite"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE job_runs (job_code TEXT, status TEXT, message TEXT)")
        conn.executemany("INSERT INTO job_runs VALUES (?, ?, ?)", [
            ("A", "DONE", "ok"), ("B", "ERROR", "connect with stored-value-kept-out-41"), ("C", "DONE", "ok"),
            ("mcp.read-store", "DONE", "MCP read-store by ana")])
        conn.execute("CREATE TABLE web_users (name TEXT, password_hash TEXT)")
        conn.execute("CREATE TABLE mcp_requests (user_id TEXT, ip TEXT)")
    data = tmp_path / "data"
    data.mkdir()
    (data / "db_instances.json").write_text('{"x": "token=abc"}', encoding="utf-8")
    mcp = json.loads(SHIPPED_MCP.read_text(encoding="utf-8"))
    mcp.update(mcp_changes or {})
    (data / M.FILE_NAME).write_text(json.dumps(mcp), encoding="utf-8")
    return T.ToolContext(settings=settings, store_target=StoreTarget.coerce(str(db)), tool_root=tmp_path,
                         commands_path=data / "telegram_support_commands.json",
                         users_path=data / "telegram_users.json", asker_user_id="1",
                         redact=T.Redactor({"STORE_REF": "stored-value-kept-out-41"}), data_dir=data,
                         mcp=T.mcp_read_tools(data), store_admin=store_admin)


def _query(context: T.ToolContext, sql: str, **extra) -> T.ToolOutput:
    return T.run_tool(context, "read-store", {"view": "query", "sql": sql, **extra})


def test_read_store_reads_and_caps_its_rows_at_the_nodes_mcp_limit(tmp_path):
    context = _context(tmp_path, mcp_changes={"store_query_max_rows": 2})
    output = _query(context, "SELECT job_code, status FROM job_runs ORDER BY job_code")
    data = json.loads(output.content)
    assert not output.is_error, output.content
    assert data["rows"] == [["A", "DONE"], ["B", "ERROR"]] and data["truncated"] is True


def test_read_store_cannot_write_even_past_the_check(tmp_path):
    context = _context(tmp_path)
    # The guard refuses it by word; the read-only connection is the second line.
    assert _query(context, "INSERT INTO job_runs VALUES ('X', 'DONE', '')").is_error
    with sqlite3.connect(tmp_path / "store.sqlite") as conn:
        assert conn.execute("SELECT COUNT(*) FROM job_runs").fetchone()[0] == 4


def test_read_store_takes_its_fields_wrapped_as_a_command_tools_are(tmp_path):
    output = T.run_tool(_context(tmp_path), "read-store", {"request": {"view": "query", "sql": "SELECT 1 AS one"}})
    assert not output.is_error and json.loads(output.content)["rows"] == [[1]]


def test_the_schema_leaves_out_the_blocked_tables_even_for_an_admin(tmp_path):
    data = json.loads(T.run_tool(_context(tmp_path), "read-store", {"view": "schema"}).content)
    assert "job_runs" in data["tables"] and "mcp_requests" in data["tables"] and "web_users" not in data["tables"]
    again = tmp_path / "again"
    again.mkdir()
    assert "web_users" in _query(_context(again), "SELECT * FROM web_users").content


def test_below_the_store_admin_level_the_open_tables_only_without_the_mcp_rows(tmp_path):
    context = _context(tmp_path, store_admin=False)
    assert "mcp_requests is the admin's" in _query(context, "SELECT * FROM mcp_requests").content
    rows = json.loads(_query(context, "SELECT job_code FROM job_runs ORDER BY job_code").content)["rows"]
    assert rows == [["A"], ["B"], ["C"]]
    assert "mcp_requests" not in json.loads(T.run_tool(context, "read-store", {"view": "schema"}).content)["tables"]


def test_a_secret_in_a_store_row_never_reaches_the_model(tmp_path):
    output = _query(_context(tmp_path), "SELECT message FROM job_runs WHERE job_code = 'B'")
    assert "stored-value-kept-out-41" not in output.content and "***" in output.content


def test_tools_mode_off_offers_no_tool_and_runs_none(tmp_path):
    context = _context(tmp_path, tools_mode="off")
    assert T.tool_definitions(context.settings, context.mcp) == []
    assert _query(context, "SELECT 1").is_error


@pytest.mark.parametrize("name", DROPPED)
def test_a_dropped_tool_of_the_assistants_own_is_neither_offered_nor_run(tmp_path, name):
    context = _context(tmp_path)
    assert name not in [tool["name"] for tool in T.tool_definitions(context.settings, context.mcp)]
    output = T.run_tool(context, name, {"sql": "SELECT 1", "path": "data", "pattern": "x", "server_id": "X"})
    assert output.is_error and f"no tool {name} is available" in output.content


def test_a_long_result_is_cut_and_says_so():
    text = T.for_the_model(T.ToolOutput("x" * 5000), 1000)
    assert len(text) < 1200 and "cut: 4000 more characters" in text


def test_the_tool_list_never_changes_between_questions(tmp_path):
    """It is part of the cached prefix: the same settings give the same bytes."""
    context = _context(tmp_path)
    assert (json.dumps(T.tool_definitions(context.settings, context.mcp))
            == json.dumps(T.tool_definitions(context.settings, context.mcp)))


# --------------------------------------------------------------------------- #
# Found by the read-only review of 2026-10-31 (Gemini), each one checked and held here.
# --------------------------------------------------------------------------- #
def test_a_blocked_table_named_in_double_quotes_is_still_refused():
    """A double-quoted name is an identifier: "web_users" is that table, not a string."""
    with pytest.raises(T.ReadOnlyRefusal, match="web_users"):
        T.read_only_sql('SELECT * FROM "web_users"', blocked_tables=["web_users"])


def test_a_comment_mysql_executes_is_refused():
    """MySQL runs the text of /*! ... */ - taking comments out would hide it from every check."""
    with pytest.raises(T.ReadOnlyRefusal, match="executed by MySQL"):
        T.read_only_sql("SELECT 1 /*!50000 , (SELECT 1) */")
    assert T.read_only_sql("SELECT '/*! not a comment */' AS x")
