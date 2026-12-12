"""The schema marker records the newest schema built, dated when it moved, and check says where the code stands.

G-09 (2.1): schema_meta read MetricStore 4 "since 2026-12-03T06:03:07Z" while no code had said 4 before
2026-12-05. The upsert changed the version and left updated_at at the row's first insert, so the date named
the wrong moment and the writer - d1cdce5d's code, run from the master - looked unknown. A worker on 3 beside
a master on 4 also wrote the row over each other, each run redoing its DDL in silence.
"""

import re
import sqlite3
import time
from pathlib import Path

from dbabrain.db import backend
from dbabrain.db import cli as db_cli

DB = Path(__file__).resolve().parents[2] / "dbabrain" / "db"


def _conn(tmp_path):
    conn = sqlite3.connect(tmp_path / "s.sqlite")
    conn.row_factory = sqlite3.Row
    return conn


def _row(conn, owner):
    return conn.execute("SELECT schema_version, updated_at FROM schema_meta WHERE schema_name = ?", (owner,)).fetchone()


def test_an_older_tree_does_not_lower_the_marker(tmp_path):
    conn = _conn(tmp_path)
    backend.record_schema_version(conn, "MetricStore", 4)
    backend.record_schema_version(conn, "MetricStore", 3)
    assert _row(conn, "MetricStore")["schema_version"] == 4


def test_the_date_moves_with_the_version(tmp_path, monkeypatch):
    conn = _conn(tmp_path)
    conn.execute("CREATE TABLE schema_meta (schema_name TEXT PRIMARY KEY, schema_version INTEGER NOT NULL, "
                 "updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f', 'now')))")
    backend.record_schema_version(conn, "MetricStore", 3)
    first = _row(conn, "MetricStore")["updated_at"]
    time.sleep(0.01)
    backend.record_schema_version(conn, "MetricStore", 3)
    assert _row(conn, "MetricStore")["updated_at"] == first
    backend.record_schema_version(conn, "MetricStore", 4)
    assert _row(conn, "MetricStore")["updated_at"] > first


def test_each_owner_is_said_beside_this_codes_version():
    rows = {row["owner"]: row["state"] for row in backend.schema_versions_against_code(
        {"MetricStore": 4, "BackupCatalogStore": 13, "SlaStore": 1, "Gone": 2},
        {"MetricStore": 3, "BackupCatalogStore": 14, "SlaStore": 1, "LockdownStore": 1})}
    assert rows == {"MetricStore": "code behind", "BackupCatalogStore": "code ahead", "SlaStore": "current",
                    "Gone": "not this code's", "LockdownStore": "not built"}


def test_check_knows_the_version_of_every_owner_the_code_writes():
    written = set()
    for path in DB.glob("*.py"):
        for owner in re.findall(r'record_schema_version\(\s*conn,\s*"(\w+)"', path.read_text(encoding="utf-8")):
            written.add(owner)
    assert written and written <= set(db_cli._code_schema_versions())
