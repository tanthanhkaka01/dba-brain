"""The console's health ask keeps one store connection - and reads the lease at every ask all the same.

The proxy in front of two nodes asks each console "does your node schedule?" every few seconds, for as
long as the node runs (2.7.0.20). Each ask read the lease on a new store connection, and on the first
run of two real containers that connection was the whole cost: 91 ms of CPU to PostgreSQL - the
password proof, computed in Python - for a read of one millisecond. At an ask every two seconds, a
twentieth of a processor on each node, for one word.

So the reader the console is wired to (``LeaseWatch``) keeps its connection. What must not change with
that is held here:

- **the answer is still read at every ask** - nothing is remembered between two asks but the
  connection: a lease that moved or ended is seen at the next one;
- **every statement on the kept connection commits where it ends** - the store's clock is its
  transaction's, and on a connection left inside one a lease would never be seen to end;
- **a kept connection that broke is replaced at that same ask**, and a store that does not answer at
  all is raised to the console, which says it does not know - never an answer from before;
- **no ask waits behind another** - one that finds the kept connection in use asks on its own, so a
  store that has stopped answering holds a few threads, not every ask since it stopped;
- **the kept connection waits for an answer only as long as a connection may take** - a store that
  froze without closing anything (every other connection waits for ever once open) would hold it, and
  the thread on it, until the console was restarted;
- a SQLite store keeps nothing: its connection belongs to the thread that opened it.

The store here is a stand-in with the four things the reader uses of a PostgreSQL store, counting its
connections; that the real driver's clock moves on a kept connection was read on PostgreSQL itself
(plan ``audits/20261221_plan_two_nodes_rolling_upgrade.md`` section 11).
"""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from dbabrain.db import DbaBrainStore, scheduler_commands
from dbabrain.lib import scheduler_lease as rule

SETTINGS = rule.LeaseSettings(lease_seconds=60, renew_seconds=10, handover_wait_seconds=1800,
                              service_leave_seconds=120)


class _Socket:
    def __init__(self):
        self.timeout = None     # as postgres_store.connect leaves it: wait for ever

    def settimeout(self, seconds):
        self.timeout = seconds


class _Connection:
    def __init__(self, store):
        self.store, self.closed, self.statements = store, False, 0
        # As the PostgreSQL wrapper holds its driver's connection, and the driver its socket.
        self.raw = SimpleNamespace(autocommit=False, _usock=_Socket())

    def close(self):
        self.closed = True


class _PostgresLikeStore:
    """What ``LeaseWatch`` uses of a store: the lease read every caller has, the same read on a given
    connection, and ``connect``. The test moves ``lease`` and ``now``, and breaks things."""

    target = SimpleNamespace(is_sqlite=False, store=SimpleNamespace(
        postgresql=SimpleNamespace(connect_timeout_seconds=7)))

    def __init__(self):
        self.lease = {"holder_node": "node-a", "expires_at": "2026-12-22T03:01:00Z"}
        self.now = "2026-12-22T03:00:00Z"
        self.connections: list[_Connection] = []
        self.own_reads = 0          # reads that opened a connection of their own (scheduler_lease_read)
        self.down = False           # the store does not answer at all
        self.break_kept = False     # the next statement on a kept connection fails, once

    def _row(self):
        return {**self.lease, "store_now": self.now}

    def scheduler_lease_read(self):
        if self.down:
            raise ConnectionError("could not connect to the store")
        self.own_reads += 1
        return self._row()

    def scheduler_lease_row(self, conn):
        if conn.closed:
            raise AssertionError("a closed connection was used")
        if self.down or self.break_kept:
            self.break_kept = False
            raise ConnectionError("the connection was closed by the server")
        conn.statements += 1
        return self._row()

    def connect(self):
        if self.down:
            raise ConnectionError("could not connect to the store")
        self.connections.append(_Connection(self))
        return self.connections[-1]


@pytest.fixture
def config(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    (runtime / "node_identity").write_text("node-a\n", encoding="utf-8")
    return SimpleNamespace(runtime_dir=runtime, store=SimpleNamespace(scheduler_lease=SETTINGS))


# --------------------------------------------------------------------------- #
# happens
# --------------------------------------------------------------------------- #
def test_a_hundred_asks_open_one_connection_that_is_kept(config):
    store = _PostgresLikeStore()
    watch = scheduler_commands.LeaseWatch(store, config)

    answers = [watch.schedules_here() for _ in range(100)]

    assert answers == [True] * 100
    assert len(store.connections) == 1 and store.own_reads == 1, "the first ask's read, then the kept connection"
    assert store.connections[0].statements == 99 and store.connections[0].closed is False


def test_the_answer_is_read_at_every_ask_not_remembered(config):
    """Nothing is kept but the connection. The lease moves, ends, comes back: each is the next answer."""
    store = _PostgresLikeStore()
    watch = scheduler_commands.LeaseWatch(store, config)
    assert watch.schedules_here() is True

    store.lease["holder_node"] = "node-b"
    assert watch.schedules_here() is False, "handed over"
    store.lease["holder_node"] = "node-a"
    assert watch.schedules_here() is True
    store.now = "2026-12-22T03:01:00Z"
    assert watch.schedules_here() is False, "ended on the store's clock, though the row still names this node"
    store.lease["expires_at"] = "2026-12-22T03:02:00Z"
    assert watch.schedules_here() is True, "renewed"
    assert len(store.connections) == 1


def test_every_statement_on_the_kept_connection_commits_where_it_ends(config):
    """The store's "now" is its transaction's start. Left inside one transaction the kept connection
    would read one moment for ever - and the node whose daemon died would answer "holder" until its
    console was restarted, with nobody scheduling behind the proxy."""
    store = _PostgresLikeStore()

    scheduler_commands.LeaseWatch(store, config).schedules_here()

    assert store.connections[0].raw.autocommit is True


def test_the_kept_connection_waits_for_an_answer_as_long_as_a_connection_may_take(config):
    """The store's block states how long a connection may take (here 7 s). A store that froze with the
    connection open answers nothing and closes nothing: without a bound the ask on the kept connection
    would never return, and never be replaced when the store came back."""
    store = _PostgresLikeStore()

    scheduler_commands.LeaseWatch(store, config).schedules_here()

    assert store.connections[0].raw._usock.timeout == 7


# --------------------------------------------------------------------------- #
# fails
# --------------------------------------------------------------------------- #
def test_a_kept_connection_that_broke_is_replaced_at_that_same_ask(config):
    """The store restarted, or the idle connection was cut. The ask that finds out still answers, from
    a new read - and the broken connection is closed, not left to the server to forget."""
    store = _PostgresLikeStore()
    watch = scheduler_commands.LeaseWatch(store, config)
    watch.schedules_here()
    store.break_kept = True
    store.lease["holder_node"] = "node-b"

    assert watch.schedules_here() is False, "the answer of now, not of the connection that broke"

    assert [conn.closed for conn in store.connections] == [True, False]
    assert watch.schedules_here() is False and len(store.connections) == 2


def test_a_store_that_does_not_answer_is_raised_and_nothing_stale_is_said(config):
    store = _PostgresLikeStore()
    watch = scheduler_commands.LeaseWatch(store, config)
    assert watch.schedules_here() is True
    store.down = True

    for _ask in range(3):
        with pytest.raises(ConnectionError):
            watch.schedules_here()

    assert store.connections[0].closed is True, "the dead connection is not kept for the next ask"
    store.down = False
    assert watch.schedules_here() is True and len(store.connections) == 2, "and it comes back by itself"


def test_an_ask_never_waits_behind_another(config):
    """While one ask is on the kept connection - for as long as a store that stopped answering takes to
    time out - the next asks by itself. Queued instead, every ask since the store stopped would wait
    for every timeout before it."""
    store = _PostgresLikeStore()
    watch = scheduler_commands.LeaseWatch(store, config)
    watch.schedules_here()
    answered = []

    with watch._one_at_a_time:      # another thread is in the middle of its ask
        asker = threading.Thread(target=lambda: answered.append(watch.schedules_here()))
        asker.start()
        asker.join(timeout=5)

    assert answered == [True], "it answered while the kept connection was held"
    assert store.own_reads == 2 and len(store.connections) == 1


def test_a_tool_root_with_no_identity_asks_the_store_nothing(tmp_path):
    store = _PostgresLikeStore()
    config = SimpleNamespace(runtime_dir=tmp_path, store=SimpleNamespace(scheduler_lease=SETTINGS))

    assert scheduler_commands.LeaseWatch(store, config).schedules_here() is False
    assert store.connections == [] and store.own_reads == 0


# --------------------------------------------------------------------------- #
# SQLite
# --------------------------------------------------------------------------- #
def test_on_a_sqlite_store_it_answers_from_any_thread_and_keeps_nothing(tmp_path, config):
    """A SQLite connection belongs to the thread that opened it, and the listener answers each request
    on a new thread. Kept, it would fail on the second ask."""
    store = DbaBrainStore(tmp_path / "dbabrain.sqlite")
    store.scheduler_now_sql = "'2026-12-22T03:00:00Z'"
    store.scheduler_lease_take(node="node-a", host="h", version="2.7.0", lease_seconds=60)
    watch = scheduler_commands.LeaseWatch(store, config)
    answers = []

    for _ in range(3):
        thread = threading.Thread(target=lambda: answers.append(watch.schedules_here()))
        thread.start()
        thread.join(timeout=10)
    store.scheduler_now_sql = "'2026-12-22T03:01:01Z'"

    assert answers == [True, True, True]
    assert watch.schedules_here() is False and watch._kept is None
