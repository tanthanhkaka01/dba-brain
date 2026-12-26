"""`upgrade-config` writes no age for SQL task runs: how long a run stays in ``sql_runs`` is the node's to say.

The other fields a version brings are written at what the node ran on until then. What a node ran on here is *for ever*, and no
number says that. So the upgrade leaves the field out, no run moves, and the daemon names the field once; a new node is given 90
days, in seconds.
"""

from __future__ import annotations

import json

from conftest import shipped_config

from dbabrain.common import config_upgrade, scaffold

FIELD = "sql_runs_archive_after_seconds"


def test_a_node_that_states_no_age_still_states_none_after_every_step(tmp_path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    own = {name: value for name, value in scaffold.SQLITE_STORE.items() if name not in (FIELD, "job_runs_archive_after_seconds")}
    (data / "store_config.json").write_text(json.dumps(own, indent=2), encoding="utf-8")

    config_upgrade.upgrade({"data_dir": str(data), "dry_run": False})

    after = json.loads((data / "store_config.json").read_text(encoding="utf-8"))
    assert FIELD not in after
    assert "job_runs_archive_after_seconds" in after, "the upgrade ran: this one it writes, at what the node ran on"


def test_a_nodes_own_age_is_kept(tmp_path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / "store_config.json").write_text(json.dumps({**scaffold.SQLITE_STORE, FIELD: 86400}, indent=2), encoding="utf-8")

    config_upgrade.upgrade({"data_dir": str(data), "dry_run": False})

    assert json.loads((data / "store_config.json").read_text(encoding="utf-8"))[FIELD] == 86400


def test_a_new_node_and_the_example_state_the_same_age() -> None:
    example = json.loads(shipped_config("store_config.example.json").read_text(encoding="utf-8-sig"))
    assert example[FIELD] == scaffold.SQLITE_STORE[FIELD] == 90 * 86400
