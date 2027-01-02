"""``upgrade-config`` holds the lock of the files the bot and the console change (R5-13), and states the bot's history command (R5-16).

It read a file, worked and wrote it with no lock: a level given between the two was put back to what the step had read.
"""

from __future__ import annotations

import json
import threading

import pytest

from dbabrain.common import config_upgrade, scaffold
from dbabrain.lib import earlier_defaults
from dbabrain.lib.file_lock import FileLock, LockHeld

SHIPPED = scaffold.packaged_default("data/telegram_support_commands.json")


def _history(of):
    return next(record["action_config"] for record in of["telegram_support_commands"]
                if "metric-history-report" in (record.get("action_config") or {}).get("command_argv", []))


def _older():
    """The command as 2.10 shipped it: no largest number, in the bot's own pass."""
    record = {"command_id": 6, "command_text": "spbot_report_metric_history", "command_type": 2, "action_type": "cli_execute",
              "action_config": json.loads(json.dumps(_history(SHIPPED)))}
    for field in ("background", "detached", "startup_grace_seconds", "timeout_seconds", "success_output_contains", "timeout_text"):
        del record["action_config"][field]
    del record["action_config"]["parameters"][2]["maximum"]
    return {"telegram_support_commands": [record]}


def _node(tmp_path, document):
    path = tmp_path / "data" / "telegram_support_commands.json"
    path.parent.mkdir()
    path.write_text(json.dumps(document, indent=4) + "\n", "utf-8")
    return path


def _upgrade(path, dry_run=False):
    return config_upgrade.upgrade({"data_dir": str(path.parent), "dry_run": dry_run, "steps": ["metric-history-limit"]})


def test_a_change_made_while_it_runs_waits_for_it_and_is_kept(tmp_path, monkeypatch):
    path = _node(tmp_path, _older())
    state = earlier_defaults.state_metric_history_limit
    done = []

    def level_given():
        with FileLock(path):
            document = json.loads(path.read_text("utf-8"))
            document["telegram_support_commands"][0]["command_type"] = 99
            path.write_text(json.dumps(document), "utf-8")
        done.append(True)

    def in_the_middle(document, shipped):
        thread = threading.Thread(target=level_given)
        thread.start()
        thread.join(0.3)
        assert not done, "the file is read and not yet written: whoever changes it waits"
        threads.append(thread)
        return state(document, shipped)

    threads = []
    monkeypatch.setattr(earlier_defaults, "state_metric_history_limit", in_the_middle)
    _upgrade(path)
    threads[0].join(10)
    [record] = json.loads(path.read_text("utf-8"))["telegram_support_commands"]
    assert record["command_type"] == 99 and record["action_config"]["parameters"][2]["maximum"] == 720


def test_a_plan_holds_nothing_and_makes_no_lock_file(tmp_path):
    path = _node(tmp_path, _older())
    with FileLock(path):
        _upgrade(path, dry_run=True)
    assert sorted(item.name for item in path.parent.iterdir() if "users" in item.name or "groups" in item.name) == []


def test_every_file_with_a_lock_of_its_own_is_held(tmp_path, monkeypatch):
    path = _node(tmp_path, _older())
    for name in config_upgrade.LOCKED_FILES:
        if name != path.name:
            (path.parent / name).write_text("{}\n", "utf-8")
    held = []

    def look(root, request):
        for name in config_upgrade.LOCKED_FILES:
            with pytest.raises(LockHeld), FileLock(root / name, wait=False):
                pass
            held.append(name)
        return "", {}

    monkeypatch.setattr(config_upgrade, "_upgrade", look)
    _upgrade(path)
    assert held == list(config_upgrade.LOCKED_FILES)


def test_the_history_command_of_an_earlier_version_is_given_the_shipped_limit_and_run(tmp_path):
    path = _node(tmp_path, _older())
    _upgrade(path)
    [record] = json.loads(path.read_text("utf-8"))["telegram_support_commands"]
    assert record["action_config"] == _history(SHIPPED)
    _message, again = _upgrade(path)
    assert again["steps"][0]["records_changed"] == 0


def test_what_the_node_states_itself_is_kept(tmp_path):
    document = _older()
    config = document["telegram_support_commands"][0]["action_config"]
    config["background"] = False
    config["parameters"][2]["maximum"] = 24
    path = _node(tmp_path, document)
    _upgrade(path)
    assert json.loads(path.read_text("utf-8")) == document


def test_a_build_that_ships_no_limit_is_said_and_nothing_is_written():
    document = _older()
    before = json.dumps(document)
    with pytest.raises(ValueError, match="this build is broken"):
        earlier_defaults.state_metric_history_limit(document, _older())
    assert json.dumps(document) == before
