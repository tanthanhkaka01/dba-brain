"""What a person reads about the dbabrain key says what the code does: it links the node, and nothing more.

Since 2.3 the key only links a node to dbabrain.dev (``mcp connect``); reports - the metric alerts among them -,
backup / restore, SRE, the MCP tools marked destructive and the assistant wait for the node's registration
certificate (``jobs.key_gate``, ``lib.node_registration``). Three texts kept the 1.x story after that: the usage of
``key-request``, ``init``'s next steps and ``key-status``'s line for a node with no key. A reader of them renewed a key
to get a backup back, or expected the metric alerts and the local MCP tools on a node with none of the two
(agent E's note on dbabrain.dev's pages, 2026-12-21; 2.7.0.30).
"""

from __future__ import annotations

from dbabrain.common import cli_dbabrain_key, dbabrain_key_admin, scaffold


def test_key_requests_usage_says_the_key_links_and_the_certificate_runs_the_rest():
    usage = " ".join(cli_dbabrain_key.KEY_REQUEST_USAGE.split())
    assert "links this node to dbabrain.dev" in usage and "registration certificate" in usage
    assert "the metric alerts included" in usage
    assert "instant alerts" not in usage and "answer the tools that only read" not in usage
    assert "local_user_id" in usage


def test_init_says_the_metric_alerts_wait_for_the_certificate(tmp_path):
    steps = " ".join(scaffold.next_steps(tmp_path).split())
    assert "the metric alerts are reports and wait for the certificate" in steps
    assert "metrics, alerts, SLA" not in steps


def test_what_runs_without_a_key_names_no_alert_and_no_mcp_tool():
    said = dbabrain_key_admin.RUNS_WITHOUT_A_KEY
    assert "alert" not in said and "MCP" not in said
