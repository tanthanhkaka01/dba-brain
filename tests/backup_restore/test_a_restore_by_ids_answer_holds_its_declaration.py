"""A restore-by-id answer holds its declaration, ``output_restore_by_id`` (2.2, 1.627).

The operator, 2026-12-15: *JSON in, JSON out, declared in the shared config - every function, every step*.
restore-by-id answered an object no declaration named, and it named one fact two ways: a run said what its copy
did as ``transferred``, a copy-only run as ``transfer``; the decrypted copy said its files as ``copied`` and again
as ``files_decrypted``, its bytes as ``bytes_copied`` and again as ``bytes``, and its copy mode as ``transfer``.
A reader of one path then reads nothing on the other. Each path's answer is now held to the one declaration,
with every object it holds named by the declaration of its own.
"""

from __future__ import annotations

import pytest

from dbabrain.backup_restore import restore_by_id
from dbabrain.lib import shared_objects
from dbabrain.db.backup_catalog import BackupCatalogStore
from tests.backup_restore.test_a_copy_only_run_copies_proves_and_restores_nothing import (
    _script_entry, test_a_script_entry_copied_only_returns_after_the_proven_copy as _copy_only_run)
from tests.backup_restore.test_every_restore_has_a_run_row import _script, catalog  # noqa: F401 - the fixture

pytestmark = pytest.mark.usefixtures("restore_targets_are_lab")


def _problems(record: dict, object_name: str = "output_restore_by_id") -> list:
    return shared_objects.check_record(object_name, record, where="test", in_config=False)


@pytest.mark.parametrize("remote", [False, True], ids=["in place", "copied to its target"])
def test_a_restore_runs_answer_holds_its_declaration(monkeypatch, catalog, remote):  # noqa: F811
    answer = _script(monkeypatch, catalog, remote=remote)

    assert _problems(answer) == []
    assert answer["verify"] == {"checked": 2, "failed": 0}
    assert [step["step"] for step in answer["steps"]] == ["restore-full", "verify-restore"]
    assert (answer["transferred"] is None) is (not remote), "only a run onto another machine copied anything"


def test_a_copy_only_run_says_its_copy_by_the_name_a_restore_says_it(monkeypatch, tmp_path):
    seen = {}
    real = restore_by_id.restore_by_id
    monkeypatch.setattr(restore_by_id, "restore_by_id",
                        lambda *a, **k: seen.setdefault("answer", real(*a, **k)))

    _copy_only_run(monkeypatch, tmp_path)

    answer = seen["answer"]
    assert "transfer" not in answer and answer["transferred"]["copied"] == 2
    assert _problems(answer) == []


def test_a_copy_only_dry_run_names_the_copy_it_did_not_make_the_same_way(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from dbabrain.backup_restore import restore_script

    # Onto another machine: the copy it would make is read, read only, and nothing else.
    monkeypatch.setattr("dbabrain.backup_restore.backup.resolve_ssh_target", lambda *a, **k: SimpleNamespace(host="h"))
    monkeypatch.setattr(restore_script, "plan_transfer", lambda *a, **k: {"files": [], "would_refuse": []})
    catalog = BackupCatalogStore(tmp_path / "catalog.sqlite")
    catalog.initialize()
    prep = restore_by_id.Prepared(
        restore_id="PG_COPY", job=_script_entry(), engine="postgresql", planner=None, secrets={}, host={},
        point_in_time="", copy_only=True, dry_run=True, skip_transfer=False, data_dir=tmp_path, key=None,
        key_base64=None)

    answer = restore_by_id.dry_run(prep, catalog=catalog)

    assert "transfer" not in answer and answer["transferred"] is None
    assert answer["steps"] == ["1 Copy only process started", "2 Copy to LAB-B", "3 Copy only process done"]


def test_a_decrypted_copy_answers_each_fact_once():
    """``files_decrypted`` and ``bytes`` repeated ``copied`` and ``bytes_copied``: no longer declared, so said."""
    copy = {"copied": 2, "bytes_copied": 20, "skipped": 0, "encrypted": True, "copy_mode": "cat",
            "files": [{"path": "/stage/a.bak", "size_bytes": 10, "sha256": "a" * 64, "key_id": 1}]}

    assert _problems(copy, "output_restore_transferred") == []
    said = _problems({**copy, "files_decrypted": 2, "bytes": 20, "transfer": "cat"}, "output_restore_transferred")
    assert sorted(finding["field"] for finding in said) == ["bytes", "files_decrypted", "transfer"]


def test_a_step_said_as_a_word_where_a_boolean_is_declared_is_caught():
    answer = {"restore_id": "R", "db_type": "postgresql", "warnings": [],
              "steps": [{"step": "restore-full", "ok": "yes"}]}

    assert [finding["field"] for finding in _problems(answer)] == ["ok"]
