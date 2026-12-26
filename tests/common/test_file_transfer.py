"""Moving named files must refuse rather than half-succeed.

Every rule tested here is a failure this repository has already had somewhere else. A backup
piece that arrives truncated looks complete to everything downstream — ``copy_backup`` learned
that from smbclient and now re-fetches and finally refuses such files. A half-written file under
the real name is worse than no file, which is why ``transfer`` stages beside the destination and
renames atomically. This module is the manual-operations version of the same job, so it inherits
the same rules, and these tests are what stops them being quietly relaxed later.

The local packing path is exercised directly; the remote paths are argument-validation only,
because reaching a host is what the integration run against the CLOUD lab is for.
"""

from __future__ import annotations

import hashlib
import tarfile
import zipfile

import pytest

from dbabrain.common import file_transfer


def _write(directory, name, content=b"backup-piece"):
    path = directory / name
    path.write_bytes(content)
    return path


def test_packing_named_files_reports_a_checksum_of_what_it_actually_wrote(tmp_path):
    _write(tmp_path, "a.bkp")
    _write(tmp_path, "b.bkp", b"second-piece")
    archive = tmp_path / "out" / "set.tar"

    result = file_transfer.pack_files({
        "files": [str(tmp_path / "a.bkp"), str(tmp_path / "b.bkp")],
        "archive_path": str(archive),
    })

    assert result["ok"] is True
    assert result["file_count"] == 2
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert result["sha256"] == digest
    assert result["size_bytes"] == archive.stat().st_size
    with tarfile.open(archive) as opened:
        assert sorted(opened.getnames()) == ["a.bkp", "b.bkp"]


def test_a_folder_can_be_narrowed_to_the_files_that_matter(tmp_path):
    _write(tmp_path, "keep.bkp")
    _write(tmp_path, "ignore.log")
    archive = tmp_path / "set.zip"

    result = file_transfer.pack_files({
        "folder": str(tmp_path), "include": "*.bkp",
        "archive_path": str(archive), "format": "zip",
    })

    assert result["file_count"] == 1
    with zipfile.ZipFile(archive) as opened:
        assert opened.namelist() == ["keep.bkp"]


def test_per_member_checksums_are_off_unless_asked_for(tmp_path):
    """Hashing every member re-reads every byte, and these sets are measured in GB — so the
    expensive answer has to be requested, never assumed."""
    _write(tmp_path, "a.bkp")
    request = {"files": [str(tmp_path / "a.bkp")], "archive_path": str(tmp_path / "s.tar")}

    assert file_transfer.pack_files(dict(request))["files"] is None

    request["archive_path"] = str(tmp_path / "s2.tar")
    request["checksum_files"] = True
    members = file_transfer.pack_files(request)["files"]
    assert members[0]["sha256"] == hashlib.sha256(b"backup-piece").hexdigest()


def test_an_existing_archive_is_never_replaced_by_accident(tmp_path):
    _write(tmp_path, "a.bkp")
    archive = _write(tmp_path, "set.tar", b"someone-elses-archive")
    request = {"files": [str(tmp_path / "a.bkp")], "archive_path": str(archive)}

    with pytest.raises(file_transfer.FileTransferError, match="overwrite"):
        file_transfer.pack_files(dict(request))
    assert archive.read_bytes() == b"someone-elses-archive"

    request["overwrite"] = True
    assert file_transfer.pack_files(request)["ok"] is True


def test_a_missing_source_file_names_itself_instead_of_producing_a_short_archive(tmp_path):
    with pytest.raises(file_transfer.FileTransferError, match="do not exist"):
        file_transfer.pack_files({
            "files": [str(tmp_path / "absent.bkp")],
            "archive_path": str(tmp_path / "set.tar"),
        })


def test_an_archive_that_would_be_empty_is_an_error_not_an_empty_archive(tmp_path):
    """An empty archive is the shape of a successful transfer of nothing, and it is exactly what
    an operator would restore from without noticing."""
    (tmp_path / "sub").mkdir()
    with pytest.raises(file_transfer.FileTransferError, match="empty"):
        file_transfer.pack_files({
            "folder": str(tmp_path), "include": "*.nothing",
            "archive_path": str(tmp_path / "set.tar"),
        })


def test_files_and_folder_are_mutually_exclusive(tmp_path):
    with pytest.raises(file_transfer.FileTransferError, match="exactly one"):
        file_transfer.pack_files({
            "files": [str(tmp_path / "a.bkp")], "folder": str(tmp_path),
            "archive_path": str(tmp_path / "set.tar"),
        })


def test_include_without_folder_is_rejected_rather_than_silently_ignored(tmp_path):
    """A filter that does nothing is worse than an error: the operator believes it narrowed the
    set and ships whatever the unfiltered list happened to be."""
    with pytest.raises(file_transfer.FileTransferError, match="include"):
        file_transfer.pack_files({
            "files": [str(tmp_path / "a.bkp")], "include": "*.bkp",
            "archive_path": str(tmp_path / "set.tar"),
        })


def test_an_unknown_archive_format_is_refused_before_anything_is_written(tmp_path):
    _write(tmp_path, "a.bkp")
    with pytest.raises(file_transfer.FileTransferError, match="tar, tar.gz or zip"):
        file_transfer.pack_files({
            "files": [str(tmp_path / "a.bkp")],
            "archive_path": str(tmp_path / "set.rar"), "format": "rar",
        })
    assert not (tmp_path / "set.rar").exists()


def test_sending_a_file_that_is_not_there_fails_before_a_connection_is_opened(tmp_path):
    """Resolving a host costs an SSH connect; a caller that named a file that does not exist
    should not pay for one, and should not appear in the host's auth log either."""
    with pytest.raises(file_transfer.FileTransferError, match="does not exist"):
        file_transfer.send_file({
            "target": "no-such-server", "local_path": str(tmp_path / "absent.bkp"),
            "remote_path": "/tmp/absent.bkp",
        })


def test_a_relative_local_path_resolves_against_the_tool_root_not_the_working_directory():
    """The daemon's cwd is not something a caller can predict, so a relative path that meant one
    file on the master and another on the worker would be a silent mis-delivery."""
    resolved = file_transfer._resolve_local("runtime/incoming/x.bkp")
    assert resolved.is_absolute()
    assert resolved == file_transfer.TOOL_ROOT / "runtime" / "incoming" / "x.bkp"


class _FakeSsh:
    """An SSH session that is a dict of remote files: what send_file calls on it."""

    def __init__(self, files):
        self.files = files

    def mkdirs(self, _path):
        pass

    def put(self, local, remote):
        self.files[remote] = local.read_bytes()

    def sftp(self):
        return self

    def utime(self, *_a):
        pass

    def remove(self, path):
        self.files.pop(path, None)

    def close(self):
        pass


def test_a_file_of_the_same_size_is_replaced_when_the_request_says_overwrite(tmp_path, monkeypatch):
    """Over SSH only the size is compared. A build context changed by one line kept its size and was
    skipped, though the request said overwrite - and an old image was built from it (2026-12-02)."""
    from types import SimpleNamespace

    files = {"/b/ctx.tar": b"old!"}
    session = _FakeSsh(files)
    target = SimpleNamespace(host="h", server_id="H", describe=lambda: "h")
    monkeypatch.setattr(file_transfer, "_open", lambda request, **_k: (target, session))
    monkeypatch.setattr(file_transfer, "_remote_size", lambda _s, path: len(files[path]) if path in files else None)

    def replace(_s, staged, final):
        files[final] = files.pop(staged)
        return "rename"

    monkeypatch.setattr(file_transfer, "_atomic_replace", replace)
    local = tmp_path / "ctx.tar"
    local.write_bytes(b"new!")
    unasked = file_transfer.send_file({"local_path": str(local), "remote_path": "/b/ctx.tar"})
    assert unasked["status"] == file_transfer.STATUS_SKIPPED_EXISTS and files["/b/ctx.tar"] == b"old!"
    asked = file_transfer.send_file({"local_path": str(local), "remote_path": "/b/ctx.tar", "overwrite": True})
    assert asked["status"] == file_transfer.STATUS_REPLACED and files["/b/ctx.tar"] == b"new!"


@pytest.mark.parametrize("given, said", [
    ({"files": ["/b/x.bak"], "folder": "/b"}, "this request gives both"),
    ({}, "it gives neither"),
])
def test_a_request_naming_files_and_folder_both_or_neither_is_told_what_each_is(tmp_path, given, said):
    """G-07 (ORD 504): after 58 decrypted files the refusal did not say which to drop, nor that files are whole paths
    and folder a directory a glob narrows."""
    with pytest.raises(file_transfer.FileTransferError) as refused:
        file_transfer.pack_files({"archive_path": str(tmp_path / "a.tar"), **given})
    text = str(refused.value)
    assert said in text and "whole paths" in text and "include" in text


def _packed_with(monkeypatch, **request) -> str:
    """The one line ``pack_files`` hands the host's shell to build the archive."""
    from types import SimpleNamespace

    lines: list[str] = []
    target = SimpleNamespace(host="h", server_id="H", describe=lambda: "h", access={"platform": "linux"})
    sizes = iter([None, 9])
    monkeypatch.setattr(file_transfer, "_open", lambda _request, **_k: (target, _FakeSsh({})))
    monkeypatch.setattr(file_transfer, "_shell_of", lambda _target: "bash")
    monkeypatch.setattr(file_transfer, "_remote_size", lambda _s, _path: next(sizes))
    monkeypatch.setattr(file_transfer, "_run_checked", lambda _s, command, **_k: lines.append(command) or "0" * 64)
    monkeypatch.setattr(file_transfer, "_atomic_replace", lambda _s, staged, final: "rename")
    file_transfer.pack_files({"server_id": "H", "folder": "/b/my set", "archive_path": "/b/out.a", **request})
    return lines[0]


@pytest.mark.parametrize("fmt", ["zip", "tar", "tar.gz"])
@pytest.mark.parametrize("include", ["x; touch /tmp/p", "$(id)", "`id`", "a b.bak", "x' ; id ; '", "*.bak", "-T", "a\nid"])
def test_the_glob_reaches_find_as_one_word_and_never_the_shell(monkeypatch, fmt, include):
    """The zip branch put ``include`` into the line as it came: `x; <command>` ran the command as the host's login, at
    a level that may not run one (ORD 572, N-02). Read as the shell reads it - words, and operators of their own."""
    import shlex

    line = _packed_with(monkeypatch, format=fmt, include=include)
    reader = shlex.shlex(line, posix=True, punctuation_chars=True)
    reader.whitespace_split = True
    words = list(reader)

    assert words[words.index("-name") + 1] == include
    assert [word for word in words if set(word) <= set("();<>|&")] == ["&&", "|"], "the line's own two operators"
    assert words[words.index("|") + 1] == ("zip" if fmt == "zip" else "tar")


def test_a_folder_with_no_glob_is_packed_whole(monkeypatch):
    assert _packed_with(monkeypatch, format="zip") == "cd '/b/my set' && zip -q -0 -r /b/out.a.dbabrain_partial ."


# ---------------------------------------------------------------------------
# A disk that is full
# ---------------------------------------------------------------------------
FULL = OSError(28, "No space left on device")


def test_a_file_a_full_disk_refused_leaves_nothing_there_and_says_so(tmp_path, monkeypatch):
    """What had arrived stayed under its temporary name, on the one disk that had no room for it."""
    from types import SimpleNamespace

    files = {"/b/other.bak": b"kept"}

    class Full(_FakeSsh):
        def put(self, local, remote):
            self.files[remote] = local.read_bytes()[:3]
            raise OSError("Failure")

    monkeypatch.setattr(file_transfer, "_open", lambda request, **_k: (
        SimpleNamespace(host="h", server_id="H", describe=lambda: "h"), Full(files)))
    monkeypatch.setattr(file_transfer, "_remote_size", lambda _s, path: len(files[path]) if path in files else None)
    local = tmp_path / "full.bak"
    local.write_bytes(b"a whole backup")

    with pytest.raises(file_transfer.FileTransferError, match="disk may be full") as said:
        file_transfer.send_file({"local_path": str(local), "remote_path": "/b/full.bak"})

    assert "/b/full.bak on h" in str(said.value) and files == {"/b/other.bak": b"kept"}


def test_an_archive_a_hosts_full_disk_refused_is_not_there_in_part(monkeypatch):
    from types import SimpleNamespace

    files = {"/b/set.tar": b"the archive of last week"}

    def full(_session, command, **_kwargs):
        files["/b/set.tar.dbabrain_partial"] = b"half"
        raise file_transfer.FileTransferError("h: building /b/set.tar failed: tar: No space left on device")

    monkeypatch.setattr(file_transfer, "_open", lambda _request, **_k: (
        SimpleNamespace(host="h", server_id="H", describe=lambda: "h", access={"platform": "linux"}), _FakeSsh(files)))
    monkeypatch.setattr(file_transfer, "_shell_of", lambda _target: "bash")
    monkeypatch.setattr(file_transfer, "_remote_size", lambda _s, path: len(files[path]) if path in files else None)
    monkeypatch.setattr(file_transfer, "_run_checked", full)

    with pytest.raises(file_transfer.FileTransferError, match="No space left on device"):
        file_transfer.pack_files({"server_id": "H", "folder": "/b/set", "archive_path": "/b/set.tar", "overwrite": True})

    assert files == {"/b/set.tar": b"the archive of last week"}


@pytest.mark.parametrize("fmt", ["tar", "tar.gz", "zip"])
def test_an_archive_a_full_disk_refused_is_not_there_in_part(tmp_path, monkeypatch, fmt):
    """And the archive it was to replace is still whole: it was opened for writing first, and was gone either way."""
    import tarfile
    import zipfile

    piece, archive = _write(tmp_path, "piece.bkp"), tmp_path / "set.archive"
    archive.write_bytes(b"the archive of last week")

    def full(*_args, **_kwargs):
        raise FULL

    monkeypatch.setattr(tarfile.TarFile, "add", full)
    monkeypatch.setattr(zipfile.ZipFile, "write", full)

    with pytest.raises(file_transfer.FileTransferError, match="No space left on device"):
        file_transfer.pack_files({"files": [str(piece)], "archive_path": str(archive), "format": fmt, "overwrite": True})

    assert archive.read_bytes() == b"the archive of last week"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["piece.bkp", "set.archive"]
