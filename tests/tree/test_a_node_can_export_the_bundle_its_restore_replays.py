"""A node can export the instance bundle its own restore replays - `export-instance-bundle`.

The bundle (logins, Agent jobs ...) is written beside a backup by the node that runs that backup.
A node that restores a source whose backup another node runs never has one, and its restore
replays no login: the 0.26 soak node's 100.250 drill left 23 users orphaned (1.88). Twice the bundle
was exported by a script calling the app's functions (1.78, 1.88); this is that call as a command,
for any backup entry - active on this node or not - read-only on the source.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from dbabrain.backup_restore import cli


def _job(backup_id="SRC_FULL", *, enabled=True):
    return SimpleNamespace(backup_id=backup_id, server_id="SRC-1433",
                           server_metadata=SimpleNamespace(enabled=enabled))


def _run(monkeypatch, capsys, jobs, exported=None):
    monkeypatch.setattr(cli, "load_backup_jobs", lambda _path: jobs)
    seen = {}

    def export(plan, *, server_id, bundle_dir, data_dir=None):
        seen.update(server_id=server_id, bundle_dir=str(bundle_dir))
        return exported

    monkeypatch.setattr("dbabrain.backup_restore.server_metadata.export_for_backup", export)
    code = cli._export_instance_bundle("config.json", "SRC_FULL")
    return code, json.loads(capsys.readouterr().out), seen


def test_the_bundle_is_exported_for_the_entry_named(monkeypatch, capsys):
    code, answer, seen = _run(monkeypatch, capsys, [_job()], exported={"ok": True, "logins": 18})

    assert code == 0 and answer["success"] is True
    assert seen["server_id"] == "SRC-1433"
    assert seen["bundle_dir"].replace("\\", "/").endswith("instance_bundles/SRC-1433")


def test_an_entry_with_server_metadata_off_is_refused_as_not_configured(monkeypatch, capsys):
    code, answer, seen = _run(monkeypatch, capsys, [_job(enabled=False)])

    assert code != 0 and answer["error_kind"] == "not_configured"
    assert seen == {}, "nothing is exported for an entry that never asked"


def test_an_unknown_backup_id_is_the_request_s_mistake(monkeypatch, capsys):
    code, answer, _seen = _run(monkeypatch, capsys, [_job("OTHER")])

    assert code != 0 and answer["error_kind"] == "request"


def test_a_failed_export_is_a_failed_answer(monkeypatch, capsys):
    code, answer, _seen = _run(monkeypatch, capsys, [_job()], exported={"ok": False, "error": "login failed"})

    assert code != 0 and "login failed" in answer["error"]


def test_the_command_is_offered():
    args = cli.parse_args(["export-instance-bundle", "--backup-id", "SRC_FULL"])

    assert args.command == "export-instance-bundle" and args.backup_id == "SRC_FULL"


# --------------------------------------------------------------------------- #
# Carried to the repository (1.5.0): the operator, 2026-12-01 - export the metadata on its own, by a
# dbabrain command, so a restore from the repository need not wait for the server's next FULL.
# --------------------------------------------------------------------------- #

def _carrying_job():
    return SimpleNamespace(backup_id="SRC_FULL", server_id="SRC-1433",
                           server_metadata=SimpleNamespace(enabled=True, repository_path="/mnt/nas/SRC-1433/_instance"))


def test_a_bundle_whose_entry_names_a_repository_path_is_carried_there(monkeypatch, capsys):
    carried = {}

    def carry(config_path, job, *, bundle_dir, key, key_base64):
        carried.update(path=job.server_metadata.repository_path, bundle_dir=str(bundle_dir))
        return {"path": job.server_metadata.repository_path, "key_id": 11, "files": 9, "repository": "REPO-HOST"}

    monkeypatch.setattr(cli, "_carry_instance_bundle", carry)
    code, answer, _seen = _run(monkeypatch, capsys, [_carrying_job()], exported={"ok": True})

    assert code == 0 and answer["success"] is True
    assert carried["path"] == "/mnt/nas/SRC-1433/_instance"
    assert "carried to /mnt/nas/SRC-1433/_instance on REPO-HOST, sealed (age key #11)" in answer["message"]


def test_a_bundle_that_cannot_be_carried_is_a_failed_answer_that_says_why(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_carry_instance_bundle",
                        lambda *_a, **_k: {"error": "OffloadRefused: no route", "path": "/mnt/nas/x"})
    code, answer, _seen = _run(monkeypatch, capsys, [_carrying_job()], exported={"ok": True})

    assert code != 0
    assert "NOT carried to the repository - OffloadRefused: no route" in answer["error"]


def test_without_a_repository_path_the_bundle_stays_on_the_node_and_the_answer_says_so(monkeypatch, capsys):
    code, answer, _seen = _run(monkeypatch, capsys, [_job()], exported={"ok": True})

    assert code == 0
    assert "kept on this node - the entry states no server_metadata.repository_path" in answer["message"]


def test_no_carry_keeps_it_on_the_node(monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_backup_jobs", lambda _path: [_carrying_job()])
    monkeypatch.setattr("dbabrain.backup_restore.server_metadata.export_for_backup",
                        lambda *_a, **_k: {"ok": True})
    monkeypatch.setattr(cli, "_carry_instance_bundle",
                        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("carried")))
    code = cli._export_instance_bundle("config.json", "SRC_FULL", carry=False)

    assert code == 0 and "carried" not in json.loads(capsys.readouterr().out)["message"]
    assert cli.parse_args(["export-instance-bundle", "--backup-id", "X", "--no-carry"]).no_carry is True
