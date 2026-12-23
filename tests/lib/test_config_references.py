"""A pointer from one config file into another is followed, so the estate does not find out at run time.

The incident, on 2026-09-19 at 09:36 local, on the container worker::

    backup_restore.backup ERROR: backup_id=ACME_STORE_PG_115
    ACME_STORE_PG_115/wal: server_id not found in db_instances.json: ACME-192-0-2-115-PG-5433

An **active** backup job had been naming a `server_id` its node's inventory did not hold, and every
cycle failed the same way. Both files loaded correctly: `restore_config.json` is valid and
`db_instances.json` is valid, and nothing in the tree compared one against the other. The master's
inventory *did* have the instance — the worker's copy predated the rename — so this is also the
shape a deploy leaves behind, which is why the check takes a data directory rather than assuming
this one.

`data/config_references.json` declares the pointers and `dbabrain.lib.config_references` follows
them. The first test below is that incident, reproduced from the two files' shapes.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import whole

from dbabrain.lib import config_references

REPO_ROOT = Path(__file__).resolve().parents[2]


def _write(directory: Path, name: str, payload: dict) -> None:
    (directory / name).write_text(json.dumps(payload, indent=4), encoding="utf-8")


# Whole records (P4): a partial one is left out by the reader, so a pointer in it would never be followed - and a
# pointer to it would dangle. Each states only what its test is about; the rest is the shipped example's.
def _instance(server_id: str, **fields) -> dict:
    return whole("db_instance", {"server_id": server_id, "active": True, **fields})


#: A sql target's notify levels, at the level the fixture's groups route - so only the test's own pointer is followed
#: to nowhere.
LOGGING = {"logging_on_run": {"enabled": True, "telegram_chat": "logging"},
           "alert_on_warning": {"enabled": True, "telegram_chat": "logging"}, "alert_on_error": {"enabled": True, "telegram_chat": "logging"}}


#: The login every fixture target names (2.7.0.28: a target states its own) - one the fixture's users.json holds, so
#: only the test's own pointer is followed to nowhere.
TASK_LOGIN = "sqlserver_task_login"


def _sql_target(**fields) -> dict:
    return whole("sql_target", {"notify": LOGGING, "credential_name": TASK_LOGIN, **fields})


def _sql_command(sql_id: int) -> dict:
    return whole("sql_command", {"sql_id": sql_id})


def _group(**fields) -> dict:
    return whole("telegram_group", fields)


def _rules_file() -> Path:
    """This tree's rules, wherever this tree keeps them.

    A public checkout ships `config_references.example.json` and no `config_references.json`, so a
    test that reads only the latter fails for the wrong reason - which is how v0.20.0 reached PyPI
    with a red CI.
    """
    real = REPO_ROOT / "data" / config_references.FILENAME
    if real.is_file():
        return real
    return REPO_ROOT / "data" / config_references.FILENAME.replace(".json", ".example.json")


@pytest.fixture()
def data_dir(tmp_path: Path) -> Path:
    """A data directory holding this tree's real rules and the minimum they point at."""
    directory = tmp_path / "data"
    directory.mkdir()
    (directory / config_references.FILENAME).write_bytes(_rules_file().read_bytes())
    _write(directory, "db_instances.json", {"db_instances": [
        _instance("ACME-192-0-2-115-MSSQL25-1433"),
    ]})
    _write(directory, "restore_config.json", {"backup_restore": {"backups": [], "restores": []}})
    _write(directory, "sql_targets.json", {"sql_targets": []})
    _write(directory, "sql_commands.json", {"sql_commands": []})
    _write(directory, "users.json", {"database_credentials": [
        whole("database_credential_group", {
            "server_id": "ACME-192-0-2-115-MSSQL25-1433",
            "credentials": [whole("database_credential", {"credential_name": TASK_LOGIN})]}),
    ], "remote_credentials": []})
    _write(directory, "telegram_groups.json", {"telegram_groups": [
        _group(notify_level="logging", source_notify_level="logging"),
    ]})
    _write(directory, "telegram_config.json", {"level_chat_map": {"private": "100200300"}})
    return directory


def _backup(directory: Path, *, server_id: str, active: bool = True) -> None:
    _write(directory, "restore_config.json", {"backup_restore": {"backups": [
        whole("backup_entry", {"backup_id": "ACME_STORE_PG_115", "active": active, "server_id": server_id,
                               "cleanup_retention": 691200,
                               "jobs": [whole("backup_job", {"job": "wal", "active": True})]}),
    ], "restores": []}})


# --------------------------------------------------------------------------- #
# The incident
# --------------------------------------------------------------------------- #
def test_an_active_backup_naming_an_instance_that_is_not_there_is_reported(data_dir):
    _backup(data_dir, server_id="ACME-192-0-2-115-PG-5433")

    result = config_references.check(data_dir)

    assert not result["ok"]
    assert len(result["dangling"]) == 1
    finding = result["dangling"][0]
    assert finding["value"] == "ACME-192-0-2-115-PG-5433"
    assert "restore_config.json" in finding["where"]
    assert "db_instances.json" in finding["detail"]
    # The rule carries why it exists, so the reader is not left to guess what breaks.
    assert "server_id not found" in finding["why"]


def test_the_same_backup_is_fine_once_the_instance_is_in_the_inventory(data_dir):
    """The master's own state: the instance exists there, which is why `check-references` is clean
    on the master and the worker still failed. The node that runs the job is the node to check."""
    _backup(data_dir, server_id="ACME-192-0-2-115-PG-5433")
    _write(data_dir, "db_instances.json", {"db_instances": [
        _instance("ACME-192-0-2-115-PG-5433"),
    ]})

    assert config_references.check(data_dir)["ok"]


def test_an_inactive_backup_is_listed_but_does_not_fail_the_check(data_dir):
    """Retiring a target by turning it off is normal. Failing on it would teach the reader to stop
    reading the report — but it is still listed, because the entry somebody re-enables is the next
    outage."""
    _backup(data_dir, server_id="ACME-GONE", active=False)

    result = config_references.check(data_dir)

    assert result["ok"]
    assert [item["value"] for item in result["inactive"]] == ["ACME-GONE"]


# --------------------------------------------------------------------------- #
# The other pointers, one test each
# --------------------------------------------------------------------------- #
def test_a_sql_target_pointing_at_a_credential_that_does_not_exist_is_reported(data_dir):
    _write(data_dir, "sql_targets.json", {"sql_targets": [
        _sql_target(sql_id=1, target_no=1, active=True, server_id="ACME-192-0-2-115-MSSQL25-1433",
                    credential_name="sqlserver_typo_dba"),
    ]})
    _write(data_dir, "sql_commands.json", {"sql_commands": [_sql_command(1)]})
    _write(data_dir, "users.json", {"database_credentials": [
        whole("database_credential_group", {
            "server_id": "ACME-192-0-2-115-MSSQL25-1433",
            "credentials": [whole("database_credential", {"credential_name": "sqlserver_real_dba"})]}),
    ], "remote_credentials": []})

    dangling = config_references.check(data_dir)["dangling"]

    assert [item["value"] for item in dangling] == ["sqlserver_typo_dba"]


def test_a_sql_target_whose_command_id_does_not_exist_is_reported(data_dir):
    """It fails silently otherwise: the scan skips the pair, so the task simply never runs and
    reads as a schedule that has not come round yet."""
    _write(data_dir, "sql_targets.json", {"sql_targets": [
        _sql_target(sql_id=99, target_no=1, active=True, server_id="ACME-192-0-2-115-MSSQL25-1433"),
    ]})
    _write(data_dir, "sql_commands.json", {"sql_commands": [_sql_command(1)]})

    dangling = config_references.check(data_dir)["dangling"]

    assert [item["value"] for item in dangling] == ["99"]


def test_a_cmd_access_credential_is_followed_into_the_remote_logins(data_dir):
    """`cmd_access.credential_name` is read from inside a nested object, which is why the rule's
    field is dotted. Dangling, every OS metric for that host fails on every scan."""
    _write(data_dir, "db_instances.json", {"db_instances": [
        _instance("ACME-1", cmd_access={"enabled": True, "method": "ssh", "auth_type": "password",
                                        "credential_name": "remote_gone"}),
    ]})
    _write(data_dir, "users.json", {"database_credentials": [], "remote_credentials": [
        whole("remote_credential_group", {
            "server_id": "ACME-1", "credentials": [whole("remote_credential", {"credential_name": "remote_acme_dev"})]}),
    ]})

    dangling = config_references.check(data_dir)["dangling"]

    assert [item["value"] for item in dangling] == ["remote_gone"]


def test_a_notify_level_may_live_in_either_file_and_both_count(data_dir):
    """`private` is wired in telegram_config.json's level_chat_map and nowhere in
    telegram_groups.json. The first run of this rule reported it as dangling; a checker whose first
    finding is a false positive does not get read a second time."""
    _write(data_dir, "sql_targets.json", {"sql_targets": [
        _sql_target(sql_id=1, target_no=1, active=True, server_id="ACME-192-0-2-115-MSSQL25-1433",
                    notify={"logging_on_run": {"enabled": True, "telegram_chat": "logging"},
                            "alert_on_warning": {"enabled": True, "telegram_chat": "private"}, "alert_on_error": {"enabled": True, "telegram_chat": "private"}}),
    ]})
    _write(data_dir, "sql_commands.json", {"sql_commands": [_sql_command(1)]})

    assert config_references.check(data_dir)["ok"]


def test_a_notify_level_that_is_in_neither_file_is_reported(data_dir):
    _write(data_dir, "sql_targets.json", {"sql_targets": [
        _sql_target(sql_id=1, target_no=1, active=True, server_id="ACME-192-0-2-115-MSSQL25-1433",
                    notify={**LOGGING, "alert_on_error": {"enabled": True, "telegram_chat": "renamed_level"}}),
    ]})
    _write(data_dir, "sql_commands.json", {"sql_commands": [_sql_command(1)]})

    dangling = config_references.check(data_dir)["dangling"]

    assert [item["value"] for item in dangling] == ["renamed_level"]


def _assistant_naming(chat: str) -> dict:
    """The shipped settings - the file is one record, read whole or refused (P4) - naming ``chat``."""
    from dbabrain.lib import ai_assist

    return {**ai_assist.shipped_document(), "enabled": True, "telegram_chat": [chat]}


def test_an_assistant_naming_its_chat_before_any_chat_exists_is_not_configured_not_dangling(data_dir):
    """A new install ships the assistant on and no chat at all (1.1.0, 1.423): not configured is a state."""
    _write(data_dir, "ai_assist.json", _assistant_naming("ai_assist"))
    _write(data_dir, "telegram_groups.json", {"telegram_groups": []})
    _write(data_dir, "telegram_config.json", {"level_chat_map": {}})

    result = config_references.check(data_dir)

    assert result["ok"] and [item["value"] for item in result["not_configured"]] == ["ai_assist"]


def test_once_any_chat_exists_a_chat_the_assistant_names_and_nobody_has_is_dangling(data_dir):
    _write(data_dir, "ai_assist.json", _assistant_naming("ai_assist"))

    result = config_references.check(data_dir)

    assert [item["value"] for item in result["dangling"]] == ["ai_assist"] and result["not_configured"] == []


def test_a_new_install_whose_groups_are_for_alerts_only_names_no_assistant_chat_and_is_clean(data_dir):
    """ORD 535 G01 (2026-12-14): init wrote `telegram_chat: "ai_assist"`, an example pointer to a level no group had,
    so a node whose groups were all made for alerts failed `check-references`. The shipped file names no chat now -
    no fallback in the check, nothing to follow until the node gives a group the level and names it."""
    from dbabrain.lib import ai_assist

    shipped = ai_assist.shipped_document()
    assert shipped["telegram_chat"] == []
    _write(data_dir, "ai_assist.json", shipped)

    result = config_references.check(data_dir)

    assert result["ok"] and result["dangling"] == [] and result["not_configured"] == []


# --------------------------------------------------------------------------- #
# The rules themselves, and this estate
# --------------------------------------------------------------------------- #
def test_every_rule_names_a_file_that_exists_and_says_why_it_is_there():
    for rule in config_references.load_rules(REPO_ROOT / "data"):
        source = rule["from"]
        targets = rule["to"] if isinstance(rule["to"], list) else [rule["to"]]
        for side in [source, *targets]:
            name = str(side["file"])
            assert (REPO_ROOT / "data" / name).is_file() or (
                REPO_ROOT / "data" / name.replace(".json", ".example.json")).is_file(), name
        assert rule.get("name"), rule
        assert str(rule.get("why") or "").strip(), (
            f"{rule.get('name')}: a rule with no reason is a rule nobody can judge when it fires")


def test_every_rule_actually_matches_something_in_this_estate():
    """A rule whose path resolves to nothing passes forever. Two of the shared-object reference's
    paths did exactly that before 2026-09-19 — `backups[]` where the value lives on
    `backups[].jobs[]` — so this asserts the pointers are being followed, not merely declared."""
    result = config_references.check(REPO_ROOT / "data")
    assert result["unreadable"] == []
    assert result["pointers_checked"] > 0


def test_this_estate_has_no_dangling_pointer():
    result = config_references.check(REPO_ROOT / "data")
    assert result["dangling"] == [], "\n".join(
        f"{item['where']} -> {item['value']}: {item['detail']}" for item in result["dangling"])
