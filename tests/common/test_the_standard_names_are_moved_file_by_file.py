"""`standardize-field-names` renames the older spellings in a node's own files, one whole file after another.

The files are the operator's. A run that is cut has to leave each of them readable, and to be finished by running it
again; and where a record says one thing under two names with two values, which of them was meant is not the command's to say.
"""

import json

import pytest

from dbabrain.common import field_migration
from dbabrain.lib import field_names

#: One object whose older name is moved, and the names: read from the table itself.
SITES = {"one.json": [("rows[]", "thing")], "two.json": [("rows[]", "thing")], "three.json": [("rows[]", "thing")]}


@pytest.fixture
def files(tmp_path, monkeypatch):
    monkeypatch.setitem(field_names.RENAMES, "thing", {"old_name": "display_name"})
    monkeypatch.setattr(field_migration, "_sites", lambda: SITES)
    for name in SITES:
        (tmp_path / name).write_text(json.dumps({"rows": [{"old_name": name, "note": "kept"}]}, indent=1), encoding="utf-8")
    return tmp_path


def _rows(folder):
    return {name: json.loads((folder / name).read_text(encoding="utf-8"))["rows"][0] for name in SITES}


def test_a_run_cut_between_two_files_is_finished_by_the_next(files, monkeypatch):
    real, written = field_migration.atomic_write_text, []

    def cut(path, text, **kwargs):
        if len(written) == 1:
            raise KeyboardInterrupt
        written.append(path.name)
        real(path, text, **kwargs)

    with monkeypatch.context() as stopped:
        stopped.setattr(field_migration, "atomic_write_text", cut)
        with pytest.raises(KeyboardInterrupt):
            field_migration.standardize({"data_dir": str(files), "dry_run": False})
    half = _rows(files)
    assert sorted("display_name" in row for row in half.values()) == [False, False, True]
    assert all(row["note"] == "kept" for row in half.values())

    field_migration.standardize({"data_dir": str(files), "dry_run": False})

    assert all(row == {"display_name": name, "note": "kept"} for name, row in _rows(files).items())


def test_two_names_with_two_values_are_a_conflict_and_the_file_is_left(files):
    both = {"rows": [{"old_name": "one thing", "display_name": "another"}]}
    (files / "one.json").write_text(json.dumps(both), encoding="utf-8")

    message, answer = field_migration.standardize({"data_dir": str(files), "dry_run": False})

    assert "1 CONFLICT(S)" in message
    [one] = [item for item in answer["files"] if item["file"] == "one.json"]
    assert one["written"] is False and one["conflicts"][0]["values"] == {"old_name": "one thing", "display_name": "another"}
    assert json.loads((files / "one.json").read_text(encoding="utf-8")) == both
    assert "display_name" in _rows(files)["two.json"], "a conflict in one file keeps no other file back"
