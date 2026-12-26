"""An upgrade keeps what a node states, loses nothing when it is stopped, and says which file it could not read.

Every deploy runs ``upgrade-config``, every step of it, and nobody is asked. Three things went wrong there:

* a value the node stated was changed whenever it equalled what an earlier version had shipped. That a value was left and not
  chosen cannot be seen on it, so whoever chose that very one had it changed again at each deploy;
* a fact moving from one file to another was taken off the first before it stood in the second, so a disk that filled between
  the two lost it, and the next run found nothing to move;
* a file that was no readable JSON stopped the run with a line and a column and no name, after other files had been written -
  or was passed over without a word; and *not written* was said of files that had been.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from dbabrain.common import config_upgrade, scaffold

SHIPPED = {item["metric_code"]: item for item in scaffold.packaged_catalogue()["metrics"]}
BACKUP, POSTGRES = "BACKUP_LAST_RESULT", "POSTGRES_BACKUP_LAST_RESULT"


def _write(root: Path, name: str, document) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(json.dumps(document, indent=2), encoding="utf-8")


def _read(root: Path, name: str):
    return json.loads((root / name).read_text(encoding="utf-8"))


@pytest.fixture
def node(tmp_path) -> Path:
    """This version's own files, with the values an earlier one shipped stated in them."""
    root = tmp_path / "data"
    _write(root, "app_commands.json", {"app_commands": [
        {"app_command_id": "APP-REPORTS-CREATE", "run_mode": "sync", "max_parallel": 1}]})
    metrics = [copy.deepcopy(SHIPPED[code]) for code in (BACKUP, POSTGRES)]
    metrics[0]["time_window"]["repeat_interval"] = 7200
    metrics[1]["time_window"]["repeat_interval"] = 3600
    metrics[1]["collector_env"]["CATALOG_FILE_TYPES"] = "FULL_BASE,INCR_BASE"
    _write(root, "metric_definitions.json", {"collection": scaffold.packaged_catalogue()["collection"], "metrics": metrics})
    return root


def _upgrade(root: Path, **request) -> tuple[str, dict]:
    return config_upgrade.upgrade({"data_dir": str(root), "dry_run": False, **request})


def _stated(root: Path) -> tuple:
    [reports] = _read(root, "app_commands.json")["app_commands"]
    backup, postgres = _read(root, "metric_definitions.json")["metrics"]
    return (reports["run_mode"], reports["max_parallel"], backup["time_window"]["repeat_interval"],
            postgres["time_window"]["repeat_interval"], postgres["collector_env"]["CATALOG_FILE_TYPES"])


EARLIER = ("sync", 1, 7200, 3600, "FULL_BASE,INCR_BASE")
NOW = ("async", 3, SHIPPED[BACKUP]["time_window"]["repeat_interval"], SHIPPED[POSTGRES]["time_window"]["repeat_interval"],
       SHIPPED[POSTGRES]["collector_env"]["CATALOG_FILE_TYPES"])


# ------------------------------------------------------------------------------------------- what a node states
def test_a_value_the_node_states_is_kept_by_every_upgrade_nobody_asked_it_of(node):
    for _deploy in range(2):
        _upgrade(node)
        assert _stated(node) == EARLIER


def test_the_answer_offers_the_shipped_value_beside_the_stated_one_and_says_how_to_take_it(node):
    message, answer = _upgrade(node)

    offers = {(step["step"], offer["field"]): (offer["stated"], offer["value"])
              for step in answer["steps"] for item in step["files"] for offer in item.get("offers") or []
              if "POSTGRES" not in offer["where"] or offer["field"] != "repeat_interval"}
    assert offers == {
        ("reports-async", "run_mode"): ("sync, max_parallel 1", "async, max_parallel 3"),
        ("backup-evidence", "repeat_interval"): ("7200", f"{NOW[2]} (the shipped value)"),
        ("backup-evidence", "CATALOG_FILE_TYPES"): (EARLIER[4], f"{NOW[4]} (the shipped value)")}
    assert "4 value(s) this node states are kept" in message
    assert '{"steps": ["backup-evidence", "reports-async"], "dry_run": false}' in message


def test_a_step_named_by_a_person_takes_the_shipped_values(node):
    message, _answer = _upgrade(node, steps=["reports-async", "backup-evidence"])

    assert _stated(node) == NOW and "are kept" not in message


def test_an_offer_alone_writes_no_file_and_counts_no_change(node):
    for _run in range(2):  # a store_config.json made by the first is stated whole by the second
        _upgrade(node)
    before = {path.name: path.read_bytes() for path in node.glob("*.json")}

    _message, answer = _upgrade(node)

    steps = {step["step"]: step for step in answer["steps"]}
    assert [steps[name]["records_changed"] for name in ("reports-async", "backup-evidence")] == [0, 0]
    assert {path.name: path.read_bytes() for path in node.glob("*.json")} == before


# ------------------------------------------------------------------------------------------- a run that is stopped
def _stopped_at(monkeypatch, name: str):
    """The disk is full when ``name`` is written, once."""
    write, full = config_upgrade.atomic_write_text, [True]

    def one(path, text, *args, **kwargs):
        if Path(path).name == name and full:
            full.pop()
            raise OSError(28, "No space left on device")
        return write(path, text, *args, **kwargs)

    monkeypatch.setattr(config_upgrade, "atomic_write_text", one)


@pytest.mark.parametrize("full", ["db_instances.json", "restore_config.json"])
def test_a_fact_on_its_way_between_two_files_is_there_after_a_stop_and_moved_by_the_next_run(tmp_path, monkeypatch, full):
    root = tmp_path / "data"
    _write(root, "restore_config.json", {"backup_restore": {"restores": [
        {"restore_id": "R1", "target_server_id": "ACME-ORA", "env": {"ORACLE_HOME": "/u01/dbhome_1"}}]}})
    _write(root, "db_instances.json", {"db_instances": [{"server_id": "ACME-ORA", "db_type": "oracle"}]})
    _stopped_at(monkeypatch, full)

    with pytest.raises(OSError):
        _upgrade(root, steps=["instance-facts"])
    held = [name for name in ("restore_config.json", "db_instances.json") if "/u01/dbhome_1" in (root / name).read_text("utf-8")]
    _upgrade(root, steps=["instance-facts"])

    assert held, "the fact stood in neither file"
    assert _read(root, "db_instances.json")["db_instances"][0]["oracle_home"] == "/u01/dbhome_1"
    assert "/u01/dbhome_1" not in (root / "restore_config.json").read_text("utf-8")


@pytest.mark.parametrize("full", ["reports_config.json", "webhost_config.json", "app_commands.json"])
def test_the_inventory_app_becomes_a_report_in_all_its_files_after_a_stop_at_any_of_them(tmp_path, monkeypatch, full):
    root = tmp_path / "data"
    step = "inventory-into-reports"
    _write(root, "app_commands.json", {"app_commands": [
        {"app_code": config_upgrade.INVENTORY_APP, "active": True, "command_text": "x --days 2", "time_window": {}},
        {"app_code": config_upgrade.REPORTS_APP, "active": True, "command_text": "y", "time_window": {}}]})
    _write(root, "reports_config.json", {"reports": []})
    _write(root, "webhost_config.json", {"apps": [{"app_command_ids": [config_upgrade.INVENTORY_APP, "OTHER"]}]})
    _stopped_at(monkeypatch, full)

    with pytest.raises(OSError):
        _upgrade(root, steps=[step])
    _upgrade(root, steps=[step])

    assert [row["app_code"] for row in _read(root, "app_commands.json")["app_commands"]] == [config_upgrade.REPORTS_APP]
    assert [row["report_code"] for row in _read(root, "reports_config.json")["reports"]] == [config_upgrade.INVENTORY_REPORT]
    assert _read(root, "webhost_config.json")["apps"][0]["app_command_ids"] == ["OTHER"]


# ------------------------------------------------------------------------------------------- what the answer says
@pytest.mark.parametrize("dry_run", [True, False])
def test_files_that_are_no_json_are_named_together_and_nothing_is_written(node, dry_run):
    (node / "sla_policies.json").write_text('{"a": [', encoding="utf-8")
    (node / "restore_config.example.json").write_text("not json", encoding="utf-8")
    before = {path.name: path.read_bytes() for path in node.glob("*.json")}

    with pytest.raises(ValueError, match="2 file.s. of .* are no readable JSON: restore_config.example.json .*sla_policies.json .*"
                                         "Nothing was written"):
        _upgrade(node, dry_run=dry_run)

    assert {path.name: path.read_bytes() for path in node.glob("*.json")} == before


def test_a_broken_reference_file_is_replaced_and_stops_nothing(node):
    """It is this version's own text, the same on every node: the first step writes it again."""
    (node / "shared_config_objects.json").write_text('{"a": [', encoding="utf-8")
    _upgrade(node)
    assert _read(node, "shared_config_objects.json") == _read(config_upgrade.PACKAGED_CATALOGUE, "shared_config_objects.json")


def test_a_conflict_says_which_file_was_left_and_which_was_written_without_it(tmp_path):
    root = tmp_path / "data"
    _write(root, "ai_assist.json", {"chat_ids": ["-1"], "telegram_chat": "ai_assist"})
    _write(root, "telegram_groups.json", {"telegram_groups": [{"group_id": "-1", "notify_level": "critical"}]})
    _write(root, "restore_config.json", {"backup_restore": {"restores": [
        {"restore_id": "R1", "server_id": "A", "source": {"id": "B"}}]}})

    message, _answer = _upgrade(root, steps=["restore-machine-ids", "stated-ai-assist"])

    assert "2 CONFLICT(S) - not written: restore_config.json (restore-machine-ids); written, without what is in conflict: " \
           "ai_assist.json (stated-ai-assist)" in message
    assert "chat_ids" not in _read(root, "ai_assist.json") and _read(root, "restore_config.json")["backup_restore"]["restores"][0]["source"]
