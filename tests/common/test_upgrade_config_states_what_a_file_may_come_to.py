"""`upgrade-config` states how large a file sent to the bot may become (`table-file-limit`), and the bot refuses without it.

The bot command that makes a table of an attached file states ``max_unpacked_mb`` in its ``action_config``. No node ran on
such a number, so the step writes the shipped command's, and a build that ships none is said and nothing written. The field
stands where an earlier version does not look, so a node still on one reads its file as before and the two can be upgraded one
after the other; a node on this version whose file was not upgraded refuses that one command, by the field's name.
"""

import json

import pytest

from dbabrain.common import config_upgrade, scaffold, table_load
from dbabrain.lib import earlier_defaults
from dbabrain.telegram import command_processor

FIELD = "max_unpacked_mb"
SHIPPED = scaffold.packaged_default("data/telegram_support_commands.json")
LIMIT = next(record for record in SHIPPED["telegram_support_commands"]
             if record.get("action_type") == "create_table_from_xlsx")["action_config"][FIELD]


def _node(tmp_path, *records):
    data = tmp_path / "data"
    data.mkdir()
    path = data / "telegram_support_commands.json"
    path.write_text(json.dumps({"telegram_support_commands": list(records)}, indent=4) + "\n", encoding="utf-8")
    return path


def _upgrade(path, *, dry_run=False):
    _message, answer = config_upgrade.upgrade(
        {"data_dir": str(path.parent), "dry_run": dry_run, "steps": ["table-file-limit"]})
    return answer["steps"][0]


def _records(path):
    return json.loads(path.read_text(encoding="utf-8"))["telegram_support_commands"]


def _loads(text="/spbot_xlsx_to_table", **config):
    return {"command_id": 1, "command_text": text, "command_type": 10, "action_type": "create_table_from_xlsx",
            "action_config": config}


def test_a_command_that_states_no_limit_is_given_the_shipped_one_and_nothing_else_changes(tmp_path):
    other = {"command_id": 2, "command_text": "/spbot_other", "command_type": 1, "action_type": "cli_execute", "action_config": {}}
    path = _node(tmp_path, other, _loads(if_exists="append"))

    step = _upgrade(path)

    assert _records(path) == [other, _loads(if_exists="append", **{FIELD: LIMIT})]
    (change,) = step["files"][0]["changes"]
    assert change["field"] == FIELD and change["value"].startswith(f"{LIMIT} (/spbot_xlsx_to_table: ")
    assert _upgrade(path)["records_changed"] == 0, "a second run writes nothing"


def test_a_nodes_own_limit_is_kept(tmp_path):
    path = _node(tmp_path, _loads(**{FIELD: LIMIT + 1}))

    assert _upgrade(path)["records_changed"] == 0
    assert _records(path)[0]["action_config"] == {FIELD: LIMIT + 1}


def test_a_plan_says_the_change_and_writes_nothing(tmp_path):
    path = _node(tmp_path, _loads())
    before = path.read_bytes()

    assert _upgrade(path, dry_run=True)["records_changed"] == 1
    assert path.read_bytes() == before


def test_a_build_that_ships_no_limit_is_said_and_nothing_is_written():
    node = {"telegram_support_commands": [_loads()]}

    with pytest.raises(ValueError, match=f"states no {FIELD}.*broken"):
        earlier_defaults.state_table_file_limit(node, {"telegram_support_commands": [_loads()]})
    assert node == {"telegram_support_commands": [_loads()]}


def _bot_command(config):
    return command_processor.SupportCommand(
        command_id=1, command_text="spbot_xlsx_to_table", command_type=10, reply_default=1, reply_text="", is_group=0,
        is_private=1, need_file=1, action_type="create_table_from_xlsx", action_config=config)


def test_the_bot_refuses_a_file_where_no_limit_is_stated_and_names_the_step_that_writes_it(monkeypatch):
    from dbabrain.transport import common_cli

    monkeypatch.setattr(common_cli, "run", lambda *a, **k: pytest.fail("the file went on"))

    with pytest.raises(command_processor.TelegramCommandError) as refused:
        command_processor.execute_create_table_from_xlsx_command(
            command=_bot_command({}), args=["ACME-1", "d", "s", "UEsDBBQ="])

    assert FIELD in str(refused.value) and "table-file-limit" in str(refused.value)
    assert "table-file-limit" in config_upgrade.STEPS and "table-file-limit" in config_upgrade.USAGE


def test_the_limit_the_node_states_goes_with_the_file(monkeypatch):
    from dbabrain.lib.data_sources import request_fill
    from dbabrain.transport import common_cli

    sent = {}
    monkeypatch.setattr(request_fill, "fill_request", lambda command, request, **_kwargs: dict(request))
    monkeypatch.setattr(common_cli, "run", lambda command, request: sent.update(request) or dict.fromkeys(
        ("server_id", "database_name", "schema", "table_name", "qualified_name", "column_count", "column_type", "rows_inserted")))

    command_processor.execute_create_table_from_xlsx_command(
        command=_bot_command({FIELD: 40}), args=["ACME-1", "d", "s", "UEsDBBQ="])

    assert sent[FIELD] == 40


@pytest.mark.parametrize("stated", [None, 0, -1, True, "256", 1.5])
def test_a_request_without_a_limit_that_is_a_number_is_refused_before_the_file_is_read(stated, monkeypatch):
    monkeypatch.setattr(table_load, "read_source", lambda *a, **k: pytest.fail("the file was read"))
    request = {"connection": {"db_type": "sqlserver", "host": "192.0.2.9", "port": 1433, "username": "u", "password": "p"},
               "file_base64": "YQpiCg==", FIELD: stated}

    with pytest.raises(table_load.TableLoadError, match=FIELD):
        table_load.create_table_from_xlsx(request)
