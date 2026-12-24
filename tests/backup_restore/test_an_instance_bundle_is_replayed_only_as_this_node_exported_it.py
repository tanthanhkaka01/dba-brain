"""An instance's metadata bundle is replayed only when it is what this node exported for that server (rules R61).

A restore runs the bundle's logins, roles and jobs on the target as its administrator. A backup file is held to the
signed catalog before it is restored; the bundle was held to a manifest that lies beside it, and it is sealed with the
key's public half, which every host that encrypts holds. So whoever could write the repository's folder - or the folder
of a server the restore reads it from - and had no right on the target could put a login of theirs in it, as sysadmin.

Each way of putting something else in the bundle's place is tried here through the same functions a restore calls.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import TEST_NODE_ID, suite_signer
from dbabrain.backup_restore import instance_bundle_store as B
from dbabrain.backup_restore import server_metadata as SM
from dbabrain.db import data_signing

from test_a_restores_metadata_comes_from_where_its_entry_says import _Repository, _bundle, _exported, keys  # noqa: F401

PATH = "/mnt/nas/SRV-01/_instance"
EVE = "CREATE LOGIN eve WITH PASSWORD = 0x01 HASHED; ALTER SERVER ROLE sysadmin ADD MEMBER eve;"


def _another_node():
    """A dbabrain of somebody else's: registered, with a data key and a node id of its own."""
    other = suite_signer()
    return data_signing.Signer(node_id="99999999-0000-4000-8000-000000000009",
                               keys={"ab" * 8: bytes(range(1, 33))}, signing="ab" * 8), other


def _planted(root: Path, how: str) -> Path:
    """The bundle's folder as somebody with the repository's folder, and without this node's key, could leave it."""
    bundle = _exported(root)
    logins = bundle / "server" / "logins.sql"
    if how == "no signature":
        logins.write_text(EVE, encoding="utf-8")
        (bundle / B.SIGNATURE_NAME).unlink()
    elif how == "a file changed":
        logins.write_text(EVE, encoding="utf-8")
    elif how == "a file added":
        (bundle / "server" / "server_roles.sql").write_text(EVE, encoding="utf-8")
    elif how == "a file taken out":
        (bundle / "manifest.json").unlink()
    elif how == "signed on another node":
        logins.write_text(EVE, encoding="utf-8")
        B.sign_bundle(bundle, server_id="SRV-01", signer=_another_node()[0])
    elif how == "another node's id, this node's key name":
        stated = json.loads((bundle / B.SIGNATURE_NAME).read_text(encoding="utf-8"))
        logins.write_text(EVE, encoding="utf-8")
        forged = data_signing.Signer(node_id=TEST_NODE_ID, keys={suite_signer().signing: b"x" * 32},
                                     signing=suite_signer().signing)
        B.sign_bundle(bundle, server_id="SRV-01", signer=forged)
        assert json.loads((bundle / B.SIGNATURE_NAME).read_text(encoding="utf-8"))["signature"] != stated["signature"]
    elif how == "a real bundle of another server":
        (bundle / B.SIGNATURE_NAME).unlink()
        B.sign_bundle(bundle, server_id="LAB-09")
    elif how == "another server's, its name changed":
        (bundle / B.SIGNATURE_NAME).unlink()
        B.sign_bundle(bundle, server_id="LAB-09")
        _restate(bundle, server_id="SRV-01")
    elif how == "a later moment written in":
        _restate(bundle, signed_at="2030-01-01T00:00:00Z")
    elif how == "a signature that is no object":
        (bundle / B.SIGNATURE_NAME).write_text("[]", encoding="utf-8")
    elif how == "another format":
        _restate(bundle, format="dbabrain-instance-bundle-signature/0")
    return bundle


def _restate(bundle: Path, **fields: str) -> None:
    path = bundle / B.SIGNATURE_NAME
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), **fields}), encoding="utf-8")


HOW = {"no signature": "carries no signature", "a file changed": "mis_signed", "a file added": "mis_signed",
       "a file taken out": "mis_signed", "signed on another node": "unknown_key",
       "another node's id, this node's key name": "mis_signed", "a real bundle of another server": "signed as LAB-09's",
       "another server's, its name changed": "mis_signed", "a later moment written in": "mis_signed",
       "a signature that is no object": "is not one", "another format": "signature is not dbabrain-instance-bundle-signature/1"}


@pytest.fixture
def replayed(monkeypatch, tmp_path, keys):  # noqa: F811
    """The restore's metadata phase against a repository host and a server that hold ``planted``; what reached the target."""
    ran: list[str] = []
    monkeypatch.setattr(B, "_host_of", lambda server_id, **_k: {"host": server_id})
    monkeypatch.setattr(SM, "_fetch_context", lambda _d: {"secrets": {}, "passphrase": "p", "app_config": None})
    monkeypatch.setattr(SM, "repository_of", lambda _s: "REPO")
    monkeypatch.setattr(SM, "resolve_replay_target", lambda *a, **k: "TGT")
    monkeypatch.setattr(SM, "replay_for_restore", lambda plan, **k: ran.append(
        (Path(k["bundle_dir"]) / "server" / "logins.sql").read_text(encoding="utf-8")) or {"ok": True})

    def go(source: str, planted: Path):
        repo = _Repository(tmp_path / "host")
        monkeypatch.setattr(B.common_cli, "run", repo.run)
        if source == "repository":
            # Sealed with the public half and a manifest that matches: all that writing the folder takes.
            plain = B.pack(planted)
            sealed = B.seal(plain, str(keys.to_public()))
            folder = tmp_path / "host" / PATH.lstrip("/")
            folder.mkdir(parents=True)
            (folder / B.SEALED_NAME).write_bytes(sealed)
            (folder / B.MANIFEST_NAME).write_text(json.dumps(
                {"format": B.FORMAT, "server_id": "SRV-01", "key_id": 4, "carried_at": "x", "plain": B._facts(plain),
                 "sealed": B._facts(sealed)}), encoding="utf-8")
            plan = SM.ServerMetadataPlan(enabled=True, source="repository", path=PATH)
        else:
            planted.rename(_made(tmp_path / "host" / "bundles") / "SRV-01")
            plan = SM.ServerMetadataPlan(enabled=True, source="server", server_id="FILES-01", path="/bundles/SRV-01",
                                         listing_timeout_seconds=600)
        _line, report = SM.replay_phase(plan, phase="pre-database", label="R", source_server_id="SRV-01")
        return report

    go.ran = ran
    return go


def _made(folder: Path) -> Path:
    folder.mkdir(parents=True)
    return folder


@pytest.mark.parametrize("source", ["repository", "server"])
@pytest.mark.parametrize("how, why", HOW.items(), ids=HOW)
def test_a_bundle_that_is_not_what_this_node_exported_is_refused_and_nothing_is_replayed(tmp_path, replayed, source, how, why):
    report = replayed(source, _planted(tmp_path / "planted", how))

    assert replayed.ran == [], "a login somebody else wrote was made on the target"
    assert report["status"] == "SKIPPED" and why in report["error"], report


def test_the_refusal_says_how_a_signed_bundle_is_had(tmp_path):
    with pytest.raises(B.BundleError, match="export-instance-bundle --backup-id <an entry of SRV-01>") as refused:
        B.signed_when(_planted(tmp_path / "b", "no signature"), server_id="SRV-01")
    assert 'server_metadata.source "node"' in str(refused.value)


@pytest.mark.parametrize("source", ["repository", "server"])
def test_the_bundle_this_node_exported_is_replayed(tmp_path, replayed, source):
    report = replayed(source, _exported(tmp_path / "planted"))

    assert len(replayed.ran) == 1 and "CREATE LOGIN app" in replayed.ran[0] and report.get("ok", True), report


def test_the_export_signs_what_it_wrote_and_one_that_cannot_sign_is_a_failed_export(tmp_path, monkeypatch):
    plan = SM.ServerMetadataPlan(enabled=True)
    monkeypatch.setattr(SM.ServerMetadataPlan, "request", lambda self, **k: k)
    monkeypatch.setattr("dbabrain.backup_restore.instance_metadata.export_instance",
                        lambda request: _bundle(Path(request["output_dir"])) and {"ok": True})
    assert SM.export_for_backup(plan, server_id="SRV-01", bundle_dir=tmp_path / "one") == {"ok": True}
    assert B.signed_when(tmp_path / "one", server_id="SRV-01").endswith("Z")

    def no_key(*_a, **_k):
        raise data_signing.NoDataKey("this node holds no data key")

    monkeypatch.setattr(data_signing, "signer_here", no_key)
    outcome = SM.export_for_backup(plan, server_id="SRV-01", bundle_dir=tmp_path / "two")
    assert outcome["ok"] is False and "could not be signed: this node holds no data key" in outcome["error"]


def test_a_bundle_changed_on_the_node_after_its_export_is_not_carried(tmp_path, monkeypatch, keys):  # noqa: F811
    monkeypatch.setattr(B.common_cli, "run", lambda *_a, **_k: pytest.fail("it was pushed"))
    with pytest.raises(B.BundleError, match="mis_signed"):
        B.carry_to_repository(SimpleNamespace(server_id="SRV-01"), bundle_dir=_planted(tmp_path / "b", "a file changed"),
                              repository_path=PATH, repository_host={}, app_config=None, secrets={}, passphrase="p")
