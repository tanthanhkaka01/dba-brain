"""`upgrade-config` states how long a level given to a Telegram username waits (`pending-level-limit`).

Such a level waited without an end until this version, so there is no number a node ran on: the step writes the shipped
file's, and says so. A node that chose its own keeps it. Until the step has run, no level is given to a username - the
refusal names the field - and the code of an earlier version refuses the whole file for the field it does not know, so the
code goes to a node first.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import shipped_config

from dbabrain.common import config_upgrade, scaffold
from dbabrain.lib import earlier_defaults

FIELD = "pending_level_seconds"
SHIPPED = scaffold.TELEGRAM_CONFIG[FIELD]


def _node(tmp_path: Path, **stated) -> Path:
    path = tmp_path / "telegram_config.json"
    path.write_text(json.dumps({"enabled": True, "update_offset": 7, **stated}, indent=2) + "\n", encoding="utf-8")
    return path


def _upgrade(path: Path, *, dry_run: bool = False) -> dict:
    _message, answer = config_upgrade.upgrade({"data_dir": str(path.parent), "dry_run": dry_run, "steps": ["pending-level-limit"]})
    return answer["steps"][0]


def test_a_node_that_states_none_is_given_the_shipped_number_and_nothing_else_changes(tmp_path) -> None:
    path = _node(tmp_path)

    (change,) = _upgrade(path)["files"][0]["changes"]

    assert change["field"] == FIELD and "as the shipped file states it" in change["value"]
    assert json.loads(path.read_text(encoding="utf-8")) == {"enabled": True, "update_offset": 7, FIELD: SHIPPED}
    assert _upgrade(path)["records_changed"] == 0, "a second run writes nothing"


def test_a_nodes_own_number_is_kept(tmp_path) -> None:
    path = _node(tmp_path, **{FIELD: SHIPPED + 1})
    assert _upgrade(path)["records_changed"] == 0
    assert json.loads(path.read_text(encoding="utf-8"))[FIELD] == SHIPPED + 1


def test_a_plan_says_the_number_and_writes_nothing(tmp_path) -> None:
    path = _node(tmp_path)
    before = path.read_bytes()
    assert _upgrade(path, dry_run=True)["records_changed"] == 1
    assert path.read_bytes() == before


def test_a_build_that_ships_no_number_is_said_and_nothing_is_written() -> None:
    node = {"enabled": True}
    with pytest.raises(ValueError, match=f"states no {FIELD}.*broken"):
        earlier_defaults.state_pending_level_limit(node, {})
    assert node == {"enabled": True}


def test_what_init_writes_and_the_example_state_the_same_number() -> None:
    assert json.loads(shipped_config("telegram_config.json").read_text(encoding="utf-8-sig"))[FIELD] == SHIPPED
    assert "pending-level-limit" in config_upgrade.STEPS and "pending-level-limit" in config_upgrade.USAGE
