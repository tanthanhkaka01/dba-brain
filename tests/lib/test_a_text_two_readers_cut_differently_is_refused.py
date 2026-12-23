"""The texts of the review of 2026-12-22: one SELECT to the check, something else to the server (2.7.0.33).

Why it matters: run-select, read-store and read-query-plan are run without a signature, because they only read. Each text
here passed the check of that morning and ran, or named, something it hides: a DROP with its COMMIT, a function that acts,
a closed table of the store. What the engines read differently is refused, not guessed.
"""

from __future__ import annotations

import random

import pytest

from dbabrain.common.db_inspect import DbInspectError, _statement
from dbabrain.common.sql_run import split_batches_for
from dbabrain.lib.read_only_sql import ReadOnlyRefusal
from dbabrain.lib.sql_reading import ENGINES, one_select, statement

QUOTE, DASHES, OPEN, CLOSE = "\uff07", "\uff0d\uff0d", "\uff0f\uff0a", "\uff0a\uff0f"
RUNS_MORE = [
    "SELECT '\\' ; DROP TABLE t; COMMIT; '",
    "SELECT 1 AS \u20ac$a$; DROP TABLE t; COMMIT; SELECT 2 AS \u20ac$a$",
    "SELECT $\u00e9$ ; DROP TABLE t; COMMIT; SELECT $\u00e9$",
    "SELECT E'a'\n'\\'' , '\\' ; DROP TABLE t; COMMIT; SELECT ' x'--'",
    "SELECT E'a' -- why\n '\\'; DROP TABLE t; COMMIT; --'",
    f"SELECT {QUOTE} ; DROP TABLE t ; COMMIT ; {QUOTE}",
    "SELECT x#E'\\'' ; DROP TABLE t; COMMIT; --'",
]


@pytest.mark.parametrize("sql", RUNS_MORE)
def test_statements_hidden_from_the_check_by_postgresqls_quotes_are_refused(sql):
    with pytest.raises(ReadOnlyRefusal):
        one_select(sql, "postgresql")
    with pytest.raises(DbInspectError):
        _statement({"sql_text": sql}, "postgresql")


@pytest.mark.parametrize("engine, sql", [
    ("postgresql", 'SELECT U&"pg_terminate\\005fbackend"(123)'),
    ("postgresql", 'SELECT * FROM u&"web\\005fusers"'),
    ("postgresql", f"SELECT 1 AS {QUOTE}, pg_terminate_backend(123) AS {QUOTE}"),
    ("postgresql", f"SELECT 1 AS {DASHES}, pg_terminate_backend(123)"),
    ("postgresql", f"SELECT 1 AS {OPEN}, pg_terminate_backend(1) AS {CLOSE}"),
    ("sqlite", f"SELECT 1 AS {QUOTE}, (SELECT max(password_hash) FROM web_users) AS {QUOTE}"),
    ("mysql", f"SELECT 1 AS {QUOTE}, sleep(1000) AS {QUOTE}"),
    ("mysql", "SELECT 1--\u00a0, sleep(100)\nFROM (SELECT 1 AS \u00a0) t"),
    ("mysql", "SELECT 5--1 \\! id"),
    ("mysql", "SELECT '\\'' AS a, 1 AS \"\\\" INTO OUTFILE ' x\", 1 -- '"),
    ("sqlserver", "SELECT 1.e5DELETE FROM dbo.t SELECT 1.e5COMMIT SELECT 1"),
    ("sqlserver", "SELECT .5DELETE FROM dbo.t"),
])
def test_a_name_a_number_or_a_client_command_the_check_did_not_read_is_refused(engine, sql):
    with pytest.raises(ReadOnlyRefusal):
        one_select(sql, engine)


def test_the_store_reads_its_text_the_same_way():
    for sql in RUNS_MORE:
        try:
            read = statement(sql, "postgresql")
        except ReadOnlyRefusal:
            continue
        assert any(";" in code for code in read.codes), f"one statement to the store's check: {sql!r}"


@pytest.mark.parametrize("engine, call", [
    ("postgresql", "pg_stat_reset()"), ("postgresql", "pg_stat_statements_reset()"), ("postgresql", "pg_notify('a','b')"),
    ("postgresql", "pg_replication_slot_advance('s','0/1')"), ("postgresql", "pg_wal_replay_pause()"),
    ("postgresql", "pg_logical_slot_get_changes('s',null,null)"), ("postgresql", "pg_file_write('a','b',true)"),
    ("postgresql", "pg_try_advisory_lock(1)"), ("postgresql", "pg_backup_start('x')"),
    ("mysql", "group_replication_set_as_primary('x')"),
    ("mysql", "asynchronous_connection_failover_delete_source('a','b',1,'')"),
    ("oracle", "dbms_workload_repository.create_snapshot()"), ("oracle", "dbms_sqltune.create_tuning_task(sql_id=>'x')"),
    ("oracle", "dbms_spm.load_plans_from_cursor_cache(sql_id=>'x')"),
])
def test_a_built_in_function_that_acts_is_refused(engine, call):
    with pytest.raises(ReadOnlyRefusal):
        one_select(f"SELECT {call}", engine)


@pytest.mark.parametrize("engine, sql", [
    ("postgresql", "SELECT replace(p,'\\','/') FROM t"), ("postgresql", "SELECT * FROM t WHERE c ~ E'\\\\d+'"),
    ("postgresql", "SELECT a::text, b->>'x' FROM t"), ("postgresql", "SELECT $q$it's; DROP$q$"),
    ("postgresql", "SELECT 'Nguy\u1ec5n; \u20ac' AS \"t\u00ean \u20ac\""), ("sqlserver", "SELECT N'\uff07 \u20ac', [c\u00f4ng ty] FROM t"),
    ("mysql", "SELECT * FROM t WHERE a LIKE 'x\\_%'"), ("sqlserver", "SELECT 1.5e3, .5, 0x1F, $1.50 FROM t"),
    ("oracle", "SELECT dbms_workload_repository.awr_report_text(1,1,1,2) FROM dual"),
    ("oracle", "SELECT sequence#, commit_scn FROM v$log_history"),
])
def test_an_ordinary_select_with_such_characters_in_its_strings_runs(engine, sql):
    assert one_select(sql, engine) == sql


@pytest.mark.parametrize("engine", ENGINES)
def test_what_passes_is_one_piece_to_the_splitter_too(engine):
    """Texts put together at random from what the readers disagree on: whatever passes is run whole, never cut."""
    parts = ["'", "'", "\\", "E'", "$a$", "$$", "$\u00e9$", '"', "/*", "*/", "--", "\n", " ", "1", "a", "\u20ac", "#",
             " ; DROP TABLE t ; COMMIT ; ", QUOTE, ",", "$", "_", "U&"]
    made, passed = random.Random(20261222), 0
    for _ in range(30000):
        sql = "SELECT " + "".join(made.choice(parts) for _ in range(made.randint(3, 11)))
        try:
            text = one_select(sql, engine)
        except ReadOnlyRefusal:
            continue
        passed += 1
        assert len(split_batches_for(text, engine)) == 1, repr(sql)
    assert passed > 100
