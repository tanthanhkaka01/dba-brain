"""A scan's reads of the store go over one connection; everything else opens and closes its own, as ever.

For PostgreSQL a connection is a new server process and a login. A pass of the backup workflow with nothing to do
made 166 of them, and passes follow one another all day: on 2026-12-23 the store took 59 new connections a second.
What is handed from one read to the next must be only that - never a transaction left open, an id ``lastval()`` would
answer again, a lock that ends with its session, or a connection that has met an error.
"""

import sys
import threading
import types
from pathlib import Path

import pytest

from dbabrain.db import backend, postgres_store
from dbabrain.lib.config import PostgresStoreConfig, SqliteStoreConfig, StoreConfig


class _Server:
    """What PostgreSQL would see: every connection opened, and what was sent over each."""

    def __init__(self):
        self.opened = []

    def connect(self, *_args, **_kwargs):
        self.opened.append(_Raw(len(self.opened) + 1))
        return self.opened[-1]

    @property
    def open_now(self):
        return [raw.number for raw in self.opened if not raw.closed]


class _Raw:
    def __init__(self, number):
        self.number, self.closed, self.sent, self.dead = number, False, [], False

    def cursor(self):
        return _Cursor(self)

    def commit(self):
        self.sent.append("COMMIT")

    def rollback(self):
        if self.dead:
            raise OSError("the store went away")
        self.sent.append("ROLLBACK")

    def close(self):
        self.closed = True


class _Cursor:
    description = None
    rowcount = 0

    def __init__(self, raw):
        self.raw = raw

    def execute(self, sql, _parameters=()):
        if self.raw.closed:
            raise OSError("this connection is closed")
        if "no_such_table" in sql:
            raise RuntimeError("relation does not exist")
        self.raw.sent.append(sql)

    def executemany(self, sql, _rows):
        self.raw.sent.append(sql)

    def close(self):
        pass


@pytest.fixture()
def server(monkeypatch):
    server = _Server()
    # The driver's place is taken too: what is held here is dbabrain's, and the core install has no driver.
    driver = types.ModuleType("pg8000")
    driver.dbapi = types.ModuleType("pg8000.dbapi")
    monkeypatch.setitem(sys.modules, "pg8000", driver)
    monkeypatch.setitem(sys.modules, "pg8000.dbapi", driver.dbapi)
    monkeypatch.setattr(postgres_store, "connect", server.connect)
    return server


@pytest.fixture()
def store():
    return backend.StoreTarget(StoreConfig(
        backend="postgresql", postgresql=PostgresStoreConfig(host="db.example", database="ops", username="app")))


def _read(store, sql="SELECT 1"):
    with store.connect() as conn:
        conn.execute(sql)
        return conn.raw.number


def test_reads_one_after_another_share_a_connection_that_closes_with_the_stretch(server, store):
    with backend.one_connection():
        assert [_read(store) for _ in range(5)] == [1, 1, 1, 1, 1]
        assert server.open_now == [1]

    assert server.open_now == []
    assert server.opened[0].sent.count("COMMIT") >= 5, "each read is still its own transaction"


def test_outside_a_stretch_every_call_opens_and_closes_its_own(server, store):
    assert [_read(store) for _ in range(3)] == [1, 2, 3]
    assert server.open_now == []


@pytest.mark.parametrize("sql", ["INSERT INTO job_runs (x) VALUES (1)", "UPDATE job_runs SET x = 1",
                                 "CREATE TEMP TABLE probe (x int)", "SET LOCAL lock_timeout = '5s'",
                                 "WITH gone AS (DELETE FROM job_runs RETURNING *) SELECT * FROM gone"])
def test_a_connection_that_did_more_than_read_is_closed_not_handed_on(server, store, sql):
    with backend.one_connection():
        assert _read(store, sql) == 1
        assert server.open_now == []
        assert _read(store) == 2


def test_the_schema_lock_ends_with_its_block(server, store, monkeypatch):
    """The lock lasts as long as its session: handed on, it would stop every other process's start."""
    monkeypatch.setattr(backend, "postgres_store_is_untyped", lambda _conn: False)
    with backend.one_connection():
        with store.connect() as conn:
            backend.acquire_schema_lock(conn)
        assert server.open_now == []


@pytest.mark.parametrize("use", [lambda conn: conn.cursor(), lambda conn: conn.executescript("SELECT 1"),
                                 lambda conn: conn.executemany("SELECT 1", [])])
def test_what_a_connection_was_sent_unseen_is_not_handed_on(server, store, use):
    with backend.one_connection():
        with store.connect() as conn:
            use(conn)
        assert server.open_now == []


def test_a_read_that_failed_leaves_the_next_one_a_new_connection(server, store):
    with backend.one_connection():
        with pytest.raises(RuntimeError):
            _read(store, "SELECT * FROM no_such_table")
        assert server.open_now == []
        assert _read(store) == 2


def test_a_connection_closed_without_a_commit_leaves_no_transaction_to_the_next(server, store):
    with backend.one_connection():
        conn = store.connect()
        conn.execute("SELECT 1")
        conn.close()
        assert server.opened[0].sent[-1] == "ROLLBACK"
        assert _read(store) == 1


def test_a_connection_that_no_longer_answers_is_not_handed_on(server, store):
    with backend.one_connection():
        conn = store.connect()
        conn.execute("SELECT 1")
        server.opened[0].dead = True
        conn.close()
        assert server.opened[0].closed
        assert _read(store) == 2


def test_two_open_at_the_same_time_are_two_connections_and_the_same_two_serve_every_entry(server, store):
    """A read that asks another while its own connection is open - the offload's scan does, once an entry."""
    with backend.one_connection():
        for _entry in range(5):
            with store.connect() as outer, store.connect() as inner:
                assert outer.raw is not inner.raw
        assert server.open_now == [1, 2]
    assert server.open_now == []


def test_another_thread_is_not_in_the_stretch(server, store):
    """One connection used by two threads at once would mix their answers."""
    numbers = []
    with backend.one_connection():
        _read(store)
        thread = threading.Thread(target=lambda: numbers.append(_read(store)))
        thread.start()
        thread.join()
        assert _read(store) == 1
    assert numbers == [2] and server.open_now == []


def test_two_stores_are_never_answered_over_each_others_connection(server, store):
    other = backend.StoreTarget(StoreConfig(
        backend="postgresql", postgresql=PostgresStoreConfig(host="db.example", database="other", username="app")))
    with backend.one_connection():
        assert [_read(store), _read(other), _read(store), _read(other)] == [1, 2, 1, 2]
    assert server.open_now == []


def test_a_stretch_that_ends_in_an_error_closes_its_connection(server, store):
    with pytest.raises(ValueError), backend.one_connection():
        _read(store)
        raise ValueError("an entry that cannot be read")
    assert server.open_now == [] and backend._KEPT.get() is None


def test_a_connection_still_open_when_the_stretch_ends_is_closed_by_its_own_block(server, store):
    with backend.one_connection():
        conn = store.connect()
        conn.execute("SELECT 1")
    conn.close()
    assert server.open_now == []


def test_a_stretch_inside_another_uses_the_same_connection(server, store):
    with backend.one_connection():
        _read(store)
        with backend.one_connection():
            assert _read(store) == 1
        assert _read(store) == 1, "the inner stretch does not close what the outer one still uses"
    assert server.open_now == []


def test_a_sqlite_store_opens_its_file_each_time_as_ever(tmp_path: Path):
    store = backend.StoreTarget(StoreConfig(backend="sqlite", sqlite=SqliteStoreConfig(path=tmp_path / "s.sqlite")))
    with backend.one_connection():
        assert store.connect() is not store.connect()
        assert backend._KEPT.get() == {}
