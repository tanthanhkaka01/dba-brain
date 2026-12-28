"""The node that takes the lease collects at once: what the other node is still collecting is seen in the store, batch by batch.

Until 2.10 a batch was claimed by a file on its own node. The other node could not see it, so the new holder of the lease started no
metric pass before the old one's last had ended: 94 s without one on 2026-12-26, `INSTANCE_STATUS` of every server among them, and
a quarter of an hour where that last pass is the nightly index scan.

Now a batch is claimed in the store as well, by a session lock of PostgreSQL: nothing is written, and a pass that dies lets go of it.
The locks are made up here; the same was run on a real PostgreSQL with two processes, one of them killed.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_a_metric_batch_is_claimed_by_one_pass_at_a_time import _config, _definition, _Store, wired  # noqa: F401

from dbabrain.common import config_upgrade
from dbabrain.db import backend, batch_claims
from dbabrain.db.backend import StoreTarget
from dbabrain.db.batch_claims import BatchClaims
from dbabrain import jobs
from dbabrain.lib import earlier_defaults
from dbabrain.metrics import collector
from dbabrain.metrics.collector import collect_metrics

SCAN = _definition("MAINTENANCE_INDEX_FRAGMENTATION", "maintenance")


# -- the pass --------------------------------------------------------------------------------------------------------------------- #
def test_a_batch_the_other_node_is_collecting_is_skipped_and_the_rest_runs(tmp_path, wired):  # noqa: F811
    store = _Store((None, None))
    store.claims.held = {("server-a", "maintenance")}
    collected = wired(store=store, definitions=[_definition(), SCAN])

    summary = collect_metrics(config=_config(tmp_path))

    assert collected == ["INSTANCE_STATUS"], "the server is watched while the other node's index scan runs"
    assert summary.skipped_claimed_count == 1 and "SKIP claimed server=server-a category=maintenance" in summary.message
    assert ("release", "server-a", "maintenance") not in store.claims.said, "never the other node's to let go of"


def test_a_claim_is_let_go_of_when_its_batch_ends_and_the_session_with_the_pass(tmp_path, wired):  # noqa: F811
    store = _Store((None, None))
    wired(store=store, definitions=[_definition()])
    collect_metrics(config=_config(tmp_path))
    assert store.claims.said == [("claim", "server-a", "availability"), ("release", "server-a", "availability"), ("close",)]


def test_a_batch_that_breaks_lets_go_of_its_claim_too(tmp_path, wired, monkeypatch):  # noqa: F811
    store = _Store((None, None))
    wired(store=store, definitions=[_definition()])
    monkeypatch.setattr(collector, "_run_batch_items", lambda *_, **__: (_ for _ in ()).throw(RuntimeError("broken")))
    with pytest.raises(RuntimeError, match="broken"):
        collect_metrics(config=_config(tmp_path))
    assert store.claims.said[-2:] == [("release", "server-a", "availability"), ("close",)]


def test_a_pass_with_nothing_due_claims_nothing(tmp_path, wired):  # noqa: F811
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    store = _Store((now, now))
    wired(store=store, definitions=[_definition()])
    collect_metrics(config=_config(tmp_path))
    assert store.claims.said == []


# -- the claim -------------------------------------------------------------------------------------------------------------------- #
class _Postgres:
    """Session locks, as PostgreSQL keeps them: a session's own until it lets go or ends."""

    def __init__(self):
        self.locks, self.sessions, self.down = {}, [], False

    def open(self, *_args, **_kwargs):
        session = _Session(self)
        self.sessions.append(session)
        return session


class _Session:
    def __init__(self, server):
        self.server, self.alive, self.in_transaction = server, True, False

    def execute(self, sql, parameters):
        if not self.alive or self.server.down:
            raise ConnectionError("the server closed the connection")
        self.in_transaction = True
        key, locks = parameters[0], self.server.locks
        if "pg_try_advisory_lock" in sql:
            answer = locks.setdefault(key, self) is self
        else:
            answer = locks.get(key) is self and bool(locks.pop(key))
        return type("Rows", (), {"fetchone": staticmethod(lambda: {"answer": answer})})

    def commit(self):
        self.in_transaction = False

    def close(self):
        self.alive = False
        self.server.locks = {key: holder for key, holder in self.server.locks.items() if holder is not self}


@pytest.fixture
def nodes(monkeypatch):
    server = _Postgres()
    monkeypatch.setattr(backend, "open_connection", server.open)
    target = type("Target", (), {"is_sqlite": False, "store": None, "key": None, "password": None})()
    return server, BatchClaims(target), BatchClaims(target)


def test_one_node_at_a_time_holds_a_batch_and_the_next_has_it_after(nodes):
    server, old, new = nodes
    assert old.claim("A", "maintenance") and not new.claim("A", "maintenance")
    assert new.claim("A", "availability") and new.claim("B", "maintenance"), "another category, another server: other claims"
    old.release("A", "maintenance")
    assert new.claim("A", "maintenance")
    assert len(server.sessions) == 2 and not any(session.in_transaction for session in server.sessions)


def test_a_pass_that_dies_leaves_no_claim(nodes):
    server, old, new = nodes
    assert old.claim("A", "maintenance")
    server.sessions[0].close()
    assert new.claim("A", "maintenance")


def test_a_store_restarted_under_a_long_pass_is_asked_again_on_a_new_session(nodes):
    server, old, _new = nodes
    assert old.claim("A", "maintenance")
    server.sessions[0].close()
    old.release("A", "maintenance")
    assert old.claim("A", "availability") and len(server.sessions) == 2


def test_a_store_that_is_away_is_an_error_and_never_a_claim(nodes):
    server, old, _new = nodes
    server.down = True
    with pytest.raises(ConnectionError):
        old.claim("A", "maintenance")


def test_a_store_in_sqlite_is_one_nodes_and_opens_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(backend, "open_connection", lambda *_, **__: pytest.fail("a session is opened"))
    claims = BatchClaims(StoreTarget.for_sqlite(tmp_path / "store.sqlite"))
    assert claims.claim("A", "maintenance")
    claims.release("A", "maintenance"), claims.close()


def test_a_batchs_number_is_the_same_on_every_node_and_no_other_batchs():
    """Two versions of a node must know a batch by the same number, so it is written here."""
    assert batch_claims.lock_key("A", "maintenance") == -8580392864226359984
    keys = {batch_claims.lock_key(f"S{n}", category) for n in range(300) for category in ("availability", "os", "maintenance")}
    assert len(keys) == 900 and all(-2 ** 63 <= key < 2 ** 63 for key in keys)
    assert batch_claims.lock_key("A B", "c") != batch_claims.lock_key("A", "B c")


# -- the value a node states ------------------------------------------------------------------------------------------------------ #
def _commands(value):
    return {"app_commands": [{"app_command_id": "APP-METRICS", "beside_another_node": value},
                             {"app_command_id": "APP-REPORTS-CREATE", "beside_another_node": False}]}


def test_metrics_ship_beside_the_other_nodes_run_and_reports_do_not():
    shipped = json.loads((Path(jobs.__file__).parent / "catalogue" / "app_commands.json").read_text(encoding="utf-8"))
    stated = {record["app_command_id"]: record["beside_another_node"] for record in shipped["app_commands"]}
    assert stated["APP-METRICS"] is True and stated["APP-REPORTS-CREATE"] is False


def test_a_node_is_offered_it_and_takes_it_only_when_the_step_is_named():
    node = _commands(False)
    [offer] = earlier_defaults.state_metrics_beside(node, take=False)
    assert offer["offered"] and "once both run 2.10 or later" in offer["value"] and node == _commands(False)
    assert len(earlier_defaults.state_metrics_beside(node, take=True)) == 1
    assert [record["beside_another_node"] for record in node["app_commands"]] == [True, False]
    assert earlier_defaults.state_metrics_beside(node, take=True) == []
    assert "metrics-beside" in config_upgrade.STEPS
