"""A snapshot of the VM, and a row a RESTORE copied from another server, are no backup of this server (2.10.0.1).

One server's VM was snapshotted every night, and SQL Server writes such a snapshot into msdb as a FULL of every database at
once. Seventeen databases read as backed up a few hours ago; one of them had had no backup file for a month, two never.

A RESTORE writes a row as well: the header of the backup it read, under the name of the server that took it. The row of a
backup taken here **and** restored here is the BACKUP's own - 164 of them on six servers, not one written twice - so
``restorehistory`` alone does not tell the two apart, and BACKUP_CHAIN_IDENTITY, which asked nothing else, took such a FULL
for one this server never took. The name does, and it has to be ``SERVERPROPERTY('ServerName')``: on a machine that was
renamed ``@@SERVERNAME`` still answers the old name, and held to that one every backup of the server would be another's.

And the deadlocks of SQL Server on Linux (2.10.0.2): the folder of its files was looked for by a backslash alone.

Each statement is the shipped file's own, run on made-up rows in SQLite after the few spellings T-SQL has of its own are
changed. That SQL Server compiles the files was read on the estate's servers, 2008 R2 to 2025, not here.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

SQL = Path(__file__).resolve().parents[2] / "dbabrain" / "metrics" / "collectors" / "sqlserver"
NOW = datetime(2026, 12, 26, 12, 0, 0)
#: The machine was renamed: BACKUP writes HERE, @@SERVERNAME would still say OLDNAME.
HERE, OLDNAME, ELSEWHERE = "HERE", "OLDNAME", "ELSEWHERE"
AGE = ("005_sqlserver_backup_age.sql", "legacy_2008r2/005_sqlserver_backup_age.sql")
LAST = ("022_sqlserver_last_backup_result.sql", "legacy_2008r2/022_sqlserver_last_backup_result.sql")


def _text(name: str) -> str:
    return re.sub(r"--[^\n]*", "", (SQL / name).read_text(encoding="utf-8"))


def _sqlite(sql: str) -> str:
    """A T-SQL statement in SQLite's words, its DECLAREd numbers in their places."""
    for name, value in re.findall(r"DECLARE @(\w+) int = (\d+);", sql):
        sql = re.sub(rf"@{name}\b", value, re.sub(rf"DECLARE @{name} int = \d+;", "", sql))
    for pattern, said in (
            (r"\s+COLLATE DATABASE_DEFAULT", ""), (r"\bmsdb\.dbo\.", ""), (r"\bsys\.(?=\w)", ""), (r"\bN'", "'"),
            (r"\bISNULL\(", "ifnull("), (r"\bCONCAT\(", "t_concat("), (r"\bLEFT\(", "t_left("), (r"\bLEN\(", "length("),
            (r"DATEDIFF\((hour|minute), ", r"t_between('\1', "), (r"GETDATE\(\)", "t_now()"), (r"@since\b", "'2026-11-26'"),
            (r"CONVERT\(varchar\(19\), ([\w.]+), 120\)", r"\1")):
        sql = re.sub(pattern, said, sql)
    return re.sub(r"(?<=\S)\s+\+\s+(?=\S)", " || ", sql).strip().lstrip(";")


def _between(unit: str, start: str | None, end: str) -> int | None:
    if start is None:
        return None
    seconds = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()
    return int(seconds // (3600 if unit == "hour" else 60))


@pytest.fixture
def server():
    """An instance with one user database, SALES, and an empty msdb."""
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.create_function("SERVERPROPERTY", 1, lambda name: {"ServerName": HERE}[name])
    db.create_function("t_concat", -1, lambda *parts: "".join("" if part is None else str(part) for part in parts))
    db.create_function("t_left", 2, lambda text, size: str(text)[:max(int(size), 0)])
    db.create_function("t_now", 0, lambda: NOW.isoformat(" "))
    db.create_function("t_between", 3, _between)
    db.create_function("REVERSE", 1, lambda text: str(text)[::-1])
    db.create_function("PATINDEX", 2, _patindex)
    db.create_function("CHARINDEX", 2, lambda wanted, text: str(text).find(wanted) + 1)
    db.executescript("""
        CREATE TABLE databases (database_id, name, state DEFAULT 0, state_desc DEFAULT 'ONLINE', is_read_only DEFAULT 0,
          recovery_model_desc DEFAULT 'FULL');
        CREATE TABLE backupset (backup_set_id INTEGER PRIMARY KEY, media_set_id, database_name, type, server_name,
          is_snapshot DEFAULT 0, is_copy_only DEFAULT 0, backup_set_uuid, backup_start_date, backup_finish_date,
          backup_size DEFAULT 1048576, compressed_backup_size DEFAULT 1048576, last_lsn DEFAULT 1,
          has_backup_checksums DEFAULT 1);
        CREATE TABLE backupmediafamily (media_set_id, physical_device_name);
        CREATE TABLE restorehistory (backup_set_id);
        INSERT INTO databases (database_id, name) VALUES (5, 'SALES');""")
    yield db
    db.close()


def _patindex(pattern: str, text: str) -> int:
    """PATINDEX of ``%[set]%``, the one form the files use."""
    wanted = re.fullmatch(r"%\[(.+)\]%", pattern)
    assert wanted, pattern
    return next((at for at, letter in enumerate(str(text), 1) if letter in wanted.group(1)), 0)


def _backup(db, finished: str, *, kind="D", taken_on=HERE, snapshot=0, restored=False, checksums=1) -> int:
    at = db.execute("INSERT INTO backupset (media_set_id, database_name, type, server_name, is_snapshot, backup_start_date, "
                    "backup_finish_date, has_backup_checksums) VALUES (0, 'SALES', ?, ?, ?, ?, ?, ?)",
                    (kind, taken_on, snapshot, finished, finished, checksums)).lastrowid
    db.execute("UPDATE backupset SET media_set_id = ? WHERE backup_set_id = ?", (at, at))
    db.execute("INSERT INTO backupmediafamily VALUES (?, ?)", (at, f"D:\\backup\\{at}.bak"))
    if restored:
        db.execute("INSERT INTO restorehistory VALUES (?)", (at,))
    return at


def _age(db, name: str) -> tuple:
    [row] = db.execute(_sqlite(_text(name))).fetchall()
    return row["metric_value"], row["status"]


@pytest.mark.parametrize("name", AGE)
def test_a_snapshot_of_the_vm_does_not_make_a_database_backed_up(server, name):
    _backup(server, "2026-11-25 12:00:00")
    _backup(server, "2026-12-25 22:01:00", snapshot=1)

    assert _age(server, name) == ("744", "CRITICAL"), "a month without a backup file"


@pytest.mark.parametrize("name", AGE)
def test_a_database_with_snapshots_alone_has_no_backup(server, name):
    _backup(server, "2026-12-25 22:01:00", snapshot=1)

    assert _age(server, name) == (None, "CRITICAL")


@pytest.mark.parametrize("name", AGE)
def test_another_servers_backup_restored_here_is_not_this_databases(server, name):
    _backup(server, "2026-12-26 02:00:00", taken_on=ELSEWHERE, restored=True)

    assert _age(server, name) == (None, "CRITICAL")


@pytest.mark.parametrize("name", AGE)
def test_a_backup_taken_here_still_counts_after_it_was_restored_here(server, name):
    _backup(server, "2026-12-26 02:00:00", restored=True)

    assert _age(server, name) == ("10", "OK")


@pytest.mark.parametrize("name", AGE)
def test_a_backup_from_before_the_machine_was_renamed_still_counts(server, name):
    _backup(server, "2026-12-26 02:00:00", taken_on=OLDNAME)

    assert _age(server, name) == ("10", "OK"), "no RESTORE wrote it: the name alone proves nothing"


def test_the_precheck_of_a_patch_counts_by_the_same_rule(server):
    """2.10.0.46: *every user database has a full backup within 24 h*, said of a database that had snapshots alone."""
    from dbabrain.common import sqlserver_patch

    def last_full():
        said = sqlserver_patch.LAST_FULL_SQL.replace("CONVERT(varchar(19), MAX(b.backup_finish_date), 120)", "MAX(b.backup_finish_date)")
        [row] = server.execute(_sqlite(said)).fetchall()
        return row["name"], row["last_full"]

    _backup(server, "2026-12-26 03:00:00", snapshot=1)
    _backup(server, "2026-12-26 04:00:00", taken_on=ELSEWHERE, restored=True)
    assert last_full() == ("SALES", None)
    _backup(server, "2026-12-20 02:00:00", restored=True)
    assert last_full() == ("SALES", "2026-12-20 02:00:00")


@pytest.mark.parametrize("name", AGE)
def test_no_backup_at_all_is_no_milder_than_an_old_one_and_a_system_database_stays_a_warning(server, name):
    """A user database without any was WARNING, one whose backup was two days old CRITICAL (2.10.0.48)."""
    server.execute("INSERT INTO databases (database_id, name) VALUES (4, 'msdb')")

    rows = {row["metric_item"]: row["status"] for row in server.execute(_sqlite(_text(name)))}

    assert rows == {"SALES": "CRITICAL", "msdb": "WARNING"}


@pytest.mark.parametrize("name", LAST)
def test_the_last_backup_named_is_the_newest_file_taken_here(server, name):
    mine = _backup(server, "2026-12-24 00:00:00")
    _backup(server, "2026-12-25 22:01:00", snapshot=1)
    _backup(server, "2026-12-26 02:00:00", taken_on=ELSEWHERE, restored=True)

    [row] = server.execute(_sqlite(_text(name))).fetchall()

    assert row["metric_item"] == "SALES / FULL" and row["metric_value"] == "60"
    assert f"file=D:\\backup\\{mine}.bak" in row["message"]


def test_the_two_copies_of_each_file_have_one_rule():
    for modern, legacy in (AGE, LAST):
        rules = [re.findall(r"is_snapshot = 0\s+AND (NOT EXISTS \(.*?DATABASE_DEFAULT\))", _text(name), re.S)
                 for name in (modern, legacy)]
        assert rules[0] and rules[0] == rules[1], modern


def _taken_here(db) -> list[int]:
    code = _text("111_sqlserver_backup_chain_identity.sql")
    body = code[code.index("taken_here AS") + len("taken_here AS"):code.index("last_full AS")].strip().rstrip(",")
    return [row["backup_set_id"] for row in db.execute(_sqlite(body.strip()[1:-1]))]


def test_a_full_restored_on_its_own_server_is_still_one_this_server_took(server):
    mine = _backup(server, "2026-12-26 02:00:00", restored=True)
    before_the_rename = _backup(server, "2026-12-01 02:00:00", taken_on=OLDNAME)
    _backup(server, "2026-12-26 03:00:00", taken_on=ELSEWHERE, restored=True)

    assert _taken_here(server) == [mine, before_the_rename]


def test_the_newest_full_asked_for_its_checksums_is_a_file_taken_here(server):
    _backup(server, "2026-12-24 00:00:00", checksums=1)
    _backup(server, "2026-12-25 22:01:00", snapshot=1, checksums=0)
    _backup(server, "2026-12-26 02:00:00", taken_on=ELSEWHERE, restored=True, checksums=0)
    code = _text("122_sqlserver_backup_integrity.sql")
    body = code[code.index("newest_full AS") + len("newest_full AS"):code.index("'no_checksum :: '")]
    body = body[:body.index("INSERT INTO @results")].strip()

    newest = [row for row in server.execute(_sqlite(body[1:-1])) if row["rn"] == 1]

    assert [row["has_backup_checksums"] for row in newest] == [1], "a snapshot never carries checksums"


@pytest.mark.parametrize(("file", "wanted"), [
    ("/var/opt/mssql/log/system_health_0_1.xel", "/var/opt/mssql/log/system_health*.xel"),
    ("C:\\Program Files\\MSSQL\\Log\\system_health_0_1.xel", "C:\\Program Files\\MSSQL\\Log\\system_health*.xel"),
    ("D:\\sql/log/system_health_0_1.xel", "D:\\sql/log/system_health*.xel"),
])
def test_the_deadlock_files_are_looked_for_in_the_sessions_own_folder_on_either_system(server, file, wanted):
    text = _text("015_sqlserver_deadlock_recent.sql")
    [folder] = re.findall(r"DECLARE @folder nvarchar\(4000\) = (LEFT\(.*?);", text)
    assert "VALUES (@folder + N'system_health*.xel')" in text
    expression = folder + " + N'system_health*.xel'"

    asked = "SELECT " + _sqlite(expression).replace(") + 1)", ") + 1)")
    # The one + between numbers is a sum; every other joins text.
    asked = asked.replace(" || 1)", " + 1)").replace("@file", ":file")

    assert server.execute(asked, {"file": file}).fetchone()[0] == wanted
