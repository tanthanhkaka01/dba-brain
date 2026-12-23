"""One node holds the scheduler lease, and a run counts as started only while it does.

Two daemons on one store used to be told apart by nothing but a rule on paper - "only one node
schedules" (R9 of the release procedure). On 2026-09-08 a second daemon started against the worker's
store and every backup was due on both. Since 2.7.0.20 the rule is a row: `scheduler_lease`, one row,
taken and renewed by one conditional UPDATE each. What that row has to get right, and what these tests
hold on a temporary SQLite store:

- **One statement decides.** A take lands when the lease is this node's already, has ended on the
  store's clock, or was handed to this node - and for no other reason. Two nodes asking at once are
  two UPDATEs of one row; one of them finds its WHERE no longer true.
- **The number only goes up**, and only when the holder changes: a node that takes its own lease back
  after a restart is the same term; another node is a new one. A run names the number it was started
  under, so a term that is over is recognised by a number, never by a time.
- **The window between "I hold the lease" and "the run exists" is closed, not narrowed.** A holder
  frozen for two minutes after its check wakes up believing a lease the other node took long ago. The
  run's row is written only while the lease names this node and number, **and the lease is read again
  after the row is committed**: a lease that still names them then was not taken before the row
  existed, so whoever takes it next reads that row in every pass it starts. A lease that moved in
  between closes the row as not started - by UPDATE; nothing is deleted.
- **The store's clock is the only clock.** A test moves it; no node's own time is ever compared.
- **A missing row is an empty lease**, written by whoever looks first.

Not proven here: PostgreSQL. The statements are kept to what both backends take, and only SQLite ran.
"""

from __future__ import annotations

import json
import threading

import pytest

from dbabrain.db import DbaBrainStore
from dbabrain.db import scheduler_lease as lease_store
from dbabrain.db.job_runs import JobRun
from dbabrain.db.store_job_runs import RunAlreadyClaimed
from dbabrain.lib import errors
from dbabrain.lib import scheduler_lease as rule

T0 = "2026-12-22T03:00:00Z"


def _at(store, moment: str) -> None:
    """Move the store's clock: the one clock a lease is dated and judged by."""
    store.scheduler_now_sql = f"'{moment}'"


@pytest.fixture
def store(tmp_path):
    made = DbaBrainStore(tmp_path / "dbabrain.sqlite")
    _at(made, T0)
    return made


def _take(store, node, *, seconds=60):
    return store.scheduler_lease_take(node=node, host=f"host-of-{node}", version="2.7.0", lease_seconds=seconds)


def _register(store, node, *, instance="i1", host=None):
    store.scheduler_node_register(node=node, host=host or f"host-of-{node}", pid=100, instance=instance,
                                  version="2.7.0", node_role="worker", lease_seconds=60)


def _run(code="APP-X", **metadata):
    return JobRun(job_code=code, level="logging", status="running", message="m", host_name="host",
                  metadata={"app_command_id": code, **metadata})


# --------------------------------------------------------------------------- #
# Taking, renewing, losing
# --------------------------------------------------------------------------- #
def test_a_store_with_no_lease_row_is_given_one_that_nobody_holds(store):
    lease = store.scheduler_lease_read()

    assert (lease["holder_node"], lease["lease_number"], lease["expires_at"]) == ("", 0, rule.NEVER)
    assert lease["store_now"] == T0


def test_the_first_node_to_ask_takes_the_lease_under_number_one(store):
    taken = _take(store, "node-a")

    assert taken["held"] and taken["took_over"]
    assert (taken["holder_node"], taken["lease_number"], taken["expires_at"]) == ("node-a", 1, "2026-12-22T03:01:00Z")


def test_a_second_node_is_refused_while_the_lease_runs_and_changes_nothing(store):
    _take(store, "node-a")
    _at(store, "2026-12-22T03:00:59Z")

    refused = _take(store, "node-b")

    assert not refused["held"] and not refused["took_over"]
    assert (refused["holder_node"], refused["lease_number"]) == ("node-a", 1)
    assert refused["expires_at"] == "2026-12-22T03:01:00Z", "a refused take does not move the holder's lease"


def test_a_renewal_keeps_the_number_and_moves_the_end(store):
    _take(store, "node-a")
    _at(store, "2026-12-22T03:00:10Z")

    renewed = _take(store, "node-a")

    assert renewed["held"] and not renewed["took_over"]
    assert (renewed["lease_number"], renewed["expires_at"]) == (1, "2026-12-22T03:01:10Z")
    assert renewed["acquired_at"] == T0, "the term began when the lease was taken, not at its last renewal"


def test_a_lease_that_ended_on_the_stores_clock_is_taken_under_the_next_number(store):
    _take(store, "node-a")
    _at(store, "2026-12-22T03:01:00Z")   # the very second it ends

    taken = _take(store, "node-b")

    assert taken["held"] and taken["took_over"] and not taken["handed_over"]
    assert (taken["holder_node"], taken["lease_number"], taken["previous_node"]) == ("node-b", 2, "node-a")
    assert (taken["held_before_by"], taken["number_before"]) == ("node-a", 1)


def test_the_node_that_lost_it_cannot_renew_a_lease_another_node_holds(store):
    _take(store, "node-a")
    _at(store, "2026-12-22T03:02:00Z")
    _take(store, "node-b")

    late = _take(store, "node-a")   # the old holder wakes up and renews as if nothing happened

    assert not late["held"]
    assert (late["holder_node"], late["lease_number"]) == ("node-b", 2)


def test_the_number_never_goes_down_and_rises_only_when_the_holder_changes(store):
    numbers = []
    for minute, node in enumerate(["node-a", "node-a", "node-b", "node-b", "node-a"]):
        _at(store, f"2026-12-22T03:{minute * 2:02d}:00Z")
        numbers.append(_take(store, node)["lease_number"])

    assert numbers == [1, 1, 2, 2, 3]


def test_a_node_that_stops_cleanly_ends_its_lease_and_takes_it_back_under_the_same_number(store):
    _take(store, "node-a")

    assert store.scheduler_lease_release(node="node-a")
    assert not store.scheduler_lease_release(node="node-a"), "already ended: nothing to end twice"
    lease = store.scheduler_lease_read()
    assert (lease["holder_node"], lease["expires_at"]) == ("node-a", T0), "the name stays, the lease is over"

    again = _take(store, "node-a")   # the same node, restarted
    assert again["held"] and again["lease_number"] == 1


def test_a_release_by_a_node_that_does_not_hold_the_lease_does_nothing(store):
    _take(store, "node-a")

    assert not store.scheduler_lease_release(node="node-b")
    assert store.scheduler_lease_read()["expires_at"] == "2026-12-22T03:01:00Z"


def test_two_nodes_asking_at_once_leave_exactly_one_holder(tmp_path):
    """Two processes, two connections, one row: whichever UPDATE lands second finds its WHERE untrue."""
    path = tmp_path / "dbabrain.sqlite"
    DbaBrainStore(path).scheduler_lease_read()
    gate, results = threading.Barrier(2), {}

    def ask(node):
        mine = DbaBrainStore(path)
        gate.wait()
        results[node] = mine.scheduler_lease_take(node=node, host=node, version="2.7.0", lease_seconds=60)

    threads = [threading.Thread(target=ask, args=(node,)) for node in ("node-a", "node-b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    held = [node for node, answer in results.items() if answer["held"]]
    lease = DbaBrainStore(path).scheduler_lease_read()
    assert len(results) == 2 and len(held) == 1
    assert (lease["holder_node"], lease["lease_number"]) == (held[0], 1)


# --------------------------------------------------------------------------- #
# Handing over
# --------------------------------------------------------------------------- #
def test_a_hand_over_is_taken_by_the_node_asked_while_the_holder_still_holds(store):
    _register(store, "node-a")
    _register(store, "node-b")
    _take(store, "node-a")

    asked = store.scheduler_handover_ask(to_node="node-b", asked_by="deploy-code", lease_seconds=60)
    assert (asked["from_node"], asked["to_node"], asked["until"]) == ("node-a", "node-b", "2026-12-22T03:01:00Z")
    assert _take(store, "node-a")["held"], "until it is taken, the holder schedules as before"

    taken = _take(store, "node-b")

    assert taken["held"] and taken["took_over"] and taken["handed_over"]
    assert (taken["holder_node"], taken["lease_number"]) == ("node-b", 2)
    assert taken["handover_to"] == "", "an ask that was taken is over"
    assert not _take(store, "node-a")["held"]


def test_a_hand_over_the_node_never_takes_lapses_and_the_holder_keeps_the_lease(store):
    _register(store, "node-a")
    _register(store, "node-b")
    _take(store, "node-a")
    store.scheduler_handover_ask(to_node="node-b", asked_by="deploy-code", lease_seconds=60)

    _at(store, "2026-12-22T03:00:50Z")
    assert _take(store, "node-a")["held"]           # the holder renews on
    _at(store, "2026-12-22T03:01:00Z")              # the ask's last second has passed

    late = _take(store, "node-b")

    assert not late["held"]
    assert (late["holder_node"], late["lease_number"]) == ("node-a", 1)


def test_a_cancelled_hand_over_is_not_taken(store):
    _register(store, "node-a")
    _register(store, "node-b")
    _take(store, "node-a")
    store.scheduler_handover_ask(to_node="node-b", asked_by="someone", lease_seconds=60)

    assert store.scheduler_handover_cancel()
    assert not store.scheduler_handover_cancel(), "nothing left to withdraw"
    assert not _take(store, "node-b")["held"]


def test_a_hand_over_to_a_node_that_is_not_reporting_is_refused(store):
    _register(store, "node-a")
    _take(store, "node-a")

    with pytest.raises(errors.Refused, match="node-b is not reporting.*has never reported"):
        store.scheduler_handover_ask(to_node="node-b", asked_by="x", lease_seconds=60)

    _register(store, "node-b")
    _at(store, "2026-12-22T03:02:00Z")   # node-b reported once, two minutes ago
    _take(store, "node-a")
    with pytest.raises(errors.Refused, match="node-b is not reporting"):
        store.scheduler_handover_ask(to_node="node-b", asked_by="x", lease_seconds=60)


def test_a_hand_over_to_the_holder_or_over_another_ask_is_refused(store):
    for node in ("node-a", "node-b", "node-c"):
        _register(store, node)
    _take(store, "node-a")

    with pytest.raises(errors.Refused, match="holds the scheduler lease already"):
        store.scheduler_handover_ask(to_node="node-a", asked_by="x", lease_seconds=60)
    store.scheduler_handover_ask(to_node="node-b", asked_by="first", lease_seconds=60)
    with pytest.raises(errors.Refused, match="hand-over to node node-b was asked by first.*cancel it first"):
        store.scheduler_handover_ask(to_node="node-c", asked_by="second", lease_seconds=60)


# --------------------------------------------------------------------------- #
# A run is started only under the lease
# --------------------------------------------------------------------------- #
def test_a_run_started_under_the_lease_names_the_node_and_the_number(store):
    _take(store, "node-a")

    log_id = store.insert_job_run(_run(), lease=rule.LeaseToken(node="node-a", number=1))

    with store.connect() as conn:
        row = conn.execute("SELECT status, metadata_json FROM job_runs WHERE log_id = ?", (log_id,)).fetchone()
    metadata = json.loads(row["metadata_json"])
    assert row["status"] == "running"
    assert (metadata["claim_node"], metadata["lease_number"]) == ("node-a", 1)


def test_a_scheduler_whose_lease_was_taken_writes_no_run_at_all(store):
    _take(store, "node-a")
    _at(store, "2026-12-22T03:05:00Z")
    _take(store, "node-b")

    with pytest.raises(lease_store.LeaseNotHeld, match="APP-X was not started"):
        store.insert_job_run(_run(), lease=rule.LeaseToken(node="node-a", number=1))

    assert store.fetch_running_job_runs() == []
    assert issubclass(lease_store.LeaseNotHeld, RunAlreadyClaimed), "every caller already treats it as 'not mine'"


def test_a_scheduler_whose_lease_ended_writes_no_run_though_nobody_took_it(store):
    """The scheduler itself is held to a lease that has not ended on the store's clock."""
    _take(store, "node-a")
    _at(store, "2026-12-22T03:01:00Z")

    with pytest.raises(lease_store.LeaseNotHeld):
        store.insert_job_run(_run(), lease=rule.LeaseToken(node="node-a", number=1))


def test_a_lease_taken_between_the_rows_commit_and_the_second_read_closes_the_row_as_not_started(store, monkeypatch):
    """The frozen holder: its check passed, the row was committed, and only then is the lease seen gone."""
    _take(store, "node-a")
    real, calls = lease_store.lease_names, []

    def moved_after_the_first_read(conn, token, **kwargs):
        calls.append(kwargs.get("live"))
        if len(calls) == 2:
            other = DbaBrainStore(store.target) if hasattr(store, "target") else store
            _at(other, "2026-12-22T03:05:00Z")
            _take(other, "node-b")
        return real(conn, token, **kwargs)

    monkeypatch.setattr(lease_store, "lease_names", moved_after_the_first_read)

    with pytest.raises(lease_store.LeaseNotHeld, match="moved from node node-a"):
        store.insert_job_run(_run(), lease=rule.LeaseToken(node="node-a", number=1))

    assert calls == [True, False], "read in the row's transaction, and read again after its commit"
    with store.connect() as conn:
        rows = conn.execute("SELECT status, message FROM job_runs").fetchall()
    assert len(rows) == 1, "the row stays as the record that it tried - nothing is deleted"
    assert rows[0]["status"] == "timeout" and rows[0]["message"].startswith("Not started")
    assert store.fetch_running_job_runs() == []


def test_a_child_started_under_a_lease_claims_only_while_the_lease_still_names_it(store, monkeypatch):
    """A backup entry's claim, written by the pass its daemon started: the number travels in the environment."""
    _take(store, "node-a")
    monkeypatch.setenv(rule.ENV_VAR, "1:node-a")

    claimed = store.insert_job_run(JobRun(job_code="backup.SRV.full", level="logging", status="RUNNING",
                                          message="m", host_name="host", claim_key="backup.SRV.full", metadata={}))
    assert claimed > 0

    _at(store, "2026-12-22T03:05:00Z")
    _take(store, "node-b")
    with pytest.raises(lease_store.LeaseNotHeld):
        store.insert_job_run(JobRun(job_code="backup.SRV.log", level="logging", status="RUNNING", message="m",
                                    host_name="host", claim_key="backup.SRV.log", metadata={}))


def test_a_childs_claim_outlives_a_renewal_its_daemon_missed_while_nobody_took_the_lease(store, monkeypatch):
    """One node, a daemon whose loop stalled past the lease's end: its children must not lose their claims
    to a lease nobody else holds."""
    _take(store, "node-a")
    monkeypatch.setenv(rule.ENV_VAR, "1:node-a")
    _at(store, "2026-12-22T03:10:00Z")   # long ended, never taken

    assert store.insert_job_run(JobRun(job_code="backup.SRV.full", level="logging", status="RUNNING",
                                       message="m", host_name="host", claim_key="backup.SRV.full", metadata={})) > 0


def test_a_run_a_person_starts_is_handed_no_lease_and_is_written_as_before(store, monkeypatch):
    monkeypatch.delenv(rule.ENV_VAR, raising=False)

    log_id = store.insert_job_run(_run("backup.by_hand"))

    with store.connect() as conn:
        metadata = json.loads(conn.execute("SELECT metadata_json FROM job_runs WHERE log_id = ?",
                                           (log_id,)).fetchone()["metadata_json"])
    assert "lease_number" not in metadata


def test_a_row_that_is_not_a_start_is_never_held_to_the_lease(store, monkeypatch):
    """A finished row written in one piece - a log line of a run - claims nothing and starts nothing."""
    monkeypatch.setenv(rule.ENV_VAR, "9:node-z")   # a lease that names nobody

    assert store.insert_job_run(JobRun(job_code="note", level="logging", status="done", message="m")) > 0


# --------------------------------------------------------------------------- #
# The nodes
# --------------------------------------------------------------------------- #
def test_a_second_daemon_under_one_node_identity_is_refused_at_its_report(store):
    _register(store, "node-a", instance="first")
    store.scheduler_node_report(node="node-a", instance="first")
    _register(store, "node-a", instance="second")   # a container sharing runtime/ took the row over

    with pytest.raises(lease_store.NodeIdentityShared):
        store.scheduler_node_report(node="node-a", instance="first")


def test_a_stopped_daemon_says_so_only_for_its_own_row(store):
    _register(store, "node-a", instance="first")
    _register(store, "node-a", instance="second")

    assert not store.scheduler_node_stopped(node="node-a", instance="first"), "the row is another daemon's now"
    assert store.scheduler_node_stopped(node="node-a", instance="second")
    assert store.scheduler_node("node-a")["state"] == rule.NODE_STOPPED


def test_status_says_who_schedules_who_stands_by_and_whose_runs_are_open(store):
    _register(store, "node-a")
    _register(store, "node-b")
    _take(store, "node-a")
    store.insert_job_run(_run("APP-METRICS", pid=11), lease=rule.LeaseToken(node="node-a", number=1))
    _at(store, "2026-12-22T03:00:20Z")

    status = store.scheduler_status(lease_seconds=60)

    assert status["lease"]["held"] and status["lease"]["holder_node"] == "node-a"
    assert status["lease"]["seconds_left"] == 40.0
    by_node = {one["node"]: one for one in status["nodes"]}
    assert (by_node["node-a"]["holds_lease"], by_node["node-a"]["open_runs"]) == (True, 1)
    assert (by_node["node-b"]["holds_lease"], by_node["node-b"]["live"], by_node["node-b"]["open_runs"]) == (
        False, True, 0)
    assert [(run["code"], run["node"], run["lease_number"]) for run in status["open_runs"]] == [
        ("APP-METRICS", "node-a", 1)]
    assert status["handover"] is None


def test_the_operators_word_closes_a_gone_nodes_runs_by_update_and_marks_it_gone(store):
    _register(store, "node-a")
    _take(store, "node-a")
    log_id = store.insert_job_run(_run("APP-BACKUP-RESTORE", pid=11), lease=rule.LeaseToken(node="node-a", number=1))
    other = store.insert_job_run(_run("by_hand"))   # names no node: not node-a's

    done = store.scheduler_node_gone(node="node-a", by="thanh", reason="the container was removed")

    assert [run["run_id"] for run in done["closed"]] == [log_id] and done["marked_gone"]
    with store.connect() as conn:
        rows = {int(row["log_id"]): row for row in conn.execute("SELECT log_id, status, message FROM job_runs")}
    assert rows[log_id]["status"] == "timeout" and "the container was removed" in rows[log_id]["message"]
    assert rows[other]["status"] == "running", "a run that names another owner is not this node's to lose"
    node = store.scheduler_node("node-a")
    assert (node["state"], node["gone_by"], node["gone_reason"]) == ("gone", "thanh", "the container was removed")


def test_a_daemon_that_knows_no_lease_is_seen_by_the_runs_it_starts(store):
    """A version from before the lease does not look at it: what gives it away is a daemon's run without a number."""
    old = JobRun(job_code="APP-METRICS", level="logging", status="running", message="m", host_name="old-host",
                 started_at="2026-12-22T02:59:50Z",
                 metadata={"app_command_id": "APP-METRICS", "pid": 4242})
    store.insert_job_run(old)
    with store.connect() as conn:
        conn.execute("UPDATE job_runs SET created_at = '2026-12-22T02:59:50Z'")
    _take(store, "node-a")
    store.insert_job_run(_run("APP-SLA-VALIDATE", pid=7), lease=rule.LeaseToken(node="node-a", number=1))

    seen = store.scheduler_unleased_daemon_hosts(since="2026-12-22T02:59:00Z", this_node="node-a")
    later = store.scheduler_unleased_daemon_hosts(since="2026-12-22T03:00:00Z", this_node="node-a")

    assert [(one["host"], one["runs"]) for one in seen] == [("old-host", 1)]
    assert later == [], "a daemon silent for a lease is not there any more"


def test_both_tables_of_the_lease_are_keyed(store):
    """Rules R22: every store table has its keys - and the lease is one row by its key, not by convention.
    Asked by writing, not by reading one engine's catalog: each statement states every column the table
    requires, so the key is the only thing left that can refuse it - on SQLite and on PostgreSQL alike."""
    store.scheduler_lease_read()
    _register(store, "node-a")
    lease_row = ("INSERT INTO scheduler_lease (one_row, lease_number, expires_at, updated_at) "
                 f"VALUES ({{}}, 0, '{T0}', '{T0}')")
    second_node = ("INSERT INTO scheduler_nodes (node_identity, state, seen_at) "
                   f"VALUES ('{{}}', 'running', '{T0}')")

    for refused, word in ((lease_row.format(2), "check"), (lease_row.format(1), "unique"),
                          (second_node.format("node-a"), "unique")):
        with pytest.raises(Exception, match=f"(?i){word}"):
            with store.connect() as conn:
                conn.execute(refused)
    with store.connect() as conn:
        conn.execute(second_node.format("node-b"))   # the same statement stands when its key is free
