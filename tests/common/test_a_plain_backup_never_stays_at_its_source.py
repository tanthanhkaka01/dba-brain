"""A plain backup never stays at its source: it is released there once its encrypted copy is proven (2.88.31).

The operator, 2026-12-08, after the Oracle 8i exports were set to keep their dumps on the database
server's own disk (`offload_delete_source` false, "kept 15 days at the source"): *why keep it on D:?
Keep it on the repository - that is how dbabrain backs up. The plain file must be deleted, nobody may
reach it; and a test must catch it - any case that breaks the principle is known at once.*

So this file holds:

* the release reaches every host dbabrain reaches: a Windows Server 2003 host (`wmi`, no PowerShell) has
  its file deleted over its drive's share, with every fact held first - size, sha256, unchanged while
  hashed - exactly as the PowerShell and POSIX scripts hold it; a new way of reaching a host trips a wire
  here until its delete exists;
* an export's dump (`exp` / `expdp`) may be released - only RMAN's pieces may not, RMAN owns them;
* the estate's own configuration: every active backup entry offloads, encrypts, and releases its plain
  files at the source. One that does not fails here, naming the entry.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from dbabrain.common import deleteverified as D
from dbabrain.common import filechecksum, hostcmd, smb
from dbabrain.lib import offload as O

REPO_ROOT = Path(__file__).resolve().parents[2]
DUMP = b"export dump bytes" * 1000
PATH = "D:\\ORABK_LAB\\LBR_FULL_20261207_152244Z.dmp"
SUBPATH = "ORABK_LAB\\LBR_FULL_20261207_152244Z.dmp"
WMI_HOST = {"runtime": "windows", "access": "wmi", "host": "192.0.2.36", "username": "HOST\\administrator",
            "password": "pw", "smb_min_protocol": "NT1"}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class FakeShare:
    """The host's D$ share, in memory: what smbclient would find, read and remove."""

    def __init__(self, files=None, folders=()):
        self.files = dict(files or {})
        self.folders = set(folders)
        self.mtime = {name: 1_765_000_000.0 for name in self.files}
        self.removed: list[str] = []
        self.on_read = None
        self.refuse_remove = ""
        self.keep_after_remove = False

    def stat_entry(self, request, path):
        assert request["min_protocol"] == "NT1" and request["share"] == "D$"
        if path in self.folders:
            return {"name": path, "size_bytes": 0, "modified_epoch": 1.0, "directory": True}
        if path not in self.files:
            return None
        return {"name": path, "size_bytes": len(self.files[path]), "modified_epoch": self.mtime[path],
                "directory": False}

    def read(self, request, path):
        data = self.files[path]
        if self.on_read:
            self.on_read(path)
        return _sha(data), len(data)

    def remove_file(self, request, path):
        assert path in self.files, "only a file that is there is ever removed"
        if self.refuse_remove:
            return self.refuse_remove
        self.removed.append(path)
        if not self.keep_after_remove:
            del self.files[path]
        return ""

    def count_entries(self, request, path):
        return sum(1 for name in [*self.files, *self.folders] if name.startswith(path + "\\"))

    def remove_empty_folder(self, request, path):
        self.removed.append(path)
        self.folders.discard(path)
        return ""


@pytest.fixture()
def share(monkeypatch):
    fake = FakeShare({SUBPATH: DUMP}, folders={"ORABK_LAB"})
    monkeypatch.setattr(smb, "stat_entry", fake.stat_entry)
    monkeypatch.setattr(smb, "remove_file", fake.remove_file)
    monkeypatch.setattr(smb, "count_entries", fake.count_entries)
    monkeypatch.setattr(smb, "remove_empty_folder", fake.remove_empty_folder)
    monkeypatch.setattr(filechecksum, "_read_share_file", fake.read)

    def no_command(*_a, **_k):
        raise AssertionError("a host with no PowerShell is never sent a script - its file is worked over its share")

    monkeypatch.setattr(D, "run", no_command)
    return fake


def _delete(**change):
    request = {"host": WMI_HOST, "path": PATH, "file_name": PATH.rsplit("\\", 1)[-1], "size_bytes": len(DUMP),
               "sha256": _sha(DUMP), "must_be_under": "D:\\ORABK_LAB", "timeout_seconds": 600, **change}
    return D.delete_verified_file(request)["file"]


# --------------------------------------------------------------------------- #
# A Windows Server 2003 host: deleted over its share, every fact held first
# --------------------------------------------------------------------------- #
def test_a_file_whose_every_fact_matches_is_deleted_over_the_share_and_looked_for_again(share):
    row = _delete()
    assert (row["status"], row["size_bytes_found"], row["sha256_found"]) == ("deleted", len(DUMP), _sha(DUMP))
    assert share.removed == [SUBPATH] and SUBPATH not in share.files


@pytest.mark.parametrize("change, reason", [
    ({"size_bytes": len(DUMP) + 1}, "bytes on the host"),
    ({"sha256": "0" * 64}, "checksum on the host is not the one stated"),
])
def test_a_file_that_differs_from_its_stated_facts_is_left_where_it_is(share, change, reason):
    row = _delete(**change)
    assert row["status"] == "refused" and reason in row["reason"]
    assert share.removed == [] and SUBPATH in share.files


def test_a_file_written_while_it_was_hashed_is_left_where_it_is(share):
    share.on_read = lambda path: share.mtime.__setitem__(path, share.mtime[path] + 60)
    row = _delete()
    assert row["status"] == "refused" and "changed while it was being hashed" in row["reason"]
    assert share.removed == []


def test_a_missing_file_is_not_found_and_a_folder_is_refused(share):
    assert _delete(path="D:\\ORABK_LAB\\gone.dmp", file_name="gone.dmp")["status"] == "not_found"
    share.folders.add("ORABK_LAB\\LBR.dmp")
    row = _delete(path="D:\\ORABK_LAB\\LBR.dmp", file_name="LBR.dmp")
    assert row["status"] == "refused" and "folder" in row["reason"] and share.removed == []


def test_a_delete_the_share_refuses_or_that_leaves_the_file_is_a_failure(share):
    share.refuse_remove = "NT_STATUS_SHARING_VIOLATION"
    assert _delete()["status"] == "failed"
    share.refuse_remove, share.keep_after_remove = "", True
    row = _delete()
    assert row["status"] == "failed" and "still there" in row["reason"]


def test_a_dry_run_measures_and_removes_nothing(share):
    row = _delete(dry_run=True)
    assert row["status"] == "skipped" and share.removed == []


def test_the_forced_delete_and_the_empty_folder_go_over_the_share_too(share):
    forced = D.delete_forced_file({"timeout_seconds": 600, "host": WMI_HOST, "path": PATH, "must_be_under": "D:\\ORABK_LAB", "force": True})
    assert forced["file"]["status"] == "deleted" and forced["file"]["sha256_found"] == _sha(DUMP)
    share.folders.add("ORABK_LAB\\old")
    share.files["ORABK_LAB\\old\\x.log"] = b"x"
    full = D.delete_empty_folder({"timeout_seconds": 600, "host": WMI_HOST, "path": "D:\\ORABK_LAB\\old", "must_be_under": "D:\\ORABK_LAB"})
    assert full["folder"]["status"] == "refused" and "ORABK_LAB\\old" not in share.removed
    del share.files["ORABK_LAB\\old\\x.log"]
    empty = D.delete_empty_folder({"timeout_seconds": 600, "host": WMI_HOST, "path": "D:\\ORABK_LAB\\old", "must_be_under": "D:\\ORABK_LAB"})
    assert empty["folder"]["status"] == "deleted"


def test_the_list_form_reaches_the_share_without_opening_a_session(share, monkeypatch):
    monkeypatch.setattr(D, "open_session", lambda host: pytest.fail("no session is opened to a wmi host"))
    answer = D.delete_verified_files({"timeout_seconds": 600, "host": WMI_HOST, "files": [
        {"path": PATH, "file_name": PATH.rsplit("\\", 1)[-1], "size_bytes": len(DUMP), "sha256": _sha(DUMP),
         "must_be_under": "D:\\ORABK_LAB"}]})
    assert answer["deleted"] == 1


def test_a_wmi_host_that_states_no_smb_dialect_is_refused_before_anything_is_reached(share):
    with pytest.raises(D.DeleteVerifiedError, match="smb_min_protocol"):
        _delete(host={**WMI_HOST, "smb_min_protocol": ""})
    assert share.removed == []


def test_every_way_dbabrain_reaches_a_host_has_its_way_to_delete_there():
    """A tripwire: a new access in ``hostcmd.ACCESSES`` must be given its delete - a release that cannot
    run there would leave every plain file at the source, refused once per pass."""
    assert set(hostcmd.ACCESSES) == {"ssh", "winrm", "wmi"}, (
        "a new way to reach a host: give delete-verified-file its path there (as wmi got its share), then add it here")


# --------------------------------------------------------------------------- #
# Which entries may release
# --------------------------------------------------------------------------- #
def _offload_raw(method: str) -> dict:
    return {**dict(O.OFFLOAD_FIELDS), "offload_enabled": True, "offload_server_id": "REPO", "offload_folder": "/r",
            "offload_delete_source": True, "oracle_backup_method": method}


@pytest.mark.parametrize("method", ["exp", "expdp"])
def test_an_export_entry_releases_its_dump_at_the_source(method):
    assert O.parse_backup_offload(_offload_raw(method), label="B", db_type="oracle").delete_source is True


@pytest.mark.parametrize("method", ["rman", ""])
def test_an_rman_entry_never_releases_a_piece_by_file(method):
    with pytest.raises(O.OffloadConfigError, match="RMAN owns its pieces"):
        O.parse_backup_offload(_offload_raw(method), label="B", db_type="oracle")


# --------------------------------------------------------------------------- #
# The estate: no active entry leaves a plain file at its source
# --------------------------------------------------------------------------- #
def _estate_entries() -> list[dict]:
    path = REPO_ROOT / "data" / "restore_config.json"
    if not path.exists():
        pytest.skip("no estate configuration in this tree")
    return [e for e in json.loads(path.read_text(encoding="utf-8"))["backup_restore"]["backups"] if e.get("active")]


def _not_stating(field: str, *, every: bool = False) -> list[str]:
    """Each active entry whose ``field`` is not true; ``every``: one line per entry, empty where it is."""
    lines = [f"{e['backup_id']}: {field} is {e.get(field)!r}" if e.get(field) is not True else ""
             for e in _estate_entries()]
    return lines if every else [line for line in lines if line]


def test_every_active_backup_entry_offloads_its_files_to_the_repository():
    broken = _not_stating("offload_enabled")
    assert not broken, "a backup that never leaves its server:\n" + "\n".join(broken)


def test_every_active_backup_entry_encrypts_its_repository_copies():
    broken = _not_stating("offload_encrypt")
    assert not broken, "a backup kept plain on the repository:\n" + "\n".join(broken)


def _rman(entry: dict) -> bool:
    """An Oracle entry RMAN backs up - any but an export (exp / expdp): RMAN owns its pieces, so they are
    released by RMAN's own DELETE OBSOLETE, never by file (lib.offload refuses offload_delete_source there)."""
    method = str(entry.get("oracle_backup_method") or "").strip().lower()
    return str(entry.get("db_type") or "").lower() == "oracle" and method not in O.EXPORT_METHODS


def test_every_active_backup_entry_releases_its_catalogued_files_at_the_source():
    # Every entry but RMAN's (2.2, 1.621): asked of A1A_ORA_RAC01_PRIDB_DB, true there was refused by the
    # loader, and every backup pass on the worker failed on it from 2026-12-15 14:40Z until it was set back.
    broken = [line for line, entry in zip(_not_stating("offload_delete_source", every=True), _estate_entries())
              if line and not _rman(entry)]
    assert not broken, "a plain backup would stay where anyone on its server can read it:\n" + "\n".join(broken)


def test_no_active_rman_entry_releases_its_pieces_by_file():
    broken = [e["backup_id"] for e in _estate_entries() if _rman(e) and e.get("offload_delete_source") is True]
    assert not broken, "RMAN owns these pieces - the loader refuses the entry, and every backup pass with it:\n" + \
        "\n".join(broken)


def test_every_active_entry_is_reached_where_its_release_can_run():
    entries = _estate_entries()  # skips first where the tree has no estate: data/db_instances.json is the operator's too
    instances = json.loads((REPO_ROOT / "data" / "db_instances.json").read_text(encoding="utf-8"))
    items = instances if isinstance(instances, list) else next(v for v in instances.values() if isinstance(v, list))
    access = {str(i.get("server_id")): str((i.get("cmd_access") or {}).get("method") or "") for i in items}
    for entry in entries:
        method = access.get(entry["server_id"], "")
        assert method in hostcmd.ACCESSES or method in ("local", "docker"), f"{entry['backup_id']}: reached over {method!r}"
        if method == "wmi":
            instance = next(i for i in items if i.get("server_id") == entry["server_id"])
            assert instance["cmd_access"].get("smb_min_protocol"), f"{entry['backup_id']}: no smb_min_protocol"
