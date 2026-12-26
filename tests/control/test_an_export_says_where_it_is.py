"""`export-public` says what it is about to do before it does it.

Reading the copy for a real name takes minutes, and the command was silent through them: the last line on the screen
said the files were written, which reads as finished - and the tree is not to be published before that reading.
"""

from types import SimpleNamespace

import pytest

from dbabrain.control import cli, export_public


@pytest.fixture
def said_before(monkeypatch, capsys, tmp_path):
    """What stood on the screen when each long step began."""
    seen = {}
    plan = SimpleNamespace(file_count=3, skipped_packages=set(), skipped_docs=[], skipped_tests=[], uncommitted=[])

    def step(name, answer):
        def begin(*_args, **_kwargs):
            seen[name] = capsys.readouterr().out
            return answer
        return begin

    monkeypatch.setattr(export_public, "unplanned_paths", lambda root: [])
    monkeypatch.setattr(export_public, "export", step("copy", plan))
    monkeypatch.setattr(export_public, "scan_exported_tree", step("scan", {"hits": 0, "files_with_findings": 0, "files": []}))
    monkeypatch.setattr(cli, "_print_review_tier", lambda outcome: None)
    assert cli.main(["export-public", str(tmp_path / "public")]) == 0
    seen["end"] = capsys.readouterr().out
    return seen


def test_each_long_step_is_named_before_it_begins(said_before):
    assert "reading the tree" in said_before["copy"]
    assert "wrote 3 file(s)" in said_before["scan"] and "reading the copy for a real name" in said_before["scan"]
    assert "clean" in said_before["end"]
