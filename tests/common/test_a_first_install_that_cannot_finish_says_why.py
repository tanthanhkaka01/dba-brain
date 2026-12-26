"""The first commands anybody runs, in the folders and at the moments they fail.

A person who has just installed dbabrain has nothing to compare a failure with. So a folder that cannot be written is
named, a run cut short is finished by running it again, and a folder with spaces and accents is a folder like any other.
"""

import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from dbabrain.common import cli, scaffold

REPOSITORY = Path(__file__).resolve().parents[2]


def _answer(capsys) -> dict:
    return json.loads(capsys.readouterr().out)


def test_a_folder_that_cannot_be_written_is_named_and_holds_nothing(tmp_path, monkeypatch, capsys):
    root = tmp_path / "shared"
    root.mkdir()
    real = Path.mkdir

    def refused(self, *args, **kwargs):
        if self != root and root in self.parents:
            raise PermissionError(13, "Permission denied", str(self))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", refused)
    code = cli.main(["init", json.dumps({"root": str(root)})])

    answer = _answer(capsys)
    assert code != 0 and answer["success"] is False
    assert "Permission denied" in answer["error"] and "shared" in answer["error"]
    assert list(root.iterdir()) == []


def test_an_init_cut_short_is_finished_by_the_next_one(tmp_path, monkeypatch):
    """Killed after `config.json`, before the store's file: the next run writes what is missing and keeps what is there."""
    written = []
    real = scaffold.atomic_write_text

    def stops(path, text, **kwargs):
        if len(written) == 1:
            raise KeyboardInterrupt
        written.append(path.name)
        real(path, text, **kwargs)

    with monkeypatch.context() as cut:
        cut.setattr(scaffold, "atomic_write_text", stops)
        with pytest.raises(KeyboardInterrupt):
            scaffold.initialise(tmp_path)
    assert written == ["config.json"] and not (tmp_path / "data" / "store_config.json").exists()

    result = scaffold.initialise(tmp_path)

    assert result.skipped == ["config.json"]
    assert json.loads((tmp_path / "data" / "store_config.json").read_text(encoding="utf-8"))["backend"] == "sqlite"


def test_a_root_with_spaces_and_accents_runs(tmp_path):
    """In a process of its own, as a person starts it: which folder is the tool root is settled when dbabrain is imported."""
    root = tmp_path / "Công cụ DBA (new)"
    scaffold.initialise(root)
    environment = {**os.environ, "DBABRAIN_HOME": str(root), "PYTHONPATH": str(REPOSITORY), "PYTHONIOENCODING": "utf-8"}

    ran = subprocess.run([sys.executable, "-m", "dbabrain.db.cli", "init"], cwd=root, env=environment, capture_output=True,
                         encoding="utf-8", timeout=120)

    assert ran.returncode == 0, ran.stderr[-2000:]
    kept = [path for path in (root / "runtime").iterdir() if path.suffix == ".sqlite"]
    assert len(kept) == 1
    with closing(sqlite3.connect(kept[0])) as conn:
        assert conn.execute("SELECT count(*) FROM sqlite_master WHERE name = 'job_runs'").fetchone()[0] == 1


def test_the_guide_written_into_a_folder_that_is_not_there_makes_it(tmp_path, capsys):
    """As `init` does with its root - and the answer names the file, so a folder typed wrong is seen at once."""
    new = tmp_path / "not-there-yet"

    code = cli.main(["guide", json.dumps({"root": str(new), "write": True})])

    assert code == 0 and [path.name for path in new.iterdir()] == ["AGENTS.md"]
    assert "not-there-yet" in capsys.readouterr().out


@pytest.mark.parametrize("url", ["192.0.2.10:8080/report_dba", "ftp://192.0.2.10/report_dba/", "file:///reports", "http://"])
def test_an_address_a_browser_would_not_follow_is_not_written(tmp_path, url):
    from dbabrain.reports import use_base_url

    (tmp_path / "reports_config.json").write_text('{"report_base_url": "http://192.0.2.9:8080/report_dba/"}', encoding="utf-8")

    with pytest.raises(use_base_url.UseBaseUrlError):
        use_base_url.use_base_url(url, data_dir=tmp_path)

    assert "192.0.2.9" in (tmp_path / "reports_config.json").read_text(encoding="utf-8")


def test_an_object_the_reference_does_not_have_is_refused_with_the_ones_it_has(capsys):
    code = cli.main(["describe-object", json.dumps({"object": "backup_entri"})])

    answer = _answer(capsys)
    assert code != 0 and answer["success"] is False
    assert "backup_entri" in answer["error"] and "backup_entry" in answer["error"]


def test_the_first_account_is_not_said_to_be_there_when_the_store_does_not_answer(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace

    from dbabrain.webhost import cli as webhost_cli

    def down(_config):
        raise RuntimeError("could not connect to server 192.0.2.115:5433: Connection refused")

    monkeypatch.setattr("dbabrain.db.web_auth_store.WebAuthStore.from_config", down)
    monkeypatch.setattr(webhost_cli, "load_config", lambda _path: SimpleNamespace(log_dir=tmp_path))
    for quiet in ("patch_stdout", "setup_app_logger", "log_function_call", "log_command_failure"):
        monkeypatch.setattr(webhost_cli, quiet, lambda *_a, **_k: None)

    assert webhost_cli.main(["bootstrap-admin"]) == 1

    said = capsys.readouterr()
    assert "192.0.2.115:5433" in said.err and "added" not in said.out and "already exists" not in said.out
