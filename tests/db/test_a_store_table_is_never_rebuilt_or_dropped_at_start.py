"""A store table is never rebuilt or dropped at start - one found without what it is built with stops the start.

Until 2.3 three start-up checks rebuilt their table (copy, DROP TABLE, rename) when they thought it old, and on
PostgreSQL `PRAGMA foreign_key_list` answered nothing, so every schema bump rebuilt two of them. 2.89.91 bumped the
schema on the worker (2026-12-17 09:23Z) and the drop of telegram_command_messages was refused only because another
table's foreign key pointed at it: the daemon could not start. The operator: *never drop anything, and the code must
never drop or delete on its own.* These tests hold that the foreign key is read on PostgreSQL as it is on SQLite,
and that a table lacking what it is built with is refused with its rows untouched.
"""
from __future__ import annotations

import sqlite3

import pytest

from dbabrain.db import store_schema
from dbabrain.db.backend import translate_statement


def _sqlite(tmp_path) -> sqlite3.Connection:
    conn = sqlite3.connect(tmp_path / "store.sqlite")
    conn.row_factory = sqlite3.Row
    return conn


def test_the_foreign_key_pragma_is_read_from_postgresqls_catalog_not_skipped():
    sql = translate_statement("PRAGMA foreign_key_list(telegram_command_messages);")

    assert sql is not None
    assert "information_schema.table_constraints" in sql and "'FOREIGN KEY'" in sql
    assert "tc.table_name = 'telegram_command_messages'" in sql
    # The two names SQLite gives and the two checks read.
    assert 'AS "table"' in sql and 'AS "from"' in sql


def test_a_tuning_pragma_is_still_skipped_on_postgresql():
    assert translate_statement("PRAGMA foreign_keys = ON;") is None


def test_a_reports_table_without_its_key_is_refused_and_keeps_every_row(tmp_path):
    conn = _sqlite(tmp_path)
    conn.execute("CREATE TABLE reports (report_id INTEGER PRIMARY KEY, report_type TEXT)")
    conn.execute("INSERT INTO reports (report_type) VALUES ('kept')")

    with pytest.raises(store_schema.StoreTableNotAsBuilt, match="reports lacks its foreign key"):
        store_schema.rebuild_reports_table_if_needed(conn)

    assert [row["report_type"] for row in conn.execute("SELECT report_type FROM reports")] == ["kept"]
    assert conn.execute("SELECT name FROM sqlite_master WHERE name LIKE '%_new'").fetchall() == []


def test_a_command_table_with_its_key_and_columns_is_left_as_it_is(tmp_path):
    conn = _sqlite(tmp_path)
    conn.execute("CREATE TABLE telegram_messages (telegram_message_id INTEGER PRIMARY KEY)")
    columns = ", ".join(f"{name} TEXT" for name in sorted({
        "update_id", "message_id", "message_date", "chat_id", "chat_type", "user_id", "text", "command_prefix",
        "command_payload", "command_id", "command_status", "reply_message_id", "processed_at", "process_note",
        "raw_json", "created_at"}))
    conn.execute(f"CREATE TABLE telegram_command_messages (telegram_command_message_id INTEGER PRIMARY KEY, "
                 f"telegram_message_id INTEGER REFERENCES telegram_messages (telegram_message_id), {columns})")
    conn.execute("INSERT INTO telegram_command_messages (chat_id) VALUES ('kept')")

    store_schema.migrate_telegram_command_messages_table(conn)

    assert [row["chat_id"] for row in conn.execute("SELECT chat_id FROM telegram_command_messages")] == ["kept"]


def test_a_command_table_without_its_key_is_refused_never_rebuilt(tmp_path):
    conn = _sqlite(tmp_path)
    conn.execute("CREATE TABLE telegram_command_messages (telegram_command_message_id INTEGER PRIMARY KEY, chat_id TEXT)")
    conn.execute("INSERT INTO telegram_command_messages (chat_id) VALUES ('kept')")

    with pytest.raises(store_schema.StoreTableNotAsBuilt, match="does not rebuild or drop a table itself"):
        store_schema.migrate_telegram_command_messages_table(conn)

    assert [row["chat_id"] for row in conn.execute("SELECT chat_id FROM telegram_command_messages")] == ["kept"]


def test_a_send_table_missing_columns_is_refused_naming_them(tmp_path):
    conn = _sqlite(tmp_path)
    conn.execute("CREATE TABLE telegram_send_messages (send_tlgmsg_id INTEGER PRIMARY KEY, row_ins_date TEXT)")

    with pytest.raises(store_schema.StoreTableNotAsBuilt, match="message_text, tlgchat_id"):
        store_schema.migrate_telegram_send_messages_table(conn)
