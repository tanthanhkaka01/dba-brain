"""A restore's plaintext reaches a Windows host that answers WinRM only - never a file anywhere else (1.510).

APP-DB (2026-12-05, ORD 504) answers WinRM (5985) and SMB (445), no SSH. Every restore onto Windows was
built on SSH - the staging written over SFTP - so SALESDB_STG was restored by hand: decrypted on the
repository, packed, fetched to the operator's PC, sent over WinRM, unpacked. The plain copies sat on the
repository and the PC until the operator asked; his words: *no plain copy anywhere but the target*.

What holds it now:

* a target login may say ``method: winrm`` - and must then say ``platform: windows``, the only kind of
  host that answers it;
* ``fetch-decrypted-file`` onto such a login streams the plaintext from the decrypting stream into a
  partial name over the remoting pipeline: nothing is written on this machine;
* the file takes its name only when the ``.age`` read, the plaintext decrypted, the target's own count
  while writing AND the partial read back on the target are each the stated facts; anything else
  removes the partial and leaves the name alone;
* a wrong key, a damaged file or a target that stops part way fails the file the same way.
"""

from __future__ import annotations

import hashlib
import io

import pytest

from dbabrain.common import filecopy, repoencrypt

pyrage = pytest.importorskip("pyrage")
from pyrage import x25519  # noqa: E402

PLAIN = b"TAPE" + bytes(range(256)) * 900  # > one remoting block, so the stream is cut and joined again
TARGET = "C:/SQLBK_RESTORE/T_PRO_PIT/SALESDB_STG/FULL/SALESDB_STG_FULL_1.bak"
ON_HOST = "C:\\SQLBK_RESTORE\\T_PRO_PIT\\SALESDB_STG\\FULL\\SALESDB_STG_FULL_1.bak"
WINRM_LOGIN = {"method": "winrm", "host": "sales-db.example.test", "port": 5985, "username": "corp\\dba",
               "password": "pw", "platform": "windows"}


class _Host:
    """A Windows host as WinRM shows it: files by their backslash path, written only through put_stream."""

    def __init__(self, *, lie_while_writing: bool = False, corrupt_on_disk: bool = False,
                 stop_after: int | None = None) -> None:
        self.files: dict[str, bytes] = {}
        self.lie_while_writing = lie_while_writing
        self.corrupt_on_disk = corrupt_on_disk
        self.stop_after = stop_after
        self.closed = False

    def put_stream(self, remote_path: str, chunks):
        data = bytearray()
        for chunk in chunks:
            data += chunk
            if self.stop_after is not None and len(data) >= self.stop_after:
                raise RuntimeError("the link dropped")
        self.files[remote_path] = bytes(data[:-1] + b"X") if self.corrupt_on_disk else bytes(data)
        counted = bytes(data) + (b"!" if self.lie_while_writing else b"")
        return len(counted), hashlib.sha256(counted).hexdigest()

    def file_facts(self, path: str):
        if path not in self.files:
            return None
        return len(self.files[path]), hashlib.sha256(self.files[path]).hexdigest()

    def move_onto(self, staged: str, destination: str) -> None:
        self.files[destination] = self.files.pop(staged)

    def remove(self, path: str) -> None:
        self.files.pop(path, None)

    def close(self) -> None:
        self.closed = True


def _request(sealed: bytes, identity, **extra):
    return {"source": {"host": "repo.example.test"}, "path": "/mnt/nas/SRC/SALESDB_STG/FULL/SALESDB_STG_FULL_1.bak.age",
            "size_bytes": len(sealed), "sha256": hashlib.sha256(sealed).hexdigest(),
            "target": WINRM_LOGIN, "target_path": TARGET, "file_name": "SALESDB_STG_FULL_1.bak",
            "plain_size_bytes": len(PLAIN), "plain_sha256": hashlib.sha256(PLAIN).hexdigest(),
            "identity": str(identity), "transfer": "cat", "overwrite": True, "stall_seconds": 300,
            "timeout_seconds": 600, **extra}


def _sealed():
    identity = x25519.Identity.generate()
    return identity, pyrage.encrypt(PLAIN, [identity.to_public()])


def test_the_plaintext_lands_on_the_target_under_its_name_and_nowhere_else(tmp_path, monkeypatch):
    identity, sealed = _sealed()
    host = _Host()
    monkeypatch.chdir(tmp_path)

    answer = repoencrypt.fetch_decrypted_file(_request(sealed, identity),
                                              open_reader=lambda source, where: io.BytesIO(sealed),
                                              open_target=lambda login: host)

    assert answer["restored"] is True and answer["target_path"] == TARGET
    assert host.files == {ON_HOST: PLAIN}
    assert host.closed
    assert list(tmp_path.iterdir()) == []  # not one byte written on this machine


@pytest.mark.parametrize("host, said", [
    (_Host(lie_while_writing=True), "the target counted"),
    (_Host(corrupt_on_disk=True), "read back on the target"),
])
def test_a_file_the_target_does_not_hold_as_stated_never_takes_its_name(host, said):
    identity, sealed = _sealed()

    with pytest.raises(repoencrypt.RepoEncryptError, match=said):
        repoencrypt.fetch_decrypted_file(_request(sealed, identity),
                                         open_reader=lambda source, where: io.BytesIO(sealed),
                                         open_target=lambda login: host)

    assert host.files == {}  # the partial removed, the name never written


def test_a_damaged_age_file_is_not_restored():
    identity, sealed = _sealed()
    damaged = sealed[:-40] + bytes(40)
    host = _Host()

    with pytest.raises(repoencrypt.RepoEncryptError, match="cannot be decrypted|not restored"):
        repoencrypt.fetch_decrypted_file({**_request(sealed, identity), "size_bytes": len(damaged),
                                          "sha256": hashlib.sha256(damaged).hexdigest()},
                                         open_reader=lambda source, where: io.BytesIO(damaged),
                                         open_target=lambda login: host)

    assert host.files == {}


def test_the_wrong_key_restores_nothing():
    _identity, sealed = _sealed()
    host = _Host()

    with pytest.raises(repoencrypt.RepoEncryptError, match="cannot be decrypted"):
        repoencrypt.fetch_decrypted_file(_request(sealed, x25519.Identity.generate()),
                                         open_reader=lambda source, where: io.BytesIO(sealed),
                                         open_target=lambda login: host)

    assert host.files == {}


def test_a_target_that_stops_part_way_leaves_nothing_behind():
    identity, sealed = _sealed()
    host = _Host(stop_after=len(PLAIN) // 3)

    with pytest.raises(RuntimeError, match="the link dropped"):
        repoencrypt.fetch_decrypted_file(_request(sealed, identity),
                                         open_reader=lambda source, where: io.BytesIO(sealed),
                                         open_target=lambda login: host)

    assert host.files == {}


def test_a_file_already_there_is_left_alone_when_overwrite_is_false():
    identity, sealed = _sealed()
    host = _Host()
    host.files[ON_HOST] = b"the operator's own file"

    with pytest.raises(repoencrypt.RepoEncryptError, match="overwrite is false"):
        repoencrypt.fetch_decrypted_file(_request(sealed, identity, overwrite=False),
                                         open_reader=lambda source, where: pytest.fail("read"),
                                         open_target=lambda login: host)

    assert host.files == {ON_HOST: b"the operator's own file"}


def test_a_winrm_login_must_say_it_reaches_a_windows_host():
    assert filecopy.login_method(WINRM_LOGIN, role="target") == "winrm"
    assert filecopy.login_method({"host": "h"}, role="target") == "ssh"
    with pytest.raises(filecopy.FileCopyError, match='"platform": "windows"'):
        filecopy.login_method({"method": "winrm", "host": "h"}, role="target")
    with pytest.raises(filecopy.FileCopyError, match="method must be one of"):
        filecopy.login_method({"method": "telnet", "host": "h"}, role="target")
