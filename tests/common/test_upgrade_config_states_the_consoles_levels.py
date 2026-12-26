"""`upgrade-config` states the console's levels (`console-levels`), each at the value the console had been running on.

A level ``webhost_config.json`` left out was the code's own number, so nobody read in the file what the console asked. The
console takes none but the file's now and does not start without one. A node carried forward is given what it ran on, so an
upgrade opens nothing and closes nothing: a level it states is kept, a low one too, and reading the configuration takes the
level that edited it until then.
"""

import json

import pytest

from dbabrain.common import config_upgrade
from dbabrain.webhost.app import WebSettings


def _upgrade(tmp_path, web, *, dry_run=False):
    path = tmp_path / "webhost_config.json"
    if web is not None:
        path.write_text(json.dumps({"schema_version": 1, "web": web, "apps": []}, indent=2) + "\n", encoding="utf-8")
    _message, answer = config_upgrade.upgrade({"data_dir": str(tmp_path), "dry_run": dry_run, "steps": ["console-levels"]})
    return answer["steps"][0], json.loads(path.read_text(encoding="utf-8"))["web"]


@pytest.mark.parametrize("stated, written", [
    ({}, {"min_level_view": 1, "min_level_read_config": 50, "min_level_edit": 50, "min_level_run": 50, "min_level_admin": 90}),
    ({"min_level_view": 1, "min_level_edit": 70, "min_level_run": 10, "min_level_admin": 90}, {"min_level_read_config": 70}),
    ({"min_level_edit": 5}, {"min_level_view": 1, "min_level_read_config": 5, "min_level_run": 50, "min_level_admin": 90}),
], ids=["none stated", "all four of an earlier file", "a low one"])
def test_a_level_left_out_is_written_as_the_console_ran_on_it_and_a_stated_one_is_kept(tmp_path, stated, written):
    step, web = _upgrade(tmp_path, {"mount": "ops", **stated})

    assert web == {"mount": "ops", **stated, **written}
    assert {change["field"] for change in step["files"][0]["changes"]} == set(written)
    assert WebSettings.from_payload({"web": web}).min_level_read_config == web["min_level_read_config"]
    assert _upgrade(tmp_path, None)[0]["records_changed"] == 0, "a second run writes nothing"


def test_a_plan_says_the_levels_and_writes_none(tmp_path):
    step, web = _upgrade(tmp_path, {"min_level_edit": 50}, dry_run=True)

    assert step["records_changed"] == 4 and web == {"min_level_edit": 50}


def test_the_step_is_one_of_an_upgrade_and_is_told_of():
    assert "console-levels" in config_upgrade.STEPS and "console-levels" in config_upgrade.USAGE
