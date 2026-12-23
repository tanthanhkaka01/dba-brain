"""Another node's open run is never closed from here, and its entry is never started beside it.

With two nodes on one store (2.7.0.20) the oldest rule of the run claim met its limit. Until then
another *host's* row was closed once it was past its timeout plus an hour of grace: with one
scheduler that was a row whose node was long gone. With two it is the other node's backup, still
writing - and closing it is what lets this node start the same backup a second time on the same
database. The plan leaned on the lost lease as proof that a node's runs had ended; it is not: a node
cut off from the store loses the lease while its children run on. The operator's D3 decides for the
safe side: **never start the same entry twice** - a run of another node stays open, and visible, until
that node closes it or a person says the node is gone (`db scheduler-node-gone`).

And since two nodes may be two containers on one host (the operator's D1, 2026-12-22): a pid is never
looked up across them. The node a claim names is read *before* its host name - two containers can be
given one `hostname:` by a copied compose file, and pid 37 of the other container is another process
here, or none.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from dbabrain.lib import run_claim
from dbabrain.lib.time_window import TimeWindow, due_from_row

NOW = datetime(2026, 12, 22, 3, 0, tzinfo=timezone.utc)
OTHERS = run_claim.claim_fields(pid=37, host="worker-b", node="node-b", started="100")


def test_a_run_of_another_node_is_kept_however_old_it_is():
    verdict = run_claim.reap_verdict(metadata=OTHERS, this_host="worker-a", this_node="node-a",
                                     elapsed_seconds=10 * 86400, timeout_seconds=1800, pid_alive=None)

    assert not verdict.reap and verdict.other_node
    assert "node-b" in verdict.reason and "scheduler-node-gone" in verdict.reason


def test_not_even_the_sql_tasks_rule_of_closing_at_the_timeout_reaches_another_node():
    """`at_timeout` stops the owner before it closes the row - and this node cannot stop a process there."""
    verdict = run_claim.reap_verdict(metadata=OTHERS, this_host="worker-a", this_node="node-a",
                                     elapsed_seconds=7200, timeout_seconds=1800, pid_alive=None, at_timeout=True)

    assert not verdict.reap and not verdict.timed_out


def test_two_containers_under_one_host_name_never_judge_each_others_pid():
    """The same host name, the pid gone *here*: before the node was read first, this closed a live run."""
    same_host = run_claim.claim_fields(pid=37, host="dbabrain", node="node-b", started="100")

    for verdict in (
        run_claim.reap_verdict(metadata=same_host, this_host="dbabrain", this_node="node-a",
                               elapsed_seconds=5, timeout_seconds=1800, pid_alive=False),
        run_claim.startup_verdict(metadata=same_host, this_host="dbabrain", this_node="node-a",
                                  elapsed_seconds=5, timeout_seconds=1800, pid_alive=False),
        run_claim.ended_verdict(host="dbabrain", pid=37, node="node-b", started="100", this_host="dbabrain",
                                this_node="node-a", pid_alive=False),
    ):
        assert not verdict.reap and verdict.other_node


def test_a_starting_daemon_leaves_another_nodes_run_alone():
    verdict = run_claim.startup_verdict(metadata=OTHERS, this_host="worker-a", this_node="node-a",
                                        elapsed_seconds=10 * 86400, timeout_seconds=1800, pid_alive=None)

    assert not verdict.reap and verdict.other_node


def test_this_nodes_own_run_is_judged_as_it_always_was():
    mine = run_claim.claim_fields(pid=37, host="worker-a", node="node-a", started="100")

    gone = run_claim.reap_verdict(metadata=mine, this_host="worker-a", this_node="node-a",
                                  elapsed_seconds=5, timeout_seconds=1800, pid_alive=False)
    alive = run_claim.reap_verdict(metadata=mine, this_host="worker-a", this_node="node-a",
                                   elapsed_seconds=5, timeout_seconds=1800, pid_alive=True)
    recreated = run_claim.reap_verdict(metadata=mine, this_host="new-container-name", this_node="node-a",
                                       elapsed_seconds=5, timeout_seconds=1800, pid_alive=None)

    assert gone.reap and not gone.other_node
    assert not alive.reap
    assert recreated.reap, "a host name this node no longer has: a deploy replaced the container"


def test_a_row_or_a_process_that_names_no_node_is_never_taken_for_another_node():
    """A missing identity is not evidence: such a row keeps the rules it was written under."""
    unnamed = run_claim.claim_fields(pid=37, host="worker-b")

    assert run_claim.another_node(unnamed, "node-a") == ""
    assert run_claim.another_node(OTHERS, "") == ""
    assert run_claim.another_node(OTHERS, "node-b") == ""
    assert run_claim.another_node(OTHERS, "node-a") == "node-b"


class _Row(dict):
    def keys(self):  # the store's rows answer like a mapping
        return super().keys()


def _open_run_of(node: str, started: datetime) -> _Row:
    import json

    return _Row(status="running", started_at=started.strftime("%Y-%m-%dT%H:%M:%SZ"),
                created_at=started.strftime("%Y-%m-%dT%H:%M:%SZ"), finished_at=None, host_name="worker-b",
                metadata_json=json.dumps(run_claim.claim_fields(pid=37, host="worker-b", node=node, started="1")))


def test_a_unit_open_on_another_node_is_not_due_here_even_past_its_timeout():
    """The due check used to answer "stale: start it" once a running row was past its timeout."""
    window = TimeWindow(repeat_interval=300, retry_interval=60, timeout=600)
    row = _open_run_of("node-b", NOW - timedelta(hours=5))

    with_node = due_from_row(time_window=window, row=row, now=NOW, retry_default=60, this_node="node-a")
    without = due_from_row(time_window=window, row=row, now=NOW, retry_default=60)

    assert not with_node.due and "node-b" in with_node.reason
    assert without.due, "a caller that names no node keeps the rule it had - the daemon decides for app commands"


def test_this_nodes_own_stale_unit_is_still_due_here():
    window = TimeWindow(repeat_interval=300, retry_interval=60, timeout=600)
    row = _open_run_of("node-a", NOW - timedelta(hours=5))

    assert due_from_row(time_window=window, row=row, now=NOW, retry_default=60, this_node="node-a").due
