"""The bot's two report commands take of the node what they need and no more (R5-15, R5-16).

``/spbot_report_inventory`` started a build of every page for each message that asked for one, all writing the same files, and the
inventory itself was written in place. ``/spbot_report_metric_history`` read every row of the window to show 150 of them - 60,000 rows,
66 MB - in the bot's own pass, for any number of hours.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from dbabrain.common import scaffold
from dbabrain.lib import inventory_render, json_io
from dbabrain.reports import cli as reports_cli
from dbabrain.reports import inventory_summary, metrics_reports, service
from dbabrain.telegram import command_cli, command_conversation
from dbabrain.telegram.command_base import SupportCommand, TelegramCommandError


@pytest.fixture
def config(tmp_path):
    return SimpleNamespace(runtime_dir=tmp_path)


def test_a_second_build_is_refused_while_one_runs_and_the_schedule_leaves_it_too(config, monkeypatch):
    built = []

    def build(**asked):
        built.append(asked)
        if len(built) == 1:
            with pytest.raises(service.ReportWorkflowError, match="no second build was started"):
                service.inventory_workflow(sqlite_path="s", config=config, days=7, beauty=1)
            assert metrics_reports._claim_report(metrics_reports._report_claims_dir(config), metrics_reports.INVENTORY_CODE) is False
        return {"status": "SUCCESS"}

    monkeypatch.setattr(inventory_summary, "build_inventory_workflow", build)
    assert service.inventory_workflow(sqlite_path="s", config=config, days=7, beauty=1)["status"] == "SUCCESS"
    assert service.inventory_workflow(sqlite_path="s", config=config, days=7, beauty=1)["status"] == "SUCCESS", "and the claim goes with its build"
    assert len(built) == 2 and built[0]["days"] == 7 and built[0]["beauty"] == 1


def test_a_build_that_fails_leaves_no_claim(config, monkeypatch):
    def build(**_asked):
        raise RuntimeError("the store is gone")

    monkeypatch.setattr(inventory_summary, "build_inventory_workflow", build)
    for _ in range(2):
        with pytest.raises(RuntimeError, match="the store is gone"):
            service.inventory_workflow(sqlite_path="s", config=config)


def test_the_command_line_the_bot_runs_is_the_one_that_claims():
    assert reports_cli.parse_args(["inventory-workflow", "--days", "7", "--beauty", "1"]).report_function is service.inventory_workflow


def test_the_inventory_is_replaced_whole_and_keeps_its_line_ends(tmp_path, monkeypatch):
    path = tmp_path / "database-inventory.json"
    inventory_render._write_inventory(path, {"servers": [{"server_id": "ACME-é"}]})
    written = path.read_bytes()
    assert written.endswith(b"}\r\n") and written.count(b"\r\n") == written.count(b"\n") and json.loads(written.decode("utf-8"))

    def cut(*_args):
        raise OSError("stopped here")

    monkeypatch.setattr(json_io.os, "replace", cut)
    with pytest.raises(OSError, match="stopped here"):
        inventory_render._write_inventory(path, {"servers": []})
    assert path.read_bytes() == written and [item.name for item in tmp_path.iterdir()] == [path.name]


def _hours():
    record = next(record for record in scaffold.packaged_default("data/telegram_support_commands.json")["telegram_support_commands"]
                  if record["command_text"] == "spbot_report_metric_history")
    return record["action_config"], next(item for item in record["action_config"]["parameters"] if item["name"] == "hours")


def test_the_history_command_runs_beside_the_bot_and_states_its_most_hours():
    action, hours = _hours()
    assert action["background"] is True and action["detached"] is True and hours["maximum"] == 720


@pytest.mark.parametrize("asked, taken", [("1", True), ("720", True), ("721", False), ("99999999999999999999", False)])
def test_a_number_of_hours_past_the_stated_one_is_refused_where_it_is_asked_and_where_it_runs(asked, taken, tmp_path):
    action, hours = _hours()
    said = command_conversation.answer_rejection(hours, asked)
    assert (said is None) is taken
    command = SupportCommand(command_id=6, command_text="spbot_report_metric_history", command_type=2, reply_default=0, reply_text="", is_group=1,
                             is_private=1, need_file=0, action_type="cli_execute", action_config=action)
    if taken:
        assert command_cli.cli_action_values(command=command, args=["ACME-1", "SYSTEM_CPU_MEMORY", asked], config_path=str(tmp_path / "config.json"))["hours"] == asked
        return
    assert "720" in said
    with pytest.raises(TelegramCommandError, match="720"):
        command_cli.cli_action_values(command=command, args=["ACME-1", "SYSTEM_CPU_MEMORY", asked], config_path=str(tmp_path / "config.json"))


def test_a_parameter_that_states_no_maximum_has_none_and_a_word_is_no_number():
    assert command_cli.over_maximum({"name": "hours"}, "999999") is None
    assert "whole number" in command_cli.over_maximum({"name": "hours", "maximum": 5}, "many")
