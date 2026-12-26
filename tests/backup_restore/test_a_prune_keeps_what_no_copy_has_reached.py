"""A file past its retention that the repository has no proven copy of is kept: it is the only one there is.

The backup scripts' own age window is bounded for this since 0.39.0; `prune-backups --apply` was not. With an offload
stuck for longer than the window - a full repository, a share that refuses the login - it deleted by age, by a verified
command, the one copy of a backup that was waiting to be carried away.
"""

from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import prune, verified_cleanup

SHA = "a" * 64
#: An entry that goes to the repository, and what it was written before the day it began to.
OFFLOAD = SimpleNamespace(enabled=True, files_since="2020-01-15T00:00:00Z")


def _row(name, state, *, ended="2020-02-01T00:00:00Z", file_type="FULL"):
    return {"file_path": f"/bk/{name}", "size_bytes": 9, "checksum_after_backup": SHA, "file_type": file_type,
            "backup_ended_at": ended, "offload_state": state}


@pytest.fixture
def pruned(monkeypatch):
    """What a prune of one old file, with a newer full kept beside it, asks to be deleted, and its answer."""
    asked = []

    def run(command, request, **_kwargs):
        asked.append((command, request))
        return True, {"files": [{"path": one["path"], "status": "deleted"} for one in request.get("files") or []]}, ""

    monkeypatch.setattr(verified_cleanup.common_cli, "run_allowing_failure", run)

    def prune_it(row, *, offload=OFFLOAD, force=False):
        old, new = "/bk/APP_FULL_OLD.bak", "/bk/APP_FULL_NEW.bak"
        monkeypatch.setattr(prune.common_cli, "run", lambda *_a, **_k: {"files": [
            {"path": old, "kind": "full", "database_name": "APP", "size_bytes": 9, "finished_at": "2020-02-01 00:00:00"},
            {"path": new, "kind": "full", "database_name": "APP", "size_bytes": 9, "finished_at": "2020-06-01 00:00:00"}]})
        answer = prune._prune_one(
            {"db_type": "sqlserver", "timeout_seconds": 600, "path": "/bk", "cleanup_retention": 86400, "mode": "age",
             "delete": True, "allow_mass_delete": True, "host": {"host": "192.0.2.40"}},
            secrets={}, server_id="SRV-01", delete_timeout=600, offload=offload, force=force,
            catalog=SimpleNamespace(stored_files=lambda **_kwargs: {"APP_FULL_OLD.bak": row}))
        return answer["deleted"], [command for command, _request in asked]
    return prune_it


@pytest.mark.parametrize("state", [None, "pending", "failed", "quarantined"])
@pytest.mark.parametrize("force", [False, True])
def test_a_file_with_no_proven_copy_is_kept_and_named(pruned, state, force):
    answer, commands = pruned(_row("APP_FULL_OLD.bak", state), force=force)

    assert commands == [] and answer["deleted"] == []
    assert answer["kept"] == [{"path": "/bk/APP_FULL_OLD.bak",
                               "reason": f"no verified copy on the repository yet (offload: {state or 'not tried'})"}]
    assert "1 kept - no verified copy on the repository yet" in verified_cleanup.summary_line(answer)


@pytest.mark.parametrize("state", ["verified", "expired"])
def test_a_file_the_repository_proved_goes_by_its_age(pruned, state):
    answer, _commands = pruned(_row("APP_FULL_OLD.bak", state))

    assert answer["deleted"] == ["/bk/APP_FULL_OLD.bak"] and answer["kept"] == []


@pytest.mark.parametrize(("row", "offload"), [
    (_row("APP_FULL_OLD.bak", None, ended="2020-01-01T00:00:00Z"), OFFLOAD),
    (_row("APP_FULL_OLD.bak", None, file_type="CERT"), OFFLOAD),
    (_row("APP_FULL_OLD.bak", None), SimpleNamespace(enabled=False, files_since="")),
    (_row("APP_FULL_OLD.bak", None), None),
], ids=["written before the files go", "a certificate", "an entry with no repository", "an entry that states none"])
def test_a_file_that_never_goes_to_the_repository_is_the_age_windows(pruned, row, offload):
    answer, _commands = pruned(row, offload=offload)

    assert answer["deleted"] == ["/bk/APP_FULL_OLD.bak"]


def test_a_file_whose_moment_is_not_known_is_kept(pruned):
    """Whether it was written before the files began to go cannot be said, and one of the two answers deletes it."""
    answer, commands = pruned(_row("APP_FULL_OLD.bak", None, ended=None))

    assert commands == [] and len(answer["kept"]) == 1
