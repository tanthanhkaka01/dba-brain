"""There is a command that copies the store before an upgrade, and ``init`` says when nobody ran it (2.10.0.33).

A new version moves the store's schema at its first start, and the version before does not read it afterwards. Every
guide said *back up your store first* and no command did: what a person made by hand from the walkthrough left the
SQLite store out. A copy that was never opened is a hope, so the file takes its name only when it has been read back.
"""

import hashlib
import json
import os
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from dbabrain.db import DbaBrainStore, cli, store_backup
from dbabrain.db.backend import StoreTarget
from dbabrain.db.store import SCHEMA_OWNER
from dbabrain.lib.config import PostgresStoreConfig, StoreConfig

SECRET = "made-up-password-for-this-test"


@pytest.fixture
def target(tmp_path):
    path = tmp_path / "store" / "dbabrain.sqlite"
    path.parent.mkdir()
    DbaBrainStore(path).initialize()
    return StoreTarget.for_sqlite(path)


@pytest.fixture
def folder(tmp_path):
    where = tmp_path / "copies"
    where.mkdir()
    return where


def _rows(path, sql):
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def test_a_sqlite_store_in_use_is_copied_whole(target, folder):
    """What was not committed is not in it. A store held by that writer takes no row of the run: said, and the copy stays."""
    writer = sqlite3.connect(target.sqlite_path)
    writer.execute("INSERT INTO job_runs (job_code, level, status, message) VALUES ('kept', 'logging', 'done', 'x')")
    writer.commit()
    writer.execute("INSERT INTO job_runs (job_code, level, status, message) VALUES ('not yet', 'logging', 'done', 'x')")
    try:
        made = store_backup.backup(target, folder=folder)
    finally:
        writer.rollback()
        writer.close()

    copy = Path(made["file"])
    assert [row[0] for row in _rows(copy, "SELECT job_code FROM job_runs")] == ["kept"], "one consistent moment"
    assert made["sha256"] == hashlib.sha256(copy.read_bytes()).hexdigest() and made["bytes"] == copy.stat().st_size
    assert made["tables"] == len(_rows(target.sqlite_path, "SELECT 1 FROM sqlite_master WHERE type = 'table' "
                                                           "AND name NOT LIKE 'sqlite_%'"))
    assert "locked" in made["not_recorded"]


def test_the_run_is_recorded(target, folder):
    made = store_backup.backup(target, folder=folder)

    assert made["not_recorded"] == ""
    (code, status, kept), = _rows(target.sqlite_path, "SELECT job_code, status, metadata_json FROM job_runs "
                                                      "WHERE job_code LIKE 'db.%'")
    assert (code, status) == (store_backup.JOB_CODE, "done") and json.loads(kept)["file"] == made["file"]


@pytest.mark.skipif(os.name == "nt", reason="Windows keeps no mode bits; the folder's own rights decide there")
def test_only_its_owner_may_read_the_copy(target, folder):
    assert stat.S_IMODE(Path(store_backup.backup(target, folder=folder)["file"]).stat().st_mode) == 0o600


def test_a_folder_that_is_not_there_and_an_empty_store_are_refused(target, tmp_path, folder):
    with pytest.raises(store_backup.StoreBackupError, match="is no folder.*Nothing was written"):
        store_backup.backup(target, folder=tmp_path / "no such")
    with pytest.raises(store_backup.StoreBackupError, match="the store is empty"):
        store_backup.backup(StoreTarget.for_sqlite(tmp_path / "none.sqlite"), folder=folder)

    assert list(folder.iterdir()) == [] and not (tmp_path / "none.sqlite").exists()


def test_a_disk_without_the_room_is_refused_before_a_byte(target, folder, monkeypatch):
    monkeypatch.setattr(store_backup.shutil, "disk_usage", lambda _p: SimpleNamespace(free=10))

    with pytest.raises(store_backup.StoreBackupError, match="MB free and the store is"):
        store_backup.backup(target, folder=folder)

    assert list(folder.iterdir()) == []


def test_a_copy_that_is_cut_leaves_no_file_that_looks_whole(target, folder, monkeypatch):
    monkeypatch.setattr(store_backup, "_copy_sqlite", lambda *_a: (_ for _ in ()).throw(KeyboardInterrupt()))

    with pytest.raises(KeyboardInterrupt):
        store_backup.backup(target, folder=folder)

    assert list(folder.iterdir()) == []
    assert _rows(target.sqlite_path, "SELECT count(*) FROM job_runs WHERE job_code LIKE 'db.%'") == [(0,)]


# --------------------------------------------------------------------------- #
# PostgreSQL: PostgreSQL's own program, stood in for by a script
# --------------------------------------------------------------------------- #
class _Rows:
    def __init__(self, *rows):
        self.rows = list(rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class _Server:
    """What the command asks a PostgreSQL store, answered; the run it records is kept."""

    def __init__(self, major=18, tables=2):
        self.major, self.tables, self.recorded = major, tables, []

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False

    def execute(self, sql, values=()):
        if "server_version_num" in sql:
            return _Rows({"v": str(self.major * 10000 + 7)})
        if "pg_class" in sql:
            return _Rows({"n": self.tables})
        if "FROM schema_meta" in sql:
            return _Rows({"schema_name": "MetricStore", "schema_version": 7})
        if sql.startswith("INSERT INTO job_runs"):
            self.recorded.append(values)
        return _Rows({"n": 1})

    def commit(self):
        pass


@pytest.fixture
def postgres(monkeypatch):
    server = _Server()
    declared = PostgresStoreConfig(host="192.0.2.10", port=5433, database="labstore", schema="dbabrain",
                                   username="keeper", sslmode="require")
    target = StoreTarget(StoreConfig(backend="postgresql", postgresql=declared), password=SECRET)
    monkeypatch.setattr(StoreTarget, "connect", lambda _self: server)
    monkeypatch.setattr(store_backup.shutil, "which", lambda name: f"/usr/lib/postgresql/18/bin/{Path(name).name}")
    return SimpleNamespace(target=target, server=server)


def _client(calls, *, version="pg_dump (PostgreSQL) 18.1", code=0, held=2):
    def run(argv, *, env, out):
        calls.append((argv, env))
        if argv[1:] == ["--version"]:
            return subprocess.CompletedProcess(argv, 0, version, "")
        if "--list" in argv:
            entries = "".join(f"41{n}; 0 1638{n} TABLE DATA dbabrain t{n} keeper\n" for n in range(held))
            return subprocess.CompletedProcess(argv, 0, "; Archive created\n" + entries, "")
        out.write_bytes(b"PGDMP")
        return subprocess.CompletedProcess(argv, code, "", "server closed the connection" if code else "")
    return run


def test_a_postgresql_store_is_dumped_by_pg_dump_and_read_back(postgres, folder):
    calls = []
    made = store_backup.backup(postgres.target, folder=folder, run=_client(calls))

    dump, env = calls[1]
    assert dump[0].endswith("pg_dump") and calls[2][0][0].endswith("pg_restore")
    assert {"--schema", "dbabrain", "--port", "5433", "--no-password"} <= set(dump)
    assert SECRET not in " ".join(dump) and (env["PGPASSWORD"], env["PGSSLMODE"]) == (SECRET, "require")
    assert "PGPASSWORD" not in calls[2][1] or calls[2][1]["PGPASSWORD"] != SECRET, "the reader needs no password"
    assert made["tables"] == 2 and Path(made["file"]).read_bytes() == b"PGDMP" and len(postgres.server.recorded) == 1
    assert SECRET not in json.dumps(made) and SECRET not in str(postgres.server.recorded)


@pytest.mark.parametrize("client, why", [
    ({"version": "pg_dump (PostgreSQL) 16.10"}, "is of PostgreSQL 16 and the store's server is 18"),
    ({"code": 1}, "pg_dump ended with 1: server closed the connection"),
    ({"held": 1}, "holds the rows of 1 tables, and the store had 2")])
def test_a_dump_that_is_not_whole_leaves_no_file_and_no_run(postgres, folder, client, why):
    with pytest.raises(store_backup.StoreBackupError, match=why):
        store_backup.backup(postgres.target, folder=folder, run=_client([], **client))

    assert list(folder.iterdir()) == [] and postgres.server.recorded == []


def test_without_pg_dump_the_command_for_another_machine_is_said_without_the_password(postgres, folder, monkeypatch):
    monkeypatch.setattr(store_backup.shutil, "which", lambda _n: None)

    with pytest.raises(store_backup.StoreBackupError) as said:
        store_backup.backup(postgres.target, folder=folder)

    assert "pg_dump --host 192.0.2.10 --port 5433 --username keeper --dbname labstore --schema dbabrain" in str(said.value)
    assert "PostgreSQL 18's client" in str(said.value) and SECRET not in str(said.value)


def test_a_dump_that_is_interrupted_does_not_run_on(tmp_path):
    """Ctrl-C at the command: the program it started ends with it."""
    from dbabrain.lib.process_liveness import is_pid_alive

    pid_file = tmp_path / "pid"
    slow = f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(60)"
    started = {}
    real = subprocess.Popen

    class Interrupted(real):
        def communicate(self, *a, **k):
            if "asked" not in started and pid_file.parent.exists():
                started["asked"] = True
                while not (pid_file.exists() and pid_file.read_text()):
                    pass
                raise KeyboardInterrupt
            return super().communicate(*a, **k)

    store_backup.subprocess.Popen, kept = Interrupted, store_backup.subprocess.Popen
    try:
        with pytest.raises(KeyboardInterrupt):
            store_backup._run([sys.executable, "-c", slow], env=dict(os.environ), out=None)
    finally:
        store_backup.subprocess.Popen = kept

    assert not is_pid_alive(int(pid_file.read_text()))


# --------------------------------------------------------------------------- #
# What init says
# --------------------------------------------------------------------------- #
def _older(target):
    """The store as an older version left it."""
    conn = sqlite3.connect(target.sqlite_path)
    conn.execute("UPDATE schema_meta SET schema_version = schema_version - 1 WHERE schema_name = ?", (SCHEMA_OWNER,))
    conn.commit()
    conn.close()


def test_init_says_that_it_moves_a_schema_nobody_copied(target):
    code = store_backup.schema_versions(target)
    assert store_backup.before_a_move(target, code) == "", "nothing moves: nothing is said"

    _older(target)
    said = store_backup.before_a_move(target, code)

    version = code[SCHEMA_OWNER]
    assert f"{SCHEMA_OWNER} {version - 1} -> {version}" in said and "No copy of the store as it is now is on record" in said


def test_init_names_the_copy_of_the_store_as_it_is_and_no_other(target, folder, monkeypatch):
    code = store_backup.schema_versions(target)
    store_backup.backup(target, folder=folder)      # of the schema this code has: no way back for the older one
    _older(target)
    assert "No copy of the store as it is now" in store_backup.before_a_move(target, code)

    monkeypatch.setattr(store_backup, "utc_now_text", lambda: "2027-01-01T00:00:00Z")   # a second copy, another name
    made = store_backup.backup(target, folder=folder)
    said = store_backup.before_a_move(target, code)
    assert "The copy to go back to" in said and made["file"] in said


def test_a_new_store_is_no_move(tmp_path):
    assert store_backup.before_a_move(StoreTarget.for_sqlite(tmp_path / "new.sqlite"), {"DbaBrainStore": 9}) == ""
    assert not (tmp_path / "new.sqlite").exists(), "asking made no file"


def test_the_command_answers_json_and_never_builds_a_schema(target, folder, monkeypatch, capsys):
    _older(target)
    before = store_backup.schema_versions(target)
    monkeypatch.setattr(cli, "_active_target", lambda _args: (None, target))

    assert cli.main(["backup-store", "--folder", str(folder)]) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["success"] is True and Path(answer["data"]["file"]).is_file()
    assert store_backup.schema_versions(target) == before, "the copy is taken against the move, and must not make it"

    said = store_backup.before_a_move(target, {**before, SCHEMA_OWNER: before[SCHEMA_OWNER] + 1})
    assert answer["data"]["file"] in said and "No copy" not in said

    assert cli.main(["backup-store", "--folder", str(folder / "none")]) != 0
    assert json.loads(capsys.readouterr().out)["success"] is False
