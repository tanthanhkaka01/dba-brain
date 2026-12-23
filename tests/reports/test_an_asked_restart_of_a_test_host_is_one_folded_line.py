"""A clean restart somebody asked for, on a host that is not production, does not fill the inventory's first screen (2.7.0.53).

On 2026-12-22 the inventory opened on one red block: *Restarted in the last 24 h - 9 servers*. Two of them were sandbox
hosts an administrator had restarted six times each while working on them, every restart on the same line, and the figures of
the estate began under the fold. The operator's own rule stands beside it: every reboot is critical - to the chat, which
tells each once. The page is read all day.

The restarts go into a store as the collector writes them, and the block is read as the pages read it.
"""

from __future__ import annotations

import html
import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from conftest import metric_run

from dbabrain.common import config_upgrade
from dbabrain.db import lockdown_store, restart_notice
from dbabrain.db.metric_store import MetricStore
from dbabrain.lib import page_banner, restart_events
from dbabrain.metrics.models import MetricResult

NOW = datetime.now(timezone.utc).replace(microsecond=0)
SANDBOX, PRODUCTION = "ACME-192-0-2-20", "ACME-192-0-2-10"
ASKED = {"shutdown": "clean", "by": r"C:\Windows\System32\RuntimeBroker.exe (HOST-A)", "user": r"ACME\admin"}
CRASHED = {"shutdown": "unexpected", "by": "not recorded (no event 1074 before it)"}
QUIET = ["dev", "test", "lab"]


class Node:
    def __init__(self, tmp_path, estate, monkeypatch) -> None:
        self.path, self.estate, self.runs = tmp_path / "runtime.sqlite", estate, 0
        estate.db_instances(estate.instance(server_id=SANDBOX, environment="test"),
                            estate.instance(server_id=PRODUCTION, environment="prod"))
        self.config(restart_notice_hours=24, restart_notice_quiet_environments=QUIET)
        monkeypatch.setattr(lockdown_store, "_PAGE_SOURCE", [self.path])
        restart_notice.forget()

    def config(self, **stated) -> None:
        self.estate.write("reports_config.json", {**stated, "reports": []})
        restart_notice.forget()

    def restart(self, server: str, minutes_ago: float, *, kind: str = "host", **facts: str) -> dict:
        """One event as its collector writes it."""
        up = NOW - timedelta(minutes=minutes_ago)
        said = {"kind": kind, "down": f"{up - timedelta(minutes=2):%Y-%m-%dT%H:%M:%SZ}", "up": f"{up:%Y-%m-%dT%H:%M:%SZ}", **facts}
        row = {"server_id": server, "metric_code": f"{kind.upper()}_RESTART", "metric_item": f"restart:{up:%Y-%m-%dT%H:%M:%SZ}",
               "message": "; ".join(f"{key}={value}" for key, value in said.items())}
        self.runs += 1
        store = MetricStore(self.path)
        store.insert_results(run_id=metric_run(store, self.runs), results=[MetricResult(
            target_id=f"{server}/sqlserver/SALESDB", ip="192.0.2.1", db_type="sqlserver", db_name="SALESDB", metric_value="120",
            metric_unit="event", status="CRITICAL", importance=5, collected_at=f"{up + timedelta(minutes=1):%Y-%m-%dT%H:%M:%SZ}", **row)])
        restart_notice.forget()
        return {**row, "metric_unit": "event"}

    def block(self) -> tuple[str, str]:
        """``(the red block, the folded line under it)`` of the inventory page, as text."""
        page = page_banner.render(title="Fleet inventory", restarts=restart_notice.page_restarts())
        alert = page[page.index("<!--dbo:alert-->"):page.index("<!--/dbo:alert-->")]
        red, _tag, quiet = alert.partition('<details class="dbo-restarts dbo-restarts-quiet">')
        return tuple(" ".join(html.unescape(re.sub(r"<[^>]+>", " ", part)).split()) for part in (red, quiet))


@pytest.fixture
def node(tmp_path, estate, monkeypatch):
    yield Node(tmp_path, estate, monkeypatch)
    restart_notice.forget()


def test_six_asked_restarts_of_a_test_host_are_one_folded_line(node):
    """The case that failed: the first screen."""
    for minutes in (600, 500, 400, 300, 200, 100):
        node.restart(SANDBOX, minutes, **ASKED)
    red, quiet = node.block()
    assert red == ""
    assert quiet.startswith("1 server restarted cleanly, as asked, in the last 24 h ACME-192-0-2-20 192.0.2.1 - host restarted 6x, last: host down")
    assert "5 earlier" in quiet and quiet.count("ACME\\admin") == 6, "nothing is lost: each is under the fold"


def test_the_same_restarts_of_a_production_host_stay_red_on_one_line(node):
    for minutes in (600, 500, 400):
        node.restart(PRODUCTION, minutes, **ASKED)
    red, quiet = node.block()
    assert red.startswith("Restarted in the last 24 h - 1 server ACME-192-0-2-10") and quiet == ""
    assert "host restarted 3x, last:" in red and "2 earlier" in red


@pytest.mark.parametrize("facts", [CRASHED, {"shutdown": "clean", "by": "not recorded (no event 1074 before it)"},
                                   {"shutdown": "unknown", "by": "not readable"}, {}])
def test_a_test_host_that_crashed_or_whose_restart_nobody_asked_for_is_red(node, facts):
    node.restart(SANDBOX, 600, **ASKED)
    node.restart(SANDBOX, 100, **facts)
    red, quiet = node.block()
    assert SANDBOX in red and quiet == "", "one of its restarts is news, so the server is"


def test_an_instance_that_came_up_with_its_hosts_asked_restart_is_part_of_it(node):
    node.restart(SANDBOX, 101, **ASKED)
    node.restart(SANDBOX, 100, kind="instance", shutdown="unknown", with_host_start="yes")
    red, quiet = node.block()
    assert red == "" and "host restarted 1x" in quiet


def test_an_instance_that_restarted_alone_and_does_not_say_how_is_red(node):
    node.restart(SANDBOX, 100, kind="instance", shutdown="unknown", with_host_start="no")
    assert SANDBOX in node.block()[0]


@pytest.mark.parametrize("stated", [{}, {"restart_notice_quiet_environments": []}, {"restart_notice_quiet_environments": ["lab"]}])
def test_which_environments_are_quiet_is_the_nodes_to_say(node, stated):
    node.restart(SANDBOX, 100, **ASKED)
    node.config(restart_notice_hours=24, **stated)
    assert SANDBOX in node.block()[0]


def test_each_servers_own_page_draws_its_own_block_the_same_way(node):
    node.restart(SANDBOX, 100, **ASKED)
    node.restart(PRODUCTION, 90, **ASKED)
    blocks = restart_notice.server_restart_blocks()
    assert blocks[SANDBOX].startswith("<details") and 'role="alert"' not in blocks[SANDBOX]
    assert 'role="alert"' in blocks[PRODUCTION] and SANDBOX not in blocks[PRODUCTION]


def test_the_chat_is_told_as_before(node):
    """The operator, 2026-12-11: every reboot is critical."""
    row = node.restart(SANDBOX, 100, **ASKED)
    assert restart_events.telegram_text(server_id=SANDBOX, ip="", new_rows=[row]).startswith(f"CRITICAL HOST RESTARTED: {SANDBOX}")


def test_an_upgraded_node_gets_the_shipped_environments_and_keeps_its_own_answer(tmp_path):
    path = tmp_path / "reports_config.json"
    request = {"data_dir": str(tmp_path), "dry_run": False, "steps": ["report-texts"]}
    path.write_text(json.dumps({"restart_notice_hours": 24, "reports": []}), encoding="utf-8")
    config_upgrade.upgrade(request)
    assert json.loads(path.read_text(encoding="utf-8"))["restart_notice_quiet_environments"] == QUIET
    path.write_text(json.dumps({"restart_notice_hours": 24, "restart_notice_quiet_environments": [], "reports": []}), encoding="utf-8")
    config_upgrade.upgrade(request)
    assert json.loads(path.read_text(encoding="utf-8"))["restart_notice_quiet_environments"] == []
