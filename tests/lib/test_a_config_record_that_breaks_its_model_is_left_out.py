"""A configuration file is read through its models, and only the record that is wrong is left out (2.2, plan P4).

The operator, 2026-12-16: *every input and output a strict model, no fallback* - and, asked what a broken record
does to its file: *only the record that is wrong is left out; the others run*. Until 2.2 a ``data/*.json`` file was
checked only when someone ran ``check-objects``; every reader took what it found, so a count written as text or a
key nobody declared ran until the code three calls deep tripped on it. Now ``json_io.load_json_file`` hands a reader
each record its model accepts, says on stderr which it left out and why, and never touches the file - a writer
reads it raw and keeps the record for the person to fix.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dbabrain.lib import config_check, errors, json_io


def _group(group_id: str, **more) -> dict:
    return {"group_id": group_id, "title": f"chat {group_id}", "group_type": "group", "notify_level": "alert",
            "source_notify_level": "alert", "allow_command": 10, "active": True, "note": "", **more}


def _write(tmp_path: Path, name: str, document: dict) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def test_a_record_that_breaks_its_model_is_left_out_and_the_others_load(tmp_path, capsys):
    path = _write(tmp_path, "telegram_groups.json", {"telegram_groups": [
        _group("-1"), _group("-2", allow_command="100"), _group("-3")]})

    read = json_io.load_json_file(path)

    assert [group["group_id"] for group in read["telegram_groups"]] == ["-1", "-3"]
    said = capsys.readouterr().err
    assert "telegram_groups.json:telegram_groups[1] (-2) is left out" in said and "allow_command" in said


def test_the_file_on_disk_keeps_the_record_and_a_writer_reads_it_raw(tmp_path, capsys):
    document = {"telegram_groups": [_group("-1"), _group("-2", allow_command="100")]}
    path = _write(tmp_path, "telegram_groups.json", document)

    json_io.load_json_file(path)

    assert json.loads(path.read_text(encoding="utf-8")) == document
    assert json_io.load_json_file(path, raw=True) == document


def test_a_key_nobody_declared_leaves_its_record_out(tmp_path, capsys):
    path = _write(tmp_path, "telegram_groups.json", {"telegram_groups": [_group("-1", colour="blue"), _group("-2")]})

    assert [group["group_id"] for group in json_io.load_json_file(path)["telegram_groups"]] == ["-2"]
    assert "colour" in capsys.readouterr().err


def test_the_estates_comment_keys_are_not_judged_and_stay_in_the_record(tmp_path, capsys):
    path = _write(tmp_path, "telegram_groups.json", {"telegram_groups": [_group("-1", _note="kept for the audit")]})

    read = json_io.load_json_file(path)

    assert read["telegram_groups"][0]["_note"] == "kept for the audit"
    assert capsys.readouterr().err == ""


def test_a_block_that_is_not_one_of_many_refuses_its_file_naming_the_field(tmp_path):
    path = _write(tmp_path, "telegram_config.json", {"bot_name": 5})

    with pytest.raises(errors.InvalidConfig, match="telegram_config.json cannot be read"):
        json_io.load_json_file(path)


def test_a_file_the_reference_does_not_name_is_read_as_it_is(tmp_path):
    path = _write(tmp_path, "something_else.json", {"anything": ["at", 1, {"all": None}]})

    assert json_io.load_json_file(path) == {"anything": ["at", 1, {"all": None}]}


def test_refused_answers_what_a_reader_would_leave_out_without_leaving_it_out(tmp_path):
    """What ``control`` asks before it ships a file: an active record left out stops the push."""
    path = _write(tmp_path, "telegram_groups.json", {"telegram_groups": [
        _group("-1"), _group("-2", allow_command="100"), _group("-3", active=False, allow_command="x")]})

    answer = config_check.refused(path)

    assert answer["ok"] is False and answer["whole"] == []
    assert [(item["record"], item["active"]) for item in answer["left_out"]] == [
        ("telegram_groups[1]", True), ("telegram_groups[2]", False)]


def test_only_inactive_records_left_out_do_not_stop_a_push(tmp_path):
    path = _write(tmp_path, "telegram_groups.json", {"telegram_groups": [
        _group("-1"), _group("-3", active=False, allow_command="x")]})

    assert config_check.refused(path)["ok"] is True


def test_the_estates_own_configuration_has_no_record_left_out():
    """The master's data/ is the worker's: what a deploy ships must load whole."""
    data = Path(__file__).resolve().parents[2] / "data"
    if not (data / "db_instances.json").exists():
        pytest.skip("no estate in this checkout: data/ is the operator's")
    refused = {path.name: config_check.refused(path) for path in sorted(data.glob("*.json"))
               if config_check.is_config_file(path)}

    assert {name: answer for name, answer in refused.items() if answer["left_out"] or answer["whole"]} == {}


def test_a_block_inside_a_record_leaves_that_record_out_not_the_file(tmp_path, capsys):
    """A misspelled key in one restore entry's space_check is that entry's fault: the other entries still run."""
    from conftest import whole

    entries = [whole("restore_entry", {"restore_id": "BROKEN", "space_check": {"enabled": True, "factory": 2.0}}),
               whole("restore_entry", {"restore_id": "FINE"})]
    path = _write(tmp_path, "restore_config.json", {"backup_restore": {"restores": entries}})

    read = json_io.load_json_file(path)

    assert [entry["restore_id"] for entry in read["backup_restore"]["restores"]] == ["FINE"]
    assert "restore_config.json:backup_restore.restores[0] (BROKEN) is left out" in capsys.readouterr().err, \
        "named by its restore_id, not only by its place"


def test_a_file_rewritten_at_the_same_size_and_moment_is_judged_again(tmp_path, capsys):
    """2.4.0.5: the judgement was kept under the file's mtime and size, so a rewrite inside one clock tick at the same
    length - a ``12`` written over by a ``-3``, as the restart window's test does - was served the old judgement."""
    import os

    path = _write(tmp_path, "telegram_groups.json", {"telegram_groups": [_group("-1"), _group("-2")]})
    first = os.stat(path)
    assert [group["group_id"] for group in json_io.load_json_file(path)["telegram_groups"]] == ["-1", "-2"]

    # The first group's note "" becomes the number 12: two characters for two, a record its model refuses.
    path.write_text(path.read_text(encoding="utf-8").replace('"note": ""', '"note": 12', 1), encoding="utf-8")
    os.utime(path, ns=(first.st_atime_ns, first.st_mtime_ns))
    assert os.stat(path).st_size == first.st_size and os.stat(path).st_mtime_ns == first.st_mtime_ns

    assert [group["group_id"] for group in json_io.load_json_file(path)["telegram_groups"]] == ["-2"]
    assert "telegram_groups[0] (-1) is left out" in capsys.readouterr().err


def test_the_same_content_read_again_is_said_once(tmp_path, capsys):
    path = _write(tmp_path, "telegram_groups.json", {"telegram_groups": [_group("-1", allow_command="100")]})

    json_io.load_json_file(path)
    json_io.load_json_file(path)

    assert capsys.readouterr().err.count("is left out") == 1
