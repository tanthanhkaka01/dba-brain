"""`upgrade-config` states how large a result a SQL task's run keeps in its row (`stored-result`).

A result had no limit until 2.9, so there is no number a node ran on: the step writes the shipped file's into
``sql_targets.json`` and says so. A node that chose its own keeps it, 0 included - it means that no result is kept. Until the
step has run no SQL task starts, and the refusal names the field and the step.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import shipped_config

from dbabrain.common import config_upgrade, scaffold
from dbabrain.sql_tasks import runner

SHIPPED = scaffold.EMPTY_SQL_TARGETS["stored_result"]
TARGETS = [{"sql_id": 1, "target_no": 1}, {"sql_id": 2, "target_no": 1}]


def _node(tmp_path: Path, **stated) -> Path:
    path = tmp_path / "sql_targets.json"
    path.write_text(json.dumps({"notes": ["the estate's own"], **stated, "sql_targets": TARGETS}, indent=4) + "\n",
                    encoding="utf-8")
    return path


def _upgrade(path: Path, *, dry_run: bool = False) -> dict:
    _message, answer = config_upgrade.upgrade({"data_dir": str(path.parent), "dry_run": dry_run, "steps": ["stored-result"]})
    return answer["steps"][0]


@pytest.mark.parametrize("stated", [{}, {"stored_result": {}}], ids=["no block", "a block without the number"])
def test_a_node_that_states_none_is_given_the_shipped_number_and_nothing_else_changes(tmp_path, stated) -> None:
    path = _node(tmp_path, **stated)

    (change,) = _upgrade(path)["files"][0]["changes"]

    assert change["field"] == "max_bytes" and "as the shipped file states it" in change["value"]
    after = json.loads(path.read_text(encoding="utf-8"))
    assert after == {"notes": ["the estate's own"], "stored_result": SHIPPED, "sql_targets": TARGETS}
    assert list(after) == ["notes", "stored_result", "sql_targets"], "above the targets, where a person sees it"
    assert _upgrade(path)["records_changed"] == 0, "a second run writes nothing"


@pytest.mark.parametrize("own", [0, SHIPPED["max_bytes"] * 2])
def test_a_nodes_own_number_is_kept(tmp_path, own) -> None:
    path = _node(tmp_path, stored_result={"max_bytes": own})
    before = path.read_bytes()
    assert _upgrade(path)["records_changed"] == 0
    assert path.read_bytes() == before


def test_a_plan_says_the_number_and_writes_nothing(tmp_path) -> None:
    path = _node(tmp_path)
    before = path.read_bytes()
    assert _upgrade(path, dry_run=True)["records_changed"] == 1
    assert path.read_bytes() == before


def test_a_block_that_is_no_object_is_left_for_the_check_to_name(tmp_path) -> None:
    path = _node(tmp_path, stored_result=65536)
    assert _upgrade(path)["records_changed"] == 0
    assert json.loads(path.read_text(encoding="utf-8"))["stored_result"] == 65536


def test_the_run_reads_what_the_step_wrote_and_what_init_and_the_example_state(tmp_path) -> None:
    """Three places write the number and one reads it: a name spelled two ways would refuse every run after the upgrade."""
    path = _node(tmp_path)
    path.write_text(json.dumps({"sql_targets": []}), encoding="utf-8")
    _upgrade(path)
    assert runner.load_stored_result_max_bytes(path) == SHIPPED["max_bytes"]

    path.write_text(json.dumps(scaffold.EMPTY_SQL_TARGETS), encoding="utf-8")
    assert runner.load_stored_result_max_bytes(path) == SHIPPED["max_bytes"]

    path.write_bytes(shipped_config("sql_targets.example.json").read_bytes())
    assert runner.load_stored_result_max_bytes(path) == SHIPPED["max_bytes"]
    assert "stored-result" in config_upgrade.STEPS and "stored-result" in config_upgrade.USAGE
