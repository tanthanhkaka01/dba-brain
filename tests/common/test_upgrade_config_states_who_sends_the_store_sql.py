"""`upgrade-config` states who may send dbabrain's own store SQL from a chat (`store-admin-only`), as 2.8 held it.

2.8 kept the bot's free SQL on the node's own servers for the admin, in the code: the file stated 50 and the bot asked 100.
The rule stands in the command's own record now. A node carried forward is given ``true``, so nobody gains the store by an
upgrade; a node that states ``false`` said so itself and keeps it.
"""

import json

from dbabrain.common import config_upgrade


def _record(text, action, **config):
    return {"command_id": 1, "command_text": text, "command_type": 50, "action_type": action, "action_config": config}


def _upgrade(tmp_path, records=None, *, dry_run=False):
    path = tmp_path / "telegram_support_commands.json"
    if records is not None:
        path.write_text(json.dumps({"telegram_support_commands": records}, indent=4) + "\n", encoding="utf-8")
    _message, answer = config_upgrade.upgrade({"data_dir": str(tmp_path), "dry_run": dry_run, "steps": ["store-admin-only"]})
    return answer["steps"][0], json.loads(path.read_text(encoding="utf-8"))["telegram_support_commands"]


def test_a_command_that_states_neither_is_given_true_and_nothing_else_changes(tmp_path):
    free, table = _record("spbot_sql", "sql_to_xlsx", max_rows=5), _record("spbot_table", "create_table_from_xlsx")
    other = _record("spbot_backup", "cli_execute", command_argv=["x"])

    step, records = _upgrade(tmp_path, [other, free, table])

    assert records == [other, _record("spbot_sql", "sql_to_xlsx", store_admin_only=True, max_rows=5),
                       _record("spbot_table", "create_table_from_xlsx", store_admin_only=True)]
    assert [change["field"] for change in step["files"][0]["changes"]] == ["store_admin_only"] * 2
    assert _upgrade(tmp_path)[0]["records_changed"] == 0, "a second run writes nothing"


def test_a_node_that_said_false_keeps_it(tmp_path):
    said = [_record("spbot_sql", "sql_to_xlsx", store_admin_only=False)]

    step, records = _upgrade(tmp_path, said)

    assert step["records_changed"] == 0 and records == said


def test_a_plan_writes_nothing(tmp_path):
    before = [_record("spbot_sql", "sql_to_xlsx")]

    step, records = _upgrade(tmp_path, before, dry_run=True)

    assert step["records_changed"] == 1 and records == before


def test_the_step_is_one_of_an_upgrade_and_is_told_of():
    assert "store-admin-only" in config_upgrade.STEPS and "store-admin-only" in config_upgrade.USAGE
