"""What dbabrain has written when a command answers is on the disk, not in the host's memory on its way there.

The incident of 2026-12-26: a sealed node was cut from its power in the lab. A server registered eight seconds before the cut was there
afterwards; one registered in the last second was not, though its command had answered. The writer made a whole file aside and gave it the
old one's name - so nothing was ever half - and never asked the disk to keep either.

No test here can cut the power. They hold the order that decides it: the new file on the disk, then its name, then the name on the disk.
"""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path

import pytest

import dbabrain
from dbabrain.lib import json_io, sealed_tree

PACKAGE = Path(dbabrain.__file__).parent


@pytest.fixture
def asked(monkeypatch):
    """What the disk is asked for, in order: ``file`` (its bytes), ``name`` (the rename), ``folder:<name>`` (the names in it)."""
    said: list[str] = []
    sync, replace = os.fsync, os.replace
    monkeypatch.setattr(os, "fsync", lambda handle: said.append("file") or sync(handle))
    monkeypatch.setattr(os, "replace", lambda *a, **k: said.append("name") or replace(*a, **k))
    monkeypatch.setattr(json_io, "folder_to_disk", lambda folder: said.append(f"folder:{Path(folder).name}"))
    return said


def test_a_configuration_file_and_then_its_name_are_on_the_disk_when_the_writer_returns(tmp_path, asked):
    json_io.atomic_write_text(tmp_path / "data" / "db_instances.json", "{}\n")
    assert asked == ["file", "name", "folder:data"]


def test_the_sealed_file_too_which_is_all_that_is_left_after_a_cut(tmp_path, asked):
    (tmp_path / "sealed").mkdir()
    sealed_tree.write_bytes(tmp_path / "sealed" / "data" / "sub" / "x.json.age", b"sealed", mode=0o600)
    assert asked[:3] == ["file", "name", "folder:sub"]
    assert set(asked[3:]) == {"folder:data", "folder:sealed"}, "a folder made for it is a name in the one above"


def test_a_disk_that_does_not_keep_the_file_fails_the_write_and_the_old_one_stays(tmp_path, monkeypatch):
    path = tmp_path / "db_instances.json"
    path.write_text("old", encoding="utf-8")

    def broken(_handle):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(os, "fsync", broken)
    with pytest.raises(OSError, match="Input/output"):
        json_io.atomic_write_text(path, "new")
    assert path.read_text(encoding="utf-8") == "old" and [item.name for item in tmp_path.iterdir()] == [path.name]


@pytest.mark.skipif(os.name == "nt", reason="Windows opens no folder")
def test_a_folder_on_a_share_that_has_no_such_call_is_no_failure_and_a_failing_disk_is(tmp_path, monkeypatch):
    json_io.folder_to_disk(tmp_path)
    for number, fails in ((22, False), (5, True)):
        monkeypatch.setattr(os, "fsync", lambda _handle, number=number: (_ for _ in ()).throw(OSError(number, "said by the disk")))
        if fails:
            with pytest.raises(OSError):
                json_io.folder_to_disk(tmp_path)
        else:
            json_io.folder_to_disk(tmp_path)


def test_a_page_its_report_makes_again_asks_nothing_of_the_disk(tmp_path, asked):
    json_io.atomic_write_text(tmp_path / "server-metrics.html", "<html>", made_again=True)
    assert asked == ["name"]


@pytest.mark.parametrize("module, pages", [("reports/index_report.py", 4), ("reports/inventory_report.py", 2), ("reports/server_report.py", 2), ("sla/publish.py", 2)])
def test_every_report_page_is_written_as_one_that_is_made_again(module, pages):
    """Hundreds of pages an hour, some of megabytes, on the disk the store writes to as well."""
    calls = [node for node in ast.walk(ast.parse((PACKAGE / module).read_text(encoding="utf-8")))
             if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "atomic_write_text"]
    assert sum(any(word.arg == "made_again" for word in call.keywords) for call in calls) == pages


def test_nothing_that_registers_writes_as_if_it_were_made_again():
    said = [path.relative_to(PACKAGE).as_posix() for path in PACKAGE.rglob("*.py") if "made_again=True" in path.read_text(encoding="utf-8")]
    assert sorted(said) == ["reports/index_report.py", "reports/inventory_report.py", "reports/server_report.py", "sla/publish.py"]


def test_what_was_written_reads_back(tmp_path):
    json_io.atomic_write_text(tmp_path / "a.json", json.dumps({"a": 1}))
    assert json.loads((tmp_path / "a.json").read_text(encoding="utf-8")) == {"a": 1}
