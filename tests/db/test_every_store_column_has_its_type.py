"""Every store column is declared once, with its type and its limit (2.0.0, 1.504).

The operator, 2026-12-03 (translated): *PostgreSQL must not store text for a datetime column - SQLite
has no types, so text there; PostgreSQL must store a proper timestamptz for every datetime column* and
*every column with its type and a clear limit*. Read that day, the store's DDL was SQLite's (588 bare
``TEXT``, 247 ``INTEGER``, 11 ``REAL``) and a PostgreSQL store took it as written.

So the DDL carries the real types; SQLite gets them as its own storage classes and a PostgreSQL store
as written; what PostgreSQL sends back reads as SQLite's rows did (a moment as UTC ``...Z`` text, a
flag as 0/1), so no app reads two shapes; a PostgreSQL store made before is refused until
``db migrate-types`` moves it - and that command's pieces are held here: what it compares, how each
value converts, and that a text is never cut to fit.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest

from dbabrain.db import backend, migrate_types
from dbabrain.db.backend import SqliteConnection, render_sqlite_ddl

DB = Path(__file__).resolve().parents[2] / "dbabrain" / "db"
#: The free text that stays unbounded ``TEXT``: an answer, an error, a command's output.
FREE_TEXT = {"answer_text", "command_text", "context_text", "description", "error_text", "message",
             "message_text", "note", "output_text", "question", "raw_stderr", "raw_stdout", "reason",
             "refused_reason", "report_text", "text", "offload_error", "av_scan_result_text",
             # 2.5.0: what in the store proves a run's corrected value, why dbabrain.dev recorded a node's build as it
             # did, and the node's certificate as dbabrain.dev signed it - each said or kept whole, never cut.
             "proof", "why", "certificate"}
_COLUMN = re.compile(r"^\s+([a-z_][a-z_0-9]*)\s+([A-Z]+)\b")
_CREATE = re.compile(r"CREATE TABLE(?: IF NOT EXISTS)?\s+([a-z_0-9]+)")


def _declared():
    """(file, table, column, type word) for every column line of every CREATE TABLE under db/."""
    for path in sorted(DB.glob("*.py")):
        table = None
        for line in path.read_text(encoding="utf-8").splitlines():
            found = _CREATE.search(line)
            if found:
                table = found.group(1)
                continue
            if table and line.strip().startswith(")"):
                table = None
                continue
            column = _COLUMN.match(line) if table else None
            if column and column.group(2) not in ("CONSTRAINT", "PRIMARY", "UNIQUE", "FOREIGN", "CHECK"):
                yield path.name, table, column.group(1), column.group(2)


# --------------------------------------------------------------------------- #
# The declarations
# --------------------------------------------------------------------------- #
def test_no_column_is_declared_as_bare_text_unless_it_is_free_text():
    loose = [f"{name}: {table}.{column}" for name, table, column, word in _declared()
             if word == "TEXT" and column not in FREE_TEXT]
    assert loose == [], "a moment, a flag, a document or a name each has its type and limit"


def test_no_column_is_declared_real_and_no_flag_keeps_a_zero_one_check():
    assert [f"{t}.{c}" for _, t, c, word in _declared() if word == "REAL"] == []
    for path in DB.glob("*.py"):
        for line in path.read_text(encoding="utf-8").splitlines():
            assert not re.search(r"\bBOOLEAN\b.*IN \(0, ?1\)", line), line


def test_every_moment_column_is_a_timestamptz():
    moments = [(t, c, word) for _, t, c, word in _declared()
               if re.search(r"(_at|_until)$", c) and not c.endswith("_attempts")]
    assert moments and all(word == "TIMESTAMPTZ" for _, _, word in moments), \
        [f"{t}.{c} {w}" for t, c, w in moments if w != "TIMESTAMPTZ"]


# --------------------------------------------------------------------------- #
# SQLite: the same DDL, as its own storage classes
# --------------------------------------------------------------------------- #
def test_sqlite_takes_the_typed_ddl_as_its_own_storage_classes():
    ddl = ("CREATE TABLE t (at TIMESTAMPTZ NOT NULL, on_disk BOOLEAN NOT NULL DEFAULT FALSE, "
           "cost NUMERIC(18,8) NULL, name VARCHAR(4000) NULL, doc JSON NULL, day DATE NULL, date TEXT)")
    assert render_sqlite_ddl(ddl) == ("CREATE TABLE t (at TEXT NOT NULL, on_disk INTEGER NOT NULL DEFAULT FALSE, "
                                      "cost REAL NULL, name TEXT NULL, doc TEXT NULL, day TEXT NULL, date TEXT)")
    query = "SELECT * FROM t WHERE note = 'VARCHAR(4000) BOOLEAN'"
    assert render_sqlite_ddl(query) == query, "only DDL is rendered: a literal in a query is left alone"


def test_a_sqlite_store_reads_and_writes_as_it_always_has(tmp_path):
    conn = sqlite3.connect(tmp_path / "s.sqlite", factory=SqliteConnection)
    conn.executescript("CREATE TABLE t (at TIMESTAMPTZ NULL, flag BOOLEAN NOT NULL DEFAULT FALSE, "
                       "cost NUMERIC(18,8) NULL);")
    conn.execute("INSERT INTO t (at, flag, cost) VALUES (?, ?, ?)", ("2026-12-03T03:42:22Z", True, 0.25))
    assert conn.execute("SELECT at, flag, cost FROM t WHERE flag = TRUE").fetchone() == ("2026-12-03T03:42:22Z", 1, 0.25)
    assert [row[2] for row in conn.execute("PRAGMA table_info(t)")] == ["TEXT", "INTEGER", "REAL"]


# --------------------------------------------------------------------------- #
# PostgreSQL: read back in the same shapes
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("sent, read", [
    ("2026-12-03 03:42:22+00", "2026-12-03T03:42:22Z"),
    ("2026-12-03 03:42:22.5+00", "2026-12-03T03:42:22.500000Z"),
    ("2026-12-03 03:42:22.514536+00", "2026-12-03T03:42:22.514536Z"),
    ("infinity", "infinity"),
])
def test_a_postgresql_moment_reads_as_the_utc_text_sqlite_gives(sent, read):
    assert backend._moment_text(sent) == read


def test_a_postgresql_flag_reads_as_zero_or_one_and_a_number_as_a_float():
    reads = backend._POSTGRES_READS
    assert (reads[16]("t"), reads[16]("f"), reads[1700]("0.12500000")) == (1, 0, 0.125)


def test_the_flags_the_backend_sends_as_booleans_are_exactly_the_boolean_columns():
    declared = {}
    for _, _, column, word in _declared():
        declared.setdefault(column, set()).add(word)
    booleans = {column for column, words in declared.items() if "BOOLEAN" in words}
    assert backend.BOOLEAN_COLUMNS == booleans
    assert {c: w for c, w in declared.items() if "BOOLEAN" in w and len(w) > 1} == {},         "a flag's name is a flag in every table, or a 0/1 sent as a boolean lands in an integer column"


@pytest.mark.parametrize("sql, params, sent", [
    ("INSERT INTO report_types (report_type, active, note) VALUES (?, ?, ?)", ("x", 1, "n"), ("x", True, "n")),
    ("UPDATE backup_files SET on_disk = ?, state = ? WHERE file_id = ?", (0, "pruned", 1), (False, "pruned", 1)),
    ("SELECT * FROM web_users WHERE username = ? AND is_active = ?", ("a", 1), ("a", True)),
    ("UPDATE t SET retries = ? WHERE id = ?", (1, 0), (1, 0)),
    ("INSERT INTO t (note, is_active) VALUES ('a,b', ?)", (1,), (True,)),
])
def test_a_flag_written_as_zero_or_one_reaches_postgresql_as_a_boolean(sql, params, sent):
    """pg8000 sends a Python int as an integer, which PostgreSQL will not put in a boolean column."""
    assert backend.flags_as_booleans(sql, params) == sent
    assert [type(value) for value in backend.flags_as_booleans(sql, params)] == [type(value) for value in sent]


class _Answers:
    def __init__(self, data_type):
        self.data_type, self.asked = data_type, []

    def execute(self, sql, params=()):
        self.asked.append(sql)
        return self

    def fetchone(self):
        return None if self.data_type is None else (self.data_type,)


def test_a_postgresql_store_made_before_is_known_by_its_schema_meta(monkeypatch):
    monkeypatch.setattr(backend, "PostgresConnection", _Answers)
    assert backend.postgres_store_is_untyped(_Answers("text")) is True
    assert backend.postgres_store_is_untyped(_Answers("timestamp with time zone")) is False
    assert backend.postgres_store_is_untyped(_Answers(None)) is False, "a new store is made typed"
    assert "db migrate-types" in backend.UNTYPED_STORE


# --------------------------------------------------------------------------- #
# db migrate-types
# --------------------------------------------------------------------------- #
def _col(data_type, *, length=None, precision=None, scale=None, default=None, nullable="YES"):
    return {"data_type": data_type, "character_maximum_length": length, "numeric_precision": precision,
            "numeric_scale": scale, "column_default": default, "is_nullable": nullable}


def test_the_plan_is_the_live_columns_against_what_this_version_makes():
    live = {"restore_runs": {"point_in_time": _col("text"), "tier": _col("text"), "restore_run_id": _col("bigint")},
            "schema_meta": {"updated_at": _col("text")},
            "a_table_the_code_no_longer_makes": {"x": _col("text")}}
    made = {"restore_runs": {"point_in_time": _col("timestamp with time zone"),
                             "tier": _col("character varying", length=4000), "restore_run_id": _col("bigint"),
                             "latest": _col("boolean", default="false", nullable="NO")},
            "schema_meta": {"updated_at": _col("timestamp with time zone", default="now()")}}

    plan = migrate_types.plan(live, made, probe_schema="db_ops_typed_probe")

    assert [item["table"] for item in plan] == ["restore_runs", "schema_meta"], "schema_meta last"
    assert plan[0]["changes"] == [{"column": "point_in_time", "from": "text", "to": "timestamptz", "default": None},
                                  {"column": "tier", "from": "text", "to": "varchar(4000)", "default": None}]
    assert plan[0]["adds"] == [{"column": "latest", "type": "boolean", "nullable": False, "default": "false"}]
    assert plan[1]["changes"][0]["default"] == "now()"


@pytest.mark.parametrize("old, new, expression", [
    ("text", "timestamptz", "NULLIF(btrim(\"c\"::text), '')::timestamptz"),
    ("bigint", "timestamptz", "to_timestamp(\"c\")"),
    ("bigint", "boolean", "(\"c\" <> 0)"),
    ("text", "json", "NULLIF(\"c\"::text, '')::json"),
    ("double precision", "numeric(12,4)", "\"c\"::numeric"),
    ("text", "varchar(4000)", "\"c\""),
])
def test_each_value_converts_and_empty_text_becomes_null(old, new, expression):
    assert migrate_types.converted("c", old, new) == expression


def test_a_text_is_never_cut_to_fit_its_new_limit():
    """A cast to varchar(n) cuts silently; an assignment refuses. The plan counts what is too long."""
    assert "::varchar" not in migrate_types.converted("c", "text", "varchar(4000)")


def test_the_scan_counts_what_would_not_convert_in_one_read_of_the_table():
    class Conn:
        def execute(self, sql, params=()):
            self.sql, self.params = sql, params
            return self

        def fetchone(self):
            return (3, 0, 1)

    conn = Conn()
    found = migrate_types.blockers(conn, "t", [{"column": "at", "from": "text", "to": "timestamptz"},
                                               {"column": "doc", "from": "text", "to": "json"},
                                               {"column": "name", "from": "text", "to": "varchar(4000)"}])
    assert found == {"at": 3, "name": 1}
    assert conn.sql.count("FROM \"t\"") == 1 and conn.params == (migrate_types._MOMENT,)
    assert "length(\"name\") > 4000" in conn.sql


def test_a_sqlite_store_has_nothing_to_move():
    class Target:
        is_sqlite = True

    report = migrate_types.run(Target(), (), apply=True, restore_moments=lambda conn: {})
    assert report["tables"] == [] and report["applied"] is False and "SQLite" in report["message"]


def test_a_typed_copy_is_made_beside_the_store_and_never_over_it():
    """``--into`` leaves the store's own schema as it was - the way back - so it cannot name that schema."""
    class Target:
        is_sqlite = False

        class store:
            class postgresql:
                schema = "db_ops"

    for into in ("", "db_ops"):
        report = migrate_types.copy_into(Target(), into, (), apply=True, replace=True,
                                         restore_moments=lambda conn: {})
        assert report["applied"] is False and report["message"].startswith("refused")


def test_a_copied_value_converts_as_the_in_place_move_converts_it():
    class Conn:
        def __init__(self):
            self.sql = []

        def execute(self, sql, params=()):
            self.sql.append(sql)
            return self

        def fetchall(self):
            return []

        def fetchone(self):
            return None

        def commit(self):
            pass

    conn = Conn()
    have = {"at": {"data_type": "text"}, "on_disk": {"data_type": "bigint"}, "name": {"data_type": "text"}}
    want = {"at": {"data_type": "timestamp with time zone"}, "on_disk": {"data_type": "boolean"},
            "name": {"data_type": "character varying", "character_maximum_length": 4000},
            "latest": {"data_type": "boolean"}}
    report = migrate_types.copy_table(conn, "t", source="db_ops", into="dbabrain", have=have, want=want,
                                      from_temp=False)
    insert = next(sql for sql in conn.sql if sql.startswith("INSERT"))
    assert insert == ('INSERT INTO "dbabrain"."t" ("at", "on_disk", "name") OVERRIDING SYSTEM VALUE SELECT '
                      + ", ".join([migrate_types.converted("at", "text", "timestamptz"),
                                   migrate_types.converted("on_disk", "bigint", "boolean"), '"name"'])
                      + ' FROM "db_ops"."t"')
    assert report["not_in_source"] == ["latest"] and report["converted"] == 3


def test_an_id_held_twice_by_the_same_row_is_kept_once_and_one_that_differs_stops_the_table():
    """job_runs_history had no key before 0.24.0, and the estate's held 544 ids twice - an archive pass
    run again, each pair the same row. The copy's key keeps one; an id whose rows differ is not chosen."""
    class Conn:
        def __init__(self, differ):
            self.differ, self.sql = differ, []

        def execute(self, sql, params=()):
            self.sql.append(sql)
            self.last = sql
            return self

        def fetchall(self):
            return []

        def fetchone(self):
            if "contype = 'p'" in self.last:
                return {"conname": "job_runs_history_pkey", "columns": "log_id"} if self.sql.count(self.last) % 2 else None
            if "GROUP BY" in self.last:
                return {"ids": 544, "extra": 544, "differ": self.differ}
            return None

        def commit(self):
            pass

    have = {"log_id": {"data_type": "bigint"}}
    want = {"log_id": {"data_type": "bigint"}}
    same = Conn(differ=0)
    report = migrate_types.copy_table(same, "job_runs_history", source="db_ops", into="dbabrain", have=have,
                                      want=want, from_temp=False)
    assert report["same_rows_kept_once"] == {"ids": 544, "extra_rows": 544, "ids_that_differ": 0}
    assert any(sql.endswith('ON CONFLICT ON CONSTRAINT "job_runs_history_pkey" DO NOTHING') for sql in same.sql)
    with pytest.raises(ValueError, match="differ"):
        migrate_types.copy_table(Conn(differ=3), "job_runs_history", source="db_ops", into="dbabrain",
                                 have=have, want=want, from_temp=False)
