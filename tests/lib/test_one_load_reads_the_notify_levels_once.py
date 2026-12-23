"""A load of many entries asks once which notify levels exist, not once for every rule of every entry.

The backup workflow and the SQL tasks are new processes started every second, and most of them find nothing due.
On 2026-12-23 such a pass read the node's whole configuration again for each rule of each entry - 363 times for the
backups and restores, 117 for the SQL tasks - and that was most of the CPU it took, on a host with none to spare.
The levels are read once a load; and no longer than that load, or a group added while a process stays would be
refused until it ends.
"""

import json
import threading

import pytest

from dbabrain.backup_restore.backup import load_backup_jobs
from dbabrain.backup_restore.restore_script import load_script_restores
from dbabrain.lib import notify
from dbabrain.lib.paths import DEFAULT_DATA_DIR
from dbabrain.lib.sql_task_catalog import load_sql_targets


def _rules(level="warning"):
    return {name: {"enabled": True, "telegram_chat": level, "chat_id": ""} for name in notify.NOTIFY_RULE_NAMES}


@pytest.fixture()
def reads(monkeypatch):
    """The levels as the node states them, and how often they were read."""
    state = {"levels": notify.NOTIFY_CHAT_LEVELS, "count": 0}

    def read():
        state["count"] += 1
        return state["levels"]

    monkeypatch.setattr(notify, "known_chat_levels", read)
    return state


def _example(name, *path):
    """The first record of a list in the shipped example - every field the loader requires, and nobody's estate."""
    found = json.loads((DEFAULT_DATA_DIR / name).read_text(encoding="utf-8-sig"))
    for part in path:
        found = found[part]
    return found[0]


def _targets_file(tmp_path, level="warning", how_many=12):
    target = _example("sql_targets.example.json", "sql_targets")
    path = tmp_path / "sql_targets.json"
    path.write_text(json.dumps({"sql_targets": [
        {**target, "sql_id": number, "notify": _rules(level)} for number in range(1, how_many + 1)]}), encoding="utf-8")
    return path


def _restore_file(tmp_path, how_many=8):
    backup = _example("restore_config.example.json", "backup_restore", "backups")
    restore = _example("restore_config.example.json", "backup_restore", "restores")
    path = tmp_path / "restore_config.json"
    path.write_text(json.dumps({"backup_restore": {
        "backups": [{**backup, "backup_id": f"B{number}", "jobs": [{**backup["jobs"][0], "notify": _rules()}]}
                    for number in range(how_many)],
        # Each restore its own staging folder: two that share one are refused.
        "restores": [{**restore, "restore_id": f"R{number}", "notify": _rules(),
                      "target_backup_dir": f"/opt/restore/import/{number}",
                      "target_visible_dir": f"/opt/restore/import/{number}"} for number in range(how_many)]}}),
        encoding="utf-8")
    return path


def test_a_load_of_sql_targets_reads_the_levels_once(tmp_path, reads):
    targets = load_sql_targets(_targets_file(tmp_path))

    assert len(targets) == 12 and {target.alert_on_error.telegram_chat for target in targets} == {"warning"}
    assert reads["count"] == 1


@pytest.mark.parametrize("load", [load_backup_jobs, load_script_restores])
def test_a_load_of_backup_or_restore_entries_reads_the_levels_once(tmp_path, reads, load):
    answer = load(_restore_file(tmp_path))

    assert len(answer) == 8, answer.refused
    assert reads["count"] == 1


def test_a_level_added_between_two_loads_is_known_at_the_next(tmp_path, reads):
    """The bot and the console add a group while the daemon and the console stay up."""
    path = _targets_file(tmp_path, level="night", how_many=2)
    with pytest.raises(notify.NotifyConfigError, match="night"):
        load_sql_targets(path)

    reads["levels"] = (*notify.NOTIFY_CHAT_LEVELS, "night")

    assert [target.alert_on_error.telegram_chat for target in load_sql_targets(path)] == ["night", "night"]


def test_a_load_that_was_refused_leaves_nothing_to_the_next(reads):
    with pytest.raises(RuntimeError), notify.levels_read_once():
        notify.parse_notify_config({"notify": _rules()})
        raise RuntimeError("a file that cannot be read")

    assert notify._READ_LEVELS.get() is None


def test_a_load_inside_another_shares_its_reading(reads):
    with notify.levels_read_once():
        notify.parse_notify_config({"notify": _rules()})
        with notify.levels_read_once():
            notify.parse_notify_config({"notify": _rules()})
        notify.parse_notify_config({"notify": _rules()})

    assert reads["count"] == 1


def test_one_object_parsed_alone_reads_the_levels_as_they_are_then(reads):
    notify.parse_notify_rule({"enabled": True, "telegram_chat": "warning"}, default=notify.NotifyRule())
    notify.parse_notify_rule({"enabled": True, "telegram_chat": "warning"}, default=notify.NotifyRule())

    assert reads["count"] == 2


def test_two_loads_at_once_each_read_their_own(tmp_path, reads):
    """The console answers its requests in threads: one request's levels are never another's."""
    path = _targets_file(tmp_path, how_many=3)
    threads = [threading.Thread(target=load_sql_targets, args=(path,)) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert reads["count"] == 4
