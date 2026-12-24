"""`upgrade-config` states the `metric-batch` processes a node's collect pass keeps.

Until 2.7.0.34 a pass started a process for every batch, `collection.max_parallel_servers` of them at
once. It now keeps a few and hands them its batches, and how many it keeps, how many batches one
serves before it is ended, how many seconds one is waited for on its way out and - since 2.8 - how many
seconds the process that keeps them goes on from pass to pass are fields the node states: there is no
default in code, and a pass with a batch to run and one of them missing fails by name. So the upgrade
writes them: `batch_workers` as the node's own `max_parallel_servers` (1 where it states none - the serial
pass it ran), so no pass gets narrower by upgrading; the others, which no node ran on, **as the shipped catalog states them** - the step holds no number of its own, and a
shipped catalog that states none is said, never filled in. A node that chose its own keeps it, and a
second run writes nothing.
"""

from __future__ import annotations

import json

import pytest

from dbabrain.common import config_upgrade, scaffold
from dbabrain.lib import earlier_defaults
from dbabrain.metrics.definitions import BatchWorkers, load_batch_workers

#: What the shipped catalog states - the only place the step's two numbers come from.
SHIPPED = scaffold.packaged_catalogue()["collection"]
LIMIT, LEAVE = SHIPPED["batch_worker_max_batches"], SHIPPED["batch_worker_leave_seconds"]
STAYS = SHIPPED["collect_process_seconds"]


def _data_dir(tmp_path, document):
    data = tmp_path / "data"
    data.mkdir()
    (data / "metric_definitions.json").write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return data


def _upgrade(data, *, dry_run=False):
    return config_upgrade.upgrade({"data_dir": str(data), "dry_run": dry_run, "steps": ["batch-workers"]})


def _collection(data):
    return json.loads((data / "metric_definitions.json").read_text(encoding="utf-8"))["collection"]


def test_the_upgrade_writes_as_many_processes_as_the_pass_ran_batches_at_once_and_says_so(tmp_path):
    data = _data_dir(tmp_path, {"collection": {"store_reads_max_reads": 12, "max_parallel_servers": 12}, "metrics": []})

    _message, answer = _upgrade(data)

    assert _collection(data) == {"store_reads_max_reads": 12, "max_parallel_servers": 12, "batch_workers": 12,
                                 "batch_worker_max_batches": LIMIT, "batch_worker_leave_seconds": LEAVE,
                                 "collect_process_seconds": STAYS}
    (step,) = answer["steps"]
    workers, limit, leave, stays = step["files"][0]["changes"]
    assert workers["field"] == "batch_workers" and workers["value"].startswith("12 (its max_parallel_servers")
    assert limit["field"] == "batch_worker_max_batches" and limit["value"].startswith(f"{LIMIT} (")
    assert leave["field"] == "batch_worker_leave_seconds" and leave["value"].startswith(f"{LEAVE} (")
    assert stays["field"] == "collect_process_seconds" and stays["value"].startswith(f"{STAYS} (")
    assert all("as the shipped catalog states it" in change["value"] for change in (limit, leave, stays))
    assert load_batch_workers(data / "metric_definitions.json") == BatchWorkers(
        processes=12, max_batches=LIMIT, leave_seconds=LEAVE, process_seconds=STAYS), "what the step writes is what the pass reads"


def test_a_node_that_states_no_width_gets_the_one_process_of_the_serial_pass_it_ran(tmp_path):
    data = _data_dir(tmp_path, {"metrics": []})

    _message, answer = _upgrade(data)

    assert _collection(data) == {"batch_workers": 1, "batch_worker_max_batches": LIMIT,
                                 "batch_worker_leave_seconds": LEAVE, "collect_process_seconds": STAYS}
    assert "no max_parallel_servers stated" in answer["steps"][0]["files"][0]["changes"][0]["value"]


def test_a_node_that_states_its_own_values_keeps_them(tmp_path):
    own = {"max_parallel_servers": 16, "batch_workers": 4, "batch_worker_max_batches": LIMIT + 50,
           "batch_worker_leave_seconds": LEAVE + 20, "collect_process_seconds": STAYS + 30}
    data = _data_dir(tmp_path, {"collection": dict(own), "metrics": []})

    _message, answer = _upgrade(data)

    assert answer["records_changed"] == 0
    assert _collection(data) == own


def test_a_node_that_states_some_of_them_gets_only_the_others(tmp_path):
    data = _data_dir(tmp_path, {"collection": {"max_parallel_servers": 16, "batch_workers": 4,
                                               "batch_worker_leave_seconds": LEAVE + 20}, "metrics": []})

    _message, answer = _upgrade(data)

    assert _collection(data) == {"max_parallel_servers": 16, "batch_workers": 4,
                                 "batch_worker_leave_seconds": LEAVE + 20, "batch_worker_max_batches": LIMIT,
                                 "collect_process_seconds": STAYS}
    assert [change["field"] for change in answer["steps"][0]["files"][0]["changes"]] == [
        "batch_worker_max_batches", "collect_process_seconds"]


def test_a_node_of_2_7_gets_how_long_its_collect_process_goes_on_and_nothing_else(tmp_path):
    own = {"max_parallel_servers": 16, "batch_workers": 16, "batch_worker_max_batches": 200, "batch_worker_leave_seconds": 5}
    data = _data_dir(tmp_path, {"collection": dict(own), "metrics": []})

    _upgrade(data)

    assert _collection(data) == {**own, "collect_process_seconds": STAYS}


def test_the_numbers_no_node_ran_on_are_the_shipped_catalogs_and_none_is_in_the_step():
    """What the step writes is read from the catalog handed to it - another catalog, other numbers."""
    document = {"collection": {"max_parallel_servers": 3}, "metrics": []}

    earlier_defaults.state_batch_workers(document, {"collection": {"batch_worker_max_batches": 31,
                                                                   "batch_worker_leave_seconds": 17,
                                                                   "collect_process_seconds": 23}})

    assert document["collection"] == {"max_parallel_servers": 3, "batch_workers": 3,
                                      "batch_worker_max_batches": 31, "batch_worker_leave_seconds": 17,
                                      "collect_process_seconds": 23}


@pytest.mark.parametrize("shipped", [None, {}, {"collection": {"batch_worker_max_batches": 31}}])
def test_a_shipped_catalog_that_states_no_value_is_said_and_no_number_is_made_up(shipped):
    document = {"collection": {"max_parallel_servers": 3, "batch_workers": 3}, "metrics": []}

    with pytest.raises(ValueError, match="states no collection.*batch_worker_leave_seconds.*none is made up"):
        earlier_defaults.state_batch_workers(document, shipped)

    assert document == {"collection": {"max_parallel_servers": 3, "batch_workers": 3}, "metrics": []}


def test_a_plan_writes_nothing_and_a_second_run_finds_nothing_to_state(tmp_path):
    data = _data_dir(tmp_path, {"collection": {"max_parallel_servers": 16}, "metrics": []})

    _message, plan = _upgrade(data, dry_run=True)
    assert plan["records_changed"] == 4
    assert "batch_workers" not in (data / "metric_definitions.json").read_text(encoding="utf-8")

    _upgrade(data)
    _message, again = _upgrade(data)
    assert again["records_changed"] == 0


def test_a_collection_that_is_no_object_is_left_as_it_is():
    """The file's reader refuses it; a number is not written into something nothing reads."""
    document = {"collection": "sixteen", "metrics": []}

    assert earlier_defaults.state_batch_workers(document, {"collection": dict(SHIPPED)}) == []
    assert document == {"collection": "sixteen", "metrics": []}


def test_the_step_is_listed_in_the_usage():
    assert "batch-workers" in config_upgrade.STEPS and "batch-workers" in config_upgrade.USAGE
