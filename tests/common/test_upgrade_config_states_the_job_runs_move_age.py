"""`upgrade-config` states the move age of `job_runs` that a node ran on before 2.3.

Until 2.3 the daemon moved a `job_runs` row into `job_runs_history` once it was 15 days old - a constant in
`jobs/daemon.py` (audit 2026-12-17, F2). It is the store's field `job_runs_archive_after_seconds` now, and a node that
states none moves nothing. So the upgrade writes the value the node had been running on - 1296000 seconds - and says
so in its answer; a node that chose its own keeps it, and a second run writes nothing.
"""

from __future__ import annotations

import json

from dbabrain.common import config_upgrade


def _data_dir(tmp_path, **fields):
    data = tmp_path / "data"
    data.mkdir()
    (data / "store_config.json").write_text(json.dumps({"backend": "sqlite", **fields}, indent=2) + "\n",
                                            encoding="utf-8")
    return data


def _upgrade(data, *, dry_run=False):
    return config_upgrade.upgrade({"data_dir": str(data), "dry_run": dry_run, "steps": ["job-runs-archive"]})


def test_the_upgrade_writes_the_fifteen_days_the_daemon_ran_on_and_says_so(tmp_path):
    data = _data_dir(tmp_path)

    _message, answer = _upgrade(data)

    stored = json.loads((data / "store_config.json").read_text(encoding="utf-8"))
    assert stored["job_runs_archive_after_seconds"] == 1296000
    (step,) = answer["steps"]
    (change,) = step["files"][0]["changes"]
    assert change["field"] == "job_runs_archive_after_seconds" and "15 days" in change["value"]


def test_a_plan_writes_nothing_and_a_second_run_finds_nothing_to_state(tmp_path):
    data = _data_dir(tmp_path)

    _message, plan = _upgrade(data, dry_run=True)
    assert plan["records_changed"] == 1
    assert "job_runs_archive_after_seconds" not in (data / "store_config.json").read_text(encoding="utf-8")

    _upgrade(data)
    _message, again = _upgrade(data)
    assert again["records_changed"] == 0


def test_a_node_that_states_its_own_move_age_keeps_it(tmp_path):
    data = _data_dir(tmp_path, job_runs_archive_after_seconds=604800)

    _message, answer = _upgrade(data)

    assert answer["records_changed"] == 0
    assert json.loads((data / "store_config.json").read_text(encoding="utf-8"))[
        "job_runs_archive_after_seconds"] == 604800


def test_the_step_is_listed_in_the_usage():
    assert "job-runs-archive" in config_upgrade.STEPS and "job-runs-archive" in config_upgrade.USAGE
