"""Four SQL Server cards were red, or named nothing, for what their collector had not read (2.7.0.74).

Held against the servers on 2026-12-23, card by card, these were wrong: a database's backups *on the drive of its data*,
CRITICAL, while the same collection listed another copy of them taken by backup software; an AUTO_CLOSE database CRITICAL
for the second it takes to open; a Linux volume with no name, printed as ``__collector__``; and *raised by the engine* over
257 low-memory events none of which the engine had raised.

Each statement here is the shipped file's own, run on made-up catalog views: SQLite answers it after the few spellings
T-SQL has of its own are changed (:func:`_sqlite`). What only an instance can show - that SQL Server compiles the file, from
2008 R2 on - was read with Microsoft's parser when it was written and is not proven here.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SQL = ROOT / "dbabrain" / "metrics" / "collectors" / "sqlserver"


def _sqlite(sql: str) -> str:
    """A T-SQL batch in SQLite's words: functions, table variables, string concatenation."""
    sql = re.sub(r"--[^\n]*", "", sql)
    for pattern, said in (
            (r"SET NOCOUNT ON;", ""), (r"DECLARE @\w+ int = \d+;", ""), (r"\s+COLLATE DATABASE_DEFAULT", ""),
            (r"\bN'", "'"), (r"\bLEFT\(", "t_left("), (r"\bLEN\(", "length("), (r"\bISNULL\(", "ifnull("),
            (r"\bCONCAT\(", "t_concat("), (r"\bmsdb\.dbo\.", ""), (r"\bsys\.(?=\w)", ""),
            (r"DATEADD\(DAY, -@recent_days, GETDATE\(\)\)", "'2026-12-20'"),
            (r"CROSS APPLY dm_os_volume_stats\(mf\.database_id, mf\.file_id\) AS v",
             "JOIN dm_os_volume_stats AS v ON v.database_id = mf.database_id AND v.file_id = mf.file_id"),
            (r"DECLARE @(\w+) TABLE", r"CREATE TEMP TABLE \1"), (r"@(files|read)\b", r"\1")):
        sql = re.sub(pattern, said, sql, flags=re.S)
    return re.sub(r"(?<=\S)\s+\+\s+(?=\S)", " || ", sql)


#: ``DB_NAME()``'s answers for the instance a test runs a batch on.
NAMES: dict[int, str] = {}


def _server() -> sqlite3.Connection:
    """An instance with the catalog views the files read, empty."""
    server = sqlite3.connect(":memory:")
    server.row_factory = sqlite3.Row
    server.create_function("t_left", 2, lambda text, size: None if text is None else str(text)[:max(int(size), 0)])
    server.create_function("t_concat", -1, lambda *parts: "".join("" if part is None else str(part) for part in parts))
    server.create_function("REVERSE", 1, lambda text: None if text is None else str(text)[::-1])
    server.create_function("PATINDEX", 2, lambda _pattern, text: next(
        (at for at, letter in enumerate(str(text), 1) if letter in "/\\"), 0))
    server.create_function("SERVERPROPERTY", 1, lambda name: {"ServerName": "HERE"}[name])
    # A connection cannot run a statement inside its own function: the names are read before each batch (:func:`_rows`).
    server.create_function("DB_NAME", 1, lambda number: NAMES.get(number))
    server.executescript("""
        CREATE TABLE databases (database_id, name, state_desc, is_auto_close_on, is_read_only DEFAULT 0, user_access_desc
          DEFAULT 'MULTI_USER', compatibility_level DEFAULT 150, collation_name DEFAULT 'Latin1', is_auto_shrink_on DEFAULT 0,
          is_broker_enabled DEFAULT 0, service_broker_guid DEFAULT 'g', recovery_model_desc DEFAULT 'SIMPLE',
          log_reuse_wait_desc DEFAULT 'NOTHING');
        CREATE TABLE master_files (database_id, file_id, type_desc, physical_name);
        CREATE TABLE dm_os_volume_stats (database_id, file_id, volume_mount_point, available_bytes, total_bytes);
        CREATE TABLE backupset (backup_set_id INTEGER PRIMARY KEY, media_set_id, database_name, type,
          backup_finish_date DEFAULT '2026-12-22', server_name DEFAULT 'HERE');
        CREATE TABLE restorehistory (backup_set_id);
        CREATE TABLE backupmediafamily (media_set_id, device_type, physical_device_name);""")
    return server


def _rows(server: sqlite3.Connection, sql: str) -> dict[str, dict]:
    """What the batch answers, by item."""
    NAMES.clear()
    NAMES.update((row[0], row[1]) for row in server.execute("SELECT database_id, name FROM databases"))
    *before, answer = [part for part in _sqlite(sql).split(";") if part.strip()]
    for statement in before:
        server.execute(statement)
    return {row["metric_item"]: dict(row) for row in server.execute(answer)}


# --------------------------------------------------------------------------------------------- a) where the copies are

SOFTWARE = "{12AB7143-0000-4000-8000-000000000001}7"


def _placed(*copies: tuple, data: str = "C:\\DATA\\AMS.mdf") -> dict:
    """The graded row of AMS, whose files are at ``data``, for ``(kind, device type, device)`` backups."""
    server = _server()
    server.execute("INSERT INTO databases (database_id, name) VALUES (5, 'AMS')")
    server.execute("INSERT INTO master_files VALUES (5, 1, 'ROWS', ?)", (data,))
    for at, (kind, device, name) in enumerate(copies):
        server.execute("INSERT INTO backupset (media_set_id, database_name, type) VALUES (?, 'AMS', ?)", (at, kind))
        server.execute("INSERT INTO backupmediafamily VALUES (?, ?, ?)", (at, device, name))
    return _rows(server, (SQL / "055_sqlserver_file_placement.sql").read_text(encoding="utf-8")).get("PLACEMENT | AMS", {})


BESIDE = ("D", 2, "C:\\Backups\\AMS_backup_20261222_235512.bak")


def test_a_database_whose_every_copy_lies_on_the_drive_of_its_data_is_critical():
    row = _placed(BESIDE, ("D", 2, "c:\\Backups\\AMS_again.bak"), ("L", 2, "C:\\Backups\\AMS.trn"))
    assert (row["status"], row["metric_value"]) == ("CRITICAL", "same drive")
    assert "kept=on the drive of the data only" in row["message"] and "example=" in row["message"]


def test_a_copy_only_backup_software_took_beside_the_one_on_the_data_s_drive_is_a_warning_that_does_not_guess_where():
    """The case that failed: eight databases of one server CRITICAL, this second copy in the same collection."""
    row = _placed(BESIDE, ("D", 7, SOFTWARE))
    assert (row["status"], row["metric_value"]) == ("WARNING", "not read")
    assert "where that copy is kept is not read" in row["message"] and f"device={SOFTWARE}" in row["message"]
    assert "off_host=0" in row["message"] and "off the host" not in row["message"]
    assert f"example={BESIDE[2]}" in row["message"], "the copy whose place is known stays named"


def test_a_virtual_device_is_not_read_as_a_path_whatever_it_is_called():
    row = _placed(BESIDE, ("D", 7, "\\\\backup-server\\job-14"))
    assert (row["status"], row["metric_value"]) == ("WARNING", "not read")


@pytest.mark.parametrize("copy", ["\\\\nas\\sql\\AMS.bak", "https://acct.blob.core.windows.net/sql/AMS.bak", "s3://bucket/AMS.bak"])
def test_a_copy_off_the_host_beside_the_one_on_the_data_s_drive_is_ok_and_named(copy):
    row = _placed(BESIDE, ("D", 9 if "://" in copy else 2, copy))
    assert (row["status"], row["metric_value"]) == ("OK", "off host")
    assert "kept=off the host" in row["message"] and f"example={copy}" in row["message"]


def test_a_copy_on_another_drive_of_the_host_is_no_longer_critical_and_still_a_warning():
    """A failed disk is survived, ransomware is not: same host is WARNING (R-1 of the plan of 2026-10-30, the operator: yes)."""
    row = _placed(BESIDE, ("D", 2, "E:\\Backups\\AMS.bak"))
    assert (row["status"], row["metric_value"]) == ("WARNING", "same host")
    assert "kept=on another drive of the host" in row["message"] and "example=E:\\Backups\\AMS.bak" in row["message"]


def test_a_log_backup_elsewhere_is_no_copy_of_a_full_that_lies_beside_the_data():
    """The false green the best copy would make if the kinds were counted together."""
    for elsewhere in ("E:\\LOG\\AMS.trn", "\\\\nas\\sql\\AMS.trn"):
        row = _placed(BESIDE, ("L", 2, elsewhere))
        assert (row["status"], row["metric_value"]) == ("CRITICAL", "same drive"), elsewhere
        assert "judged_on=FULL" in row["message"]


@pytest.mark.parametrize(("taken_on", "status"), [("ELSEWHERE", "WARNING"), ("HERE", "CRITICAL")])
def test_a_backup_another_server_took_is_no_copy_of_this_servers_database(taken_on, status):
    """Restored here, its row says where the file lay for the restore. One taken here and restored here still counts."""
    server = _server()
    server.execute("INSERT INTO databases (database_id, name) VALUES (5, 'AMS')")
    server.execute("INSERT INTO master_files VALUES (5, 1, 'ROWS', 'C:\\DATA\\AMS.mdf')")
    server.execute("INSERT INTO backupset (backup_set_id, media_set_id, database_name, type) VALUES (1, 1, 'AMS', 'D')")
    server.execute("INSERT INTO backupmediafamily VALUES (1, 2, 'E:\\Backups\\AMS.bak')")
    server.execute("INSERT INTO backupset (backup_set_id, media_set_id, database_name, type, server_name) "
                   "VALUES (2, 2, 'AMS', 'I', ?)", (taken_on,))
    server.execute("INSERT INTO backupmediafamily VALUES (2, 2, 'C:\\Restore\\AMS.bak')")
    server.execute("INSERT INTO restorehistory VALUES (2)")

    rows = _rows(server, (SQL / "055_sqlserver_file_placement.sql").read_text(encoding="utf-8"))

    assert rows["PLACEMENT | AMS"]["status"] == status


def test_a_backup_to_nul_is_a_copy_of_nothing():
    row = _placed(BESIDE, ("D", 2, "NUL"), ("L", 2, "nul"))
    assert (row["status"], row["metric_value"]) == ("CRITICAL", "same drive")


def test_a_database_only_backup_software_backs_up_is_not_graded_by_a_place_nobody_read():
    assert _placed(("D", 7, SOFTWARE), ("L", 7, SOFTWARE)) == {}


def test_a_linux_path_is_still_a_warning_that_says_no_mount_point_was_compared():
    row = _placed(("D", 2, "/var/opt/mssql/backup/AMS.bak"), data="/var/opt/mssql/data/AMS.mdf")
    assert (row["status"], row["metric_value"]) == ("WARNING", "same host") and "mount_points_compared=0" in row["message"]


# --------------------------------------------------------------------------------------------- b) an opening database

LOG_REUSE = ("018_sqlserver_log_reuse_wait.sql", "legacy_2008r2/018_sqlserver_log_reuse_wait.sql")
STATUS = ("002_sqlserver_database_status.sql", "legacy_2008r2/002_sqlserver_database_status.sql")


#: ``DATABASE_STATUS`` waits before it reads when a database may be opening: the question it asks first, and how long.
WAITS = re.compile(r"IF EXISTS \((SELECT 1 FROM sys\.databases WHERE .*?)\)\s+WAITFOR DELAY '00:00:(\d\d)';", re.S)


def _state(name: str, state: str, auto_close: int, *, then: str | None = None) -> dict:
    """The row either metric writes of one database in ``state`` - ``then``: what it is once the file has waited."""
    server = _server()
    server.execute("INSERT INTO databases (database_id, name, state_desc, is_auto_close_on, collation_name) VALUES (7, 'ARDB', ?, ?, ?)",
                   (state, auto_close, "Latin1" if state == "ONLINE" else None))
    sql = (SQL / name).read_text(encoding="utf-8")
    if name in STATUS:
        wait = WAITS.search(sql)
        assert wait and wait.start() < sql.index("INSERT INTO @status"), "it waits before it reads"
        if server.execute(_sqlite(wait.group(1))).fetchone() and then:
            server.execute("UPDATE databases SET state_desc = ?, collation_name = 'Latin1'", (then,))
        # Its first statement: a row a database. The Agent's row is another rule, held by its own tests.
        start = sql.index("SELECT\n    d.name", sql.index("INSERT INTO @status"))
        sql = sql[start:sql.index("ORDER BY d.database_id;")]
    return _rows(server, sql.rstrip().rstrip(";"))["ARDB"]


@pytest.mark.parametrize("name", STATUS)
def test_an_auto_close_database_caught_while_it_opens_is_read_again_and_is_what_it_is_then(name):
    """The case that failed: 37 readings of one test database CRITICAL in six days, each gone at the next."""
    row = _state(name, "RECOVERING", 1, then="ONLINE")
    assert (row["status"], row["metric_value"]) == ("OK", "ONLINE")


@pytest.mark.parametrize("name", STATUS)
def test_an_auto_close_database_that_goes_on_recovering_is_down(name):
    """A production ERP database has the setting on: seven minutes of recovery are an outage, never a remark."""
    row = _state(name, "RECOVERING", 1)
    assert row["status"] == "CRITICAL"
    assert "state=RECOVERING" in row["message"] and "still recovering when read again after 10 s" in row["message"]


@pytest.mark.parametrize("name", STATUS)
@pytest.mark.parametrize(("state", "auto_close"), [("ONLINE", 1), ("RECOVERING", 0), ("SUSPECT", 1), ("OFFLINE", 1)])
def test_nothing_else_makes_the_collection_wait(name, state, auto_close):
    assert _state(name, state, auto_close, then="CHANGED")["metric_value"] == state


@pytest.mark.parametrize("name", LOG_REUSE)
def test_the_log_s_wait_reason_leaves_an_opening_database_to_database_status(name):
    row = _state(name, "RECOVERING", 1)
    assert row["status"] == "LOGGING"
    assert "state=RECOVERING" in row["message"] and "note=AUTO_CLOSE is on" in row["message"]


@pytest.mark.parametrize("name", [*LOG_REUSE, *STATUS])
@pytest.mark.parametrize(("state", "auto_close"), [
    ("RECOVERING", 0), ("RECOVERY_PENDING", 1), ("SUSPECT", 1), ("OFFLINE", 1), ("RESTORING", 1), ("EMERGENCY", 1)])
def test_every_other_state_is_critical_as_before(name, state, auto_close):
    row = _state(name, state, auto_close)
    assert row["status"] == "CRITICAL"
    assert row["message"] and f"state={state}" in row["message"] and "note=" not in row["message"], (
        "a database that is not open has no collation, and the message of 2008 R2 was empty for it")


@pytest.mark.parametrize("name", [*LOG_REUSE, *STATUS])
def test_an_open_database_with_auto_close_is_ok(name):
    row = _state(name, "ONLINE", 1)
    assert row["status"] == "OK" and "note=" not in row["message"]


# --------------------------------------------------------------------------------------------- c) a volume with no name

GB = 1024 ** 3


def _volumes(*files: tuple) -> sqlite3.Connection:
    """An instance whose files are ``(path, volume's name, free GB, total GB)``."""
    server = _server()
    for at, (path, volume, free, total) in enumerate(files, 1):
        server.execute("INSERT INTO databases (database_id, name) VALUES (?, ?)", (at + 4, f"DB{at}"))
        server.execute("INSERT INTO master_files VALUES (?, 1, 'ROWS', ?)", (at + 4, path))
        server.execute("INSERT INTO dm_os_volume_stats VALUES (?, 1, ?, ?, ?)", (at + 4, volume, int(free * GB), int(total * GB)))
    return server


def _free(*files: tuple) -> dict[str, dict]:
    return _rows(_volumes(*files), (SQL / "013_sqlserver_disk_free_space.sql").read_text(encoding="utf-8"))


def test_a_volume_sql_server_cannot_name_is_named_by_the_folder_of_its_files():
    """The case that failed: item empty, ``drive=, free_gb=83.06``, and the page printed ``__collector__``."""
    [(item, row)] = _free(("/var/opt/mssql/data/PAYDB.mdf", None, 83, 1004), ("/var/opt/mssql/data/PAYDB_log.ldf", None, 83, 1004)).items()
    assert (item, row["status"]) == ("/var/opt/mssql/data", "WARNING")
    assert "drive=/var/opt/mssql/data, " in row["message"] and "named_by=folder" in row["message"]


def test_two_volumes_without_a_name_are_two_rows_and_not_one_mixed_of_both():
    rows = _free(("/data/a.mdf", None, 400, 1000), ("/log/a.ldf", None, 20, 500), ("/data2/b.mdf", None, 30, 1000))
    assert {item: row["status"] for item, row in rows.items()} == {"/data": "OK", "/log": "CRITICAL", "/data2": "CRITICAL"}
    assert set(_free(("/a/x.mdf", None, 60, 500), ("/b/y.mdf", None, 60, 1000))) == {"/a", "/b"}, "as much free, of two sizes"


def test_two_folders_of_one_volume_are_one_row_though_a_file_grew_between_the_two_reads():
    rows = _free(("/var/opt/mssql/data/a.mdf", None, 83.0, 1004), ("/var/opt/mssql/log/a.ldf", None, 82.5, 1004))
    [(item, row)] = rows.items()
    assert item == "/var/opt/mssql/data" and "free_gb=82.5," in row["message"], "one volume, at the smaller of the two readings"


def test_a_volume_with_a_name_reads_as_it_did():
    rows = _free(("E:\\DATA\\a.mdf", "E:\\", 400, 1000), ("E:\\LOG\\a.ldf", "E:\\", 400, 1000), ("F:\\x\\b.mdf", "F:\\", 40, 1000))
    assert {item: row["status"] for item, row in rows.items()} == {"E:\\": "OK", "F:\\": "CRITICAL"}
    assert all("named_by" not in row["message"] for row in rows.values())


def test_no_volume_read_is_still_said_as_one_that_was_not():
    [(item, row)] = _free().items()
    assert (item, row["status"]) == ("disk", "WARNING") and "Check permission" in row["message"]


def test_the_days_to_full_of_a_volume_without_a_name_have_a_volume_to_join():
    """The same NULL: it joined nothing, so the metric answered no row at all and read as a check that failed."""
    sql = (SQL / "121_sqlserver_days_to_full.sql").read_text(encoding="utf-8")
    part = sql[sql.index("DECLARE @read TABLE"):sql.index(";WITH db_total AS")]
    server = _volumes(("/data/a.mdf", None, 400, 1000), ("/log/b.mdf", None, 20, 500), ("E:\\c.mdf", "E:\\", 9, 90))
    server.execute("ALTER TABLE master_files ADD COLUMN type DEFAULT 0")
    server.execute("ALTER TABLE master_files ADD COLUMN size DEFAULT 1000")
    _rows(server, part + "SELECT 'x' AS metric_item;")
    assert [row[0] for row in server.execute("SELECT volume FROM files ORDER BY volume")] == ["/data", "/log", "E:\\"]
    assert "JOIN share AS s ON s.volume = v.volume" in sql


# --------------------------------------------------------------------------------------------- f) who raised the memory signal

MEMORY = SQL / "119_sqlserver_memory_pressure_history.sql"
LOW = "RESOURCE_MEMPHYSICAL_LOW"


def _memory(*records: tuple, total_pct: float | None) -> tuple[str, str, dict]:
    """``(status, graded_on, the counts)`` of ``(process, system, pool)`` indicators, by the file's own statements."""
    sql = re.sub(r"--[^\n]*", "", MEMORY.read_text(encoding="utf-8"))
    counts = sql[sql.index("SELECT @low = COUNT(*)"):sql.index("DECLARE @total_kb")]
    grade = sql[sql.index("SELECT @low_status = CASE"):sql.index("SELECT\n    CAST('low_memory_notifications'")]
    server = _server()
    server.execute("CREATE TABLE records (at_, notification, process_ind, system_ind, pool_ind)")
    server.executemany("INSERT INTO records VALUES (1, ?, ?, ?, ?)", [(LOW, *indicators) for indicators in records])

    def answer(text: str, named: dict) -> list:
        text = re.sub(r"(SELECT|,)\s*@\w+ = ", r"\1 ", _sqlite(text.replace("@records", "records"))).rstrip().rstrip(";")
        return list(server.execute(re.sub(r"@(\w+)", r":\1", text), named).fetchone())

    low, system, process, pool, _last = answer(counts, {"since": 0})
    found = {"low": low, "low_system": system, "low_process": process, "low_pool": pool}
    status, graded_on = answer(grade, {**found, "total_pct": total_pct, "engine_at_target_pct": 95})
    return status, graded_on, found


def test_events_only_a_pool_raised_are_counted_as_the_pool_s_and_never_as_the_engine_s():
    """The case that failed: *raised by the engine at its target* over raised_by_os=0, raised_by_engine=0, 257 events."""
    status, graded_on, found = _memory(*[(0, 0, 2)] * 257, total_pct=100)
    assert (found["low_system"], found["low_process"], found["low_pool"]) == (0, 0, 257)
    assert "a resource pool" in graded_on and "engine" not in graded_on
    assert status == "WARNING", "no source says what a pool's signal alone is worth: the level is what it was"
    status, graded_on, _found = _memory((0, 0, 2), total_pct=54)
    assert status == "LOGGING" and "below its target" in graded_on


@pytest.mark.parametrize(("indicators", "total", "status", "said"), [
    ((0, 2, 0), 50, "WARNING", "raised by the OS"), ((2, 2, 2), 100, "WARNING", "raised by the OS"),
    ((2, 0, 2), 100, "WARNING", "raised by the engine at its target"), ((2, 0, 0), 57, "LOGGING", "raised by the engine below"),
    ((4, 0, None), 100, "WARNING", "raised by the engine at its target")])
def test_what_the_os_and_the_engine_raise_is_graded_as_it_was(indicators, total, status, said):
    found_status, graded_on, _found = _memory(indicators, total_pct=total)
    assert found_status == status and said in graded_on


def test_an_indicator_that_says_memory_is_high_raised_no_low_memory():
    """Bit 1 is IDX_MEMPHYSICAL_HIGH (Microsoft, 2009): with it alone the OS said the opposite of short."""
    status, graded_on, found = _memory((2, 1, 0), total_pct=60)
    assert (found["low_system"], found["low_process"]) == (0, 1) and status == "LOGGING" and "the OS" not in graded_on


def test_an_event_no_indicator_explains_says_so():
    status, graded_on, _found = _memory((0, 0, None), total_pct=100)
    assert status == "WARNING" and graded_on.startswith("no indicator says who raised it")


def test_the_pool_s_indicator_is_read_and_its_count_is_in_the_row():
    sql = MEMORY.read_text(encoding="utf-8")
    assert "(./Record/ResourceMonitor/IndicatorsPool)[1]" in sql and "', raised_by_pool=' + " in sql


def test_an_estate_s_own_copy_of_the_file_says_what_the_shipped_one_says():
    """``assets/metrics`` wins over the shipped file: a copy left behind would keep the old answer for good."""
    own = ROOT / "assets" / "metrics" / "sqlserver" / MEMORY.name
    if not own.is_file():
        pytest.skip("this tree has no copy of its own")
    assert own.read_text(encoding="utf-8") == MEMORY.read_text(encoding="utf-8")
