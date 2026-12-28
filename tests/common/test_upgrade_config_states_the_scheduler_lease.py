"""`upgrade-config` states the scheduler lease, and where each app command runs, on a node from before 2.7.

Since 2.7 (item 2.7.0.20) a daemon schedules only while its node holds the lease in the store, and a
daemon whose `store_config.json` states no `scheduler_lease` block **refuses to start** - no number of
the lease lives in the code, so there is nothing it could run on instead. Every app command states
`on_standby` and `beside_another_node`, and a record that leaves one out is not scheduled. Both are
right for a node that was installed on purpose; both would stop a node that was merely upgraded.

So the step `scheduler-lease` writes them: the block with the three numbers the operator chose on
2026-12-22 (60 s lease, reported every 10 s, 30 minutes for a node that lost the lease to finish its
runs), and each command's placement - the shipped one for a shipped command, "the lease holder alone,
never beside another node's run" for a command the node made, which cannot start anything twice. A node
that already states a value keeps it, a plan writes nothing, and a second run finds nothing to state.

The single-node estate is the case that matters most: after this step its daemon takes the lease and
schedules exactly what it scheduled the day before.
"""

from __future__ import annotations

import json

from dbabrain.common import config_upgrade
from dbabrain.lib import app_schedule
from dbabrain.lib import scheduler_lease as rule


def _data_dir(tmp_path, *, store=None, commands=None):
    data = tmp_path / "data"
    data.mkdir()
    (data / "store_config.json").write_text(json.dumps({"backend": "sqlite", **(store or {})}, indent=2) + "\n",
                                            encoding="utf-8")
    if commands is not None:
        (data / "app_commands.json").write_text(json.dumps({"app_commands": commands}, indent=2) + "\n",
                                                encoding="utf-8")
    return data


def _upgrade(data, *, dry_run=False):
    return config_upgrade.upgrade({"data_dir": str(data), "dry_run": dry_run, "steps": ["scheduler-lease"]})


def _read(data, name):
    return json.loads((data / name).read_text(encoding="utf-8"))


def _command(command_id, **more):
    return {"app_command_id": command_id, "app_code": command_id, "command_text": "python -m x", "active": True,
            "run_mode": "sync", "max_parallel": 1, "time_window": {"repeat_interval": 60, "timeout": 120},
            "note": "", **more}


def test_the_upgrade_writes_the_three_numbers_of_the_lease_and_says_so(tmp_path):
    data = _data_dir(tmp_path)

    _message, answer = _upgrade(data)

    assert _read(data, "store_config.json")["scheduler_lease"] == {
        "lease_seconds": 60, "renew_seconds": 10, "handover_wait_seconds": 1800, "service_leave_seconds": 120, "held_runs_again_seconds": 900}
    (step,) = answer["steps"]
    changes = [change for one in step["files"] for change in one["changes"]]
    assert [change["field"] for change in changes] == ["scheduler_lease"]
    assert "on one node it takes the lease and schedules as before" in changes[0]["value"]


def test_what_it_writes_is_a_block_the_daemon_accepts(tmp_path):
    data = _data_dir(tmp_path)

    _upgrade(data)

    settings = rule.parse_settings(_read(data, "store_config.json")["scheduler_lease"], source="store_config.json")
    assert settings.own_view_seconds == 50


def test_a_node_that_states_its_own_lease_keeps_it_whole(tmp_path):
    own = {"lease_seconds": 120, "renew_seconds": 20, "handover_wait_seconds": 600, "service_leave_seconds": 60}
    data = _data_dir(tmp_path, store={"scheduler_lease": own})

    _message, answer = _upgrade(data)

    assert answer["records_changed"] == 0
    assert _read(data, "store_config.json")["scheduler_lease"] == own


def test_a_block_half_stated_is_left_for_the_daemon_to_refuse_never_completed(tmp_path):
    """Filling in the rest would be a default standing in for a field somebody left out."""
    data = _data_dir(tmp_path, store={"scheduler_lease": {"lease_seconds": 120}})

    _upgrade(data)

    assert _read(data, "store_config.json")["scheduler_lease"] == {"lease_seconds": 120}


def test_each_shipped_command_is_given_its_shipped_placement_after_max_parallel(tmp_path):
    data = _data_dir(tmp_path, commands=[_command("APP-WEBHOST"), _command("APP-METRICS"),
                                         _command("APP-BACKUP-RESTORE"), _command("APP-TELEGRAM")])

    _upgrade(data)

    stated = {record["app_command_id"]: (record["on_standby"], record["beside_another_node"])
              for record in _read(data, "app_commands.json")["app_commands"]}
    assert stated == {"APP-WEBHOST": (True, False), "APP-METRICS": (False, True),
                      "APP-BACKUP-RESTORE": (False, True), "APP-TELEGRAM": (False, False)}
    first = _read(data, "app_commands.json")["app_commands"][0]
    fields = list(first)
    assert fields[fields.index("max_parallel") + 1:fields.index("max_parallel") + 3] == [
        "on_standby", "beside_another_node"], "where the shipped files state them, so a diff reads alike"


def test_a_command_the_node_made_runs_on_the_lease_holder_alone_and_its_owner_is_told(tmp_path):
    data = _data_dir(tmp_path, commands=[_command("APP-NIGHTLY-EXPORT")])

    _message, answer = _upgrade(data)

    (record,) = _read(data, "app_commands.json")["app_commands"]
    assert (record["on_standby"], record["beside_another_node"]) == (False, False)
    changes = [change for step in answer["steps"] for one in step["files"] for change in one["changes"]
               if change.get("where", "").endswith("APP-NIGHTLY-EXPORT") or "APP-NIGHTLY-EXPORT" in str(change)]
    assert changes and any("not a shipped command" in change["value"] for change in changes)


def test_a_placement_the_node_already_states_is_kept(tmp_path):
    data = _data_dir(tmp_path, commands=[_command("APP-METRICS", on_standby=True, beside_another_node=True)])

    _upgrade(data)

    (record,) = _read(data, "app_commands.json")["app_commands"]
    assert (record["on_standby"], record["beside_another_node"]) == (True, True)


def test_after_the_step_no_command_leaves_its_placement_out(tmp_path):
    data = _data_dir(tmp_path, commands=[_command("APP-WEBHOST"), _command("APP-MINE")])

    _upgrade(data)

    for record in _read(data, "app_commands.json")["app_commands"]:
        command, _warnings = app_schedule.parse_app_command(record, log_scope="app")
        assert command.placement_unstated == ()


def test_a_plan_writes_nothing_and_a_second_run_finds_nothing_to_state(tmp_path):
    data = _data_dir(tmp_path, commands=[_command("APP-METRICS")])
    before = {name: (data / name).read_bytes() for name in ("store_config.json", "app_commands.json")}

    _message, plan = _upgrade(data, dry_run=True)

    assert plan["records_changed"] == 3, "the block, and the two fields of the one command"
    assert before == {name: (data / name).read_bytes() for name in before}

    _upgrade(data)
    _message, again = _upgrade(data)
    assert again["records_changed"] == 0


def test_a_node_without_app_commands_is_given_the_block_alone(tmp_path):
    data = _data_dir(tmp_path)

    _message, answer = _upgrade(data)

    assert answer["records_changed"] == 1 and not (data / "app_commands.json").exists()


def test_a_node_that_schedules_on_the_built_in_store_is_given_the_file_holding_the_block_alone(tmp_path):
    """No `store_config.json` at all is a correct install (the built-in SQLite store): its daemon would
    refuse to start for want of a lease, so the file is made - with the block and nothing else in it."""
    data = _data_dir(tmp_path, commands=[_command("APP-METRICS")])
    (data / "store_config.json").unlink()

    _message, plan = _upgrade(data, dry_run=True)
    assert not (data / "store_config.json").exists(), "a plan writes nothing, a new file included"

    _message, answer = _upgrade(data)

    assert _read(data, "store_config.json") == {
        "scheduler_lease": {"lease_seconds": 60, "renew_seconds": 10, "handover_wait_seconds": 1800,
                            "service_leave_seconds": 120, "held_runs_again_seconds": 900}}
    said = [change["value"] for step in answer["steps"] for one in step["files"] for change in one["changes"]
            if change["field"] == "scheduler_lease"]
    assert "the file is new" in said[0]
    assert plan["records_changed"] == answer["records_changed"] == 3


def test_the_step_is_listed_in_the_usage_and_runs_with_every_upgrade():
    assert "scheduler-lease" in config_upgrade.STEPS and "scheduler-lease" in config_upgrade.USAGE
    assert rule.UPGRADE_STEP == "scheduler-lease"


def test_the_shipped_placement_is_read_from_the_shipped_file_itself(tmp_path, monkeypatch):
    """One place states where a shipped command runs: the shipped app_commands.json. A table of it in the
    code would be a second one - and the day the two disagreed, an upgraded node and a new one would run
    the same command in different places."""
    from dbabrain.common import scaffold

    data = _data_dir(tmp_path, commands=[_command("APP-METRICS")])
    monkeypatch.setattr(scaffold, "packaged_default", lambda written_as: {"app_commands": [
        {"app_command_id": "APP-METRICS", "on_standby": True, "beside_another_node": True}]})

    _upgrade(data)

    (metrics,) = _read(data, "app_commands.json")["app_commands"]
    assert (metrics["on_standby"], metrics["beside_another_node"]) == (True, True)


def test_a_package_whose_shipped_commands_cannot_be_read_is_refused_and_nothing_is_written(tmp_path, monkeypatch):
    import pytest

    from dbabrain.common import scaffold

    data = _data_dir(tmp_path, commands=[_command("APP-WEBHOST")])
    before = (data / "app_commands.json").read_bytes(), (data / "store_config.json").read_bytes()
    monkeypatch.setattr(scaffold, "packaged_default", lambda written_as: None)

    with pytest.raises(ValueError) as refused:
        _upgrade(data)

    assert "app_commands.json" in str(refused.value) and "nothing was written" in str(refused.value)
    assert ((data / "app_commands.json").read_bytes(), (data / "store_config.json").read_bytes()) == before, (
        "no placement is written from nothing, and the lease block is not written beside a refusal")
