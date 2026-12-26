"""`upgrade-config` states what 2.8 held in the code: how long a service may leave, and whose the node's own servers are.

Two numbers and rules a node ran on with nothing in its files saying so. The daemon gave every process it stopped five seconds:
`service_leave_seconds` of the scheduler's lease is written as that, and a daemon whose block leaves it out does not start - so a
node carried forward without the step would schedule nothing. Over MCP the node's own servers were the admin's alone:
`store_admin_only` is written true, so nobody gains the store by an upgrade. What a node states itself is kept, both ways.
"""

import json

import pytest

from dbabrain.common import config_upgrade
from dbabrain.lib.json_io import load_json_file
from dbabrain.lib import earlier_defaults, scheduler_lease
from dbabrain.lib import mcp_users as U

BLOCK = {"lease_seconds": 60, "renew_seconds": 10, "handover_wait_seconds": 1800}


def _upgrade(tmp_path, step, name, document=None, *, dry_run=False):
    path = tmp_path / name
    if document is not None:
        path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    _message, answer = config_upgrade.upgrade({"data_dir": str(tmp_path), "dry_run": dry_run, "steps": [step]})
    return answer["steps"][0], json.loads(path.read_text(encoding="utf-8"))


def test_a_block_that_leaves_it_out_is_given_what_the_daemon_went_by_and_then_loads(tmp_path):
    with pytest.raises(scheduler_lease.LeaseConfigInvalid, match="service_leave_seconds is not stated.*service-leave"):
        scheduler_lease.require(scheduler_lease.parse_settings(BLOCK, source="store_config.json"), source="store_config.json")

    step, after = _upgrade(tmp_path, "service-leave", "store_config.json", {"backend": "sqlite", "scheduler_lease": BLOCK})

    assert after == {"backend": "sqlite", "scheduler_lease": {**BLOCK, "service_leave_seconds": 5}}
    assert "the shipped file states 120" in step["files"][0]["changes"][0]["value"], "the admin reads that more would cut no call"
    assert scheduler_lease.parse_settings(after["scheduler_lease"], source="x").service_leave_seconds == 5
    assert _upgrade(tmp_path, "service-leave", "store_config.json")[0]["records_changed"] == 0, "a second run writes nothing"


@pytest.mark.parametrize("document", [{"scheduler_lease": {**BLOCK, "service_leave_seconds": 0}}, {"backend": "sqlite"}],
                         ids=["a node that stated its own", "a node with no lease, which another step gives whole"])
def test_what_is_not_this_steps_to_write_is_left(tmp_path, document):
    step, after = _upgrade(tmp_path, "service-leave", "store_config.json", document)

    assert step["records_changed"] == 0 and after == document


def test_a_plan_writes_nothing(tmp_path):
    step, after = _upgrade(tmp_path, "service-leave", "store_config.json", {"scheduler_lease": dict(BLOCK)}, dry_run=True)

    assert step["records_changed"] == 1 and after == {"scheduler_lease": BLOCK}


def test_the_step_is_one_of_an_upgrade_and_is_told_of():
    assert "service-leave" in config_upgrade.STEPS and "service-leave" in config_upgrade.USAGE
    assert config_upgrade.STEPS.index("scheduler-lease") < config_upgrade.STEPS.index("service-leave"), "the block whole, where there is none"
    assert earlier_defaults.SERVICE_LEAVE_SECONDS_UNTIL_2_8 == 5


def test_no_tool_is_told_of_until_the_node_names_one(tmp_path):
    shipped = {**config_upgrade.mcp_tools_rules.DEFAULTS, **config_upgrade._shipped_relay_fields()}
    of_2_8 = {name: value for name, value in shipped.items() if name != "notice_tools"}

    step, after = _upgrade(tmp_path, "stated-mcp-tools", "mcp_tools.json", of_2_8)

    assert [change["field"] for change in step["files"][0]["changes"]] == ["notice_tools"]
    assert after == {**of_2_8, "notice_tools": []}
    named = {**shipped, "notice_tools": ["manage-host"]}
    assert _upgrade(tmp_path, "stated-mcp-tools", "mcp_tools.json", named)[1]["notice_tools"] == ["manage-host"]


def test_the_nodes_own_servers_stay_the_admins_over_mcp(tmp_path):
    shipped = {**config_upgrade.mcp_tools_rules.DEFAULTS, **config_upgrade._shipped_relay_fields()}
    of_2_8 = {name: value for name, value in shipped.items() if name != "store_admin_only"}

    step, after = _upgrade(tmp_path, "stated-mcp-tools", "mcp_tools.json", of_2_8)

    assert [change["field"] for change in step["files"][0]["changes"]] == ["store_admin_only"]
    assert after == {**of_2_8, "store_admin_only": True}
    assert U.parse_relay_settings(after).store_admin_only is True
    assert _upgrade(tmp_path, "stated-mcp-tools", "mcp_tools.json", {**shipped, "store_admin_only": False})[1]["store_admin_only"] is False


def test_a_file_from_before_is_still_read_by_everything_but_the_daemon(tmp_path):
    """The new version opens the store with the node's file before `upgrade-config` has written to it: a deploy reads the
    store's own steps first. A field every reader required stopped it there, at a node nothing was wrong with."""
    path = tmp_path / "store_config.json"
    path.write_text(json.dumps({"backend": "sqlite", "scheduler_lease": BLOCK}), encoding="utf-8")

    settings = scheduler_lease.parse_settings(load_json_file(path)["scheduler_lease"], source=path.name)

    assert settings.lease_seconds == BLOCK["lease_seconds"] and settings.service_leave_seconds is None
    with pytest.raises(scheduler_lease.LeaseConfigInvalid, match="service_leave_seconds is not stated"):
        scheduler_lease.require(settings, source=path.name)
