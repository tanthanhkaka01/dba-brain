"""Rows whose secret is an envelope sealed with the store's passphrase - re-sealed as a NEW row (1.0.0, 1.411).

Two tables keep something only the secret store's passphrase opens: ``repository_keys`` (an age key's
private half) and ``backup_certificates`` (a SQL Server backup certificate and its private key). When
the passphrase is changed, the operator, 2026-11-21 (translated): *do not update that important data
and lose its trace - set the old one inactive, then make the new one active*. So a rotation never
rewrites an envelope: each active row is copied whole into a new row sealed with the new passphrase,
and the old row is marked ``retired_at`` / ``replaced_by`` / ``retired_reason`` and left exactly as it
was. Everything that refers to the old row by its id (an encrypted file's ``key_id``) is followed to the
active row of the same key by the store that reads it.

The table's own UNIQUE (``recipient``; ``server_id, certificate_name, thumbprint``) held one row per key;
from schema 2 it holds one ACTIVE row per key - a partial unique index - so the retired generations
can stay beside the active one. A table still holding schema 1's UNIQUE stops the start (2.3): dbabrain
never drops that constraint, nor rebuilds the table, itself.
"""

from __future__ import annotations

import json
from typing import Any

from dbabrain.db import backend as backend_mod
from dbabrain.db.store import utc_now_text
from dbabrain.db.store_schema import StoreTableNotAsBuilt
from dbabrain.lib import secret_text

#: What a retired row carries; NULL on the active one.
RETIRE_COLUMNS = (("retired_at", "TIMESTAMPTZ NULL"), ("replaced_by", "INTEGER NULL"), ("retired_reason", "VARCHAR(4000) NULL"))
#: The two tables :func:`migrate` is called for, and schema 1's UNIQUE on each - what ``store_steps`` asks before a start.
SCHEMA_ONE_UNIQUES = (("backup_certificates", "uq_backup_certificates"), ("repository_keys", "uq_repository_keys_recipient"))
_RETIRE_NAMES = tuple(name for name, _ in RETIRE_COLUMNS)


def migrate(conn: Any, backend: str, *, table: str, old_constraint: str, index: str,
            unique_columns: tuple[str, ...]) -> None:
    """Bring a schema-1 ``table`` to schema 2: the retire columns, and UNIQUE over the active rows only.

    The retire columns and the partial unique index are added where the table stands. A table still
    holding schema 1's UNIQUE (``old_constraint``) is refused with :class:`StoreTableNotAsBuilt` before
    anything is changed: taking that constraint away is a DROP on PostgreSQL and a whole-table rebuild on
    SQLite (which cannot drop a table constraint), and dbabrain never drops or rebuilds on its own. Run
    twice, it changes nothing.
    """
    if holds_constraint(conn, backend, table, old_constraint):
        raise StoreTableNotAsBuilt(still_holds(backend, table, old_constraint))
    if backend == backend_mod.POSTGRESQL_BACKEND:
        for name, sql in RETIRE_COLUMNS:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {name} {sql}")
    else:
        present = {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for name, sql in RETIRE_COLUMNS:
            if name not in present:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {sql}")
    conn.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {index} ON {table} ({', '.join(unique_columns)}) "
                 "WHERE retired_at IS NULL")


# Until 2.3 this migration dropped schema 1's UNIQUE on PostgreSQL and, on SQLite, renamed the table aside, made it
# again from today's CREATE, copied the rows and DROPPED the old copy - at start, on its own. The operator,
# 2026-12-17, after a start-up rebuild of another table came within a foreign key of losing 715 rows: *never drop
# anything, and the code must never drop or delete on its own.* Every store made from 1.0.0 is built without it.
def holds_constraint(conn: Any, backend: str, table: str, constraint: str) -> bool:
    if backend == backend_mod.POSTGRESQL_BACKEND:
        row = conn.execute("SELECT COUNT(*) AS n FROM pg_constraint WHERE conname = ? AND conrelid = to_regclass(?)",
                           (constraint, table)).fetchone()
        return bool(row and row["n"])
    declared = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()
    return declared is not None and constraint in str(declared["sql"] or "")


def still_holds(backend: str, table: str, constraint: str) -> str:
    how = (f"drop it by hand (ALTER TABLE {table} DROP CONSTRAINT {constraint})"
           if backend == backend_mod.POSTGRESQL_BACKEND else
           f"SQLite cannot drop a table constraint: make {table} again by hand from this version's CREATE TABLE "
           "with every row it holds")
    return (f"store table {table} still holds schema 1's UNIQUE {constraint} (one row per key, where a passphrase "
            f"change keeps the retired rows beside the active one); dbabrain does not drop a constraint or rebuild a "
            f"table itself - {how}, then start again")


def reseal(conn: Any, *, table: str, id_column: str, envelope_column: str, unique_columns: tuple[str, ...],
           old_passphrase: str, new_passphrase: str, reason: str) -> list[dict[str, Any]]:
    """Every active row of ``table`` re-sealed as a new row, the old one retired - on *conn*, so the
    caller's transaction holds it all or none. Raises before writing anything when one active row does
    not open with *old_passphrase*. Answers ``[{old_id, new_id}]``; the envelopes are never returned.
    """
    if not old_passphrase or not new_passphrase or old_passphrase == new_passphrase:
        raise ValueError("an old and a different new passphrase are both required")
    rows = [dict(r) for r in conn.execute(
        f"SELECT * FROM {table} WHERE retired_at IS NULL ORDER BY {id_column}").fetchall()]
    opened = []
    for row in rows:
        try:
            plain = secret_text.decrypt_secret_text(json.loads(row[envelope_column]), old_passphrase)
        except Exception as exc:  # noqa: BLE001 - one row that does not open stops the whole rotation
            raise ValueError(f"{table} row {row[id_column]} does not open with the old passphrase "
                             f"({type(exc).__name__}) - nothing was changed") from exc
        opened.append((row, plain))
    now = utc_now_text()
    done = []
    for row, plain in opened:
        old_id = int(row[id_column])
        # Retired first: the active row's UNIQUE would refuse its copy while it is still active.
        conn.execute(f"UPDATE {table} SET retired_at = ?, retired_reason = ? WHERE {id_column} = ? "
                     "AND retired_at IS NULL", (now, reason, old_id))
        copy = {k: v for k, v in row.items() if k != id_column and k not in _RETIRE_NAMES}
        copy[envelope_column] = json.dumps(secret_text.encrypt_secret_text(plain, new_passphrase))
        conn.execute(f"INSERT INTO {table} ({', '.join(copy)}) VALUES ({', '.join('?' for _ in copy)})",
                     tuple(copy.values()))
        where = " AND ".join(f"{c} = ?" for c in unique_columns)
        new = conn.execute(f"SELECT {id_column}, {envelope_column} FROM {table} WHERE {where} "
                           "AND retired_at IS NULL", tuple(row[c] for c in unique_columns)).fetchone()
        if new is None or secret_text.decrypt_secret_text(json.loads(new[envelope_column]), new_passphrase) != plain:
            raise ValueError(f"{table} row {old_id}: its new row does not read back sealed with the new "
                             "passphrase - nothing was changed")
        conn.execute(f"UPDATE {table} SET replaced_by = ? WHERE {id_column} = ?", (int(new[id_column]), old_id))
        done.append({"old_id": old_id, "new_id": int(new[id_column])})
    return done
