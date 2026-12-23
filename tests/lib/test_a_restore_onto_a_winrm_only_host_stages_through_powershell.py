"""A restore onto a Windows host that answers WinRM only is staged, timed and its key placed over PowerShell (1.510).

APP-DB (ORD 504, 2026-12-05) answers WinRM and SMB, no SSH - like every Windows SQL Server of this estate.
The restore onto Windows was built on Windows OpenSSH: the staging walked, made, marked and timed over
SFTP, the certificate pair pushed over SFTP, and a WinRM target refused by name before anything moved. So
SALESDB_STG came back by hand, in nine steps, its plain copies left in three places. The operator: *it should
be fully automatic, like a backup*.

What holds it now, each test one job:

* a WinRM target is taken for a restore **from the repository** (each file decrypted on its way and
  streamed over WinRM) and refused for a copy from the server, which reads both hosts over SFTP;
* the target's host block and login say ``winrm``, so every command on the target - the staging, the
  hashes, the verified deletes - opens PowerShell remoting, never SSH;
* the staging's SFTP calls are answered over WinRM by ``WinrmFiles`` - the folder listed, made, marked,
  probed and timed - and SFTP itself is never asked for;
* the free space is read by PowerShell over the same session;
* the certificate pair is streamed to its path, never through the host's %TEMP%, and its count held to
  what was sent;
* a WinRM login is a target's only: a copy's source is read over SFTP.
"""

from __future__ import annotations

import errno
import hashlib
from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import backup, restore_by_id, restore_script
from dbabrain.common import backup_copy, cli_backup_copy, filecopy, filetransfer, hostcmd, remote_exec
from dbabrain.lib.restore import windows as windows_target

STAGE = "C:/SQLBK_RESTORE/SALES_PIT"


# --------------------------------------------------------------------------- #
# What a Windows target may be reached by
# --------------------------------------------------------------------------- #
def test_a_winrm_target_is_taken_for_a_restore_from_the_repository():
    assert windows_target.refusal(db_type="sqlserver", access="winrm", container="", target_dir=STAGE,
                                  restore_from="repository") == ""


@pytest.mark.parametrize("restore_from", ["server", "", None])
def test_a_winrm_target_is_refused_for_a_copy_from_the_server(restore_from):
    said = windows_target.refusal(db_type="sqlserver", access="winrm", container="", target_dir=STAGE,
                                  restore_from=restore_from)
    assert "restore it from the repository" in said


def test_a_windows_target_reached_by_wmi_is_refused():
    said = windows_target.refusal(db_type="sqlserver", access="wmi", container="", target_dir=STAGE,
                                  restore_from="repository")
    assert "reached by wmi" in said


# --------------------------------------------------------------------------- #
# The target's host block and login
# --------------------------------------------------------------------------- #
def _target(**over):
    values = {"host": "sales-db.example.test", "port": 5985, "username": "corp\\dba", "key_file": None,
              "password_ref": "SALES_WINRM", "platform": "windows", "access": "winrm", "ssl": False,
              "container_name": "", "server_id": "SALES"}
    values.update(over)
    return SimpleNamespace(**values)


def _job(**over):
    values = {"restore_id": "SALES_PIT", "label": "SALES_PIT (sqlserver)", "db_type": "sqlserver", "server_id": "SALES",
              "target_server_id": "SALES", "target_container": "", "target_backup_dir": STAGE,
              "target_visible_dir": "", "restore_from": "repository"}
    values.update(over)
    return SimpleNamespace(**values)


def test_the_host_block_of_a_winrm_target_says_winrm_with_its_password_and_no_sudo(monkeypatch):
    monkeypatch.setattr(backup, "resolve_ssh_target", lambda *a, **k: _target())

    block = restore_by_id._host_block(_job(), data_dir=None, load_secrets=lambda: {"SALES_WINRM": "pw"})

    assert block["access"] == "winrm" and block["runtime"] == "windows" and block["port"] == 5985
    assert block["password"] == "pw" and "sudo" not in block and "key_file" not in block
    assert hostcmd.parse_host(block).is_winrm


def test_a_winrm_target_restoring_from_the_server_is_refused_before_anything_is_copied(monkeypatch):
    monkeypatch.setattr(backup, "resolve_ssh_target", lambda *a, **k: _target())

    with pytest.raises(restore_by_id.RestoreByIdError, match="restore it from the repository"):
        restore_by_id._host_block(_job(restore_from="server"), data_dir=None,
                                  load_secrets=lambda: pytest.fail("no secret is read for a refused restore"))


def test_the_staging_login_and_its_host_block_say_winrm(monkeypatch):
    import dbabrain.lib.data_sources as data_sources

    monkeypatch.setattr(data_sources, "resolve_ssh_password", lambda **k: "pw")

    login = restore_script._ssh_login(_target(), data_dir=None, key=None, key_base64=None)
    block = restore_script._ssh_host_block(login)

    assert login["method"] == "winrm" and login["platform"] == "windows" and "key_file" not in login
    assert block["access"] == "winrm" and block["runtime"] == "windows" and "method" not in block
    assert hostcmd.parse_host(block).is_winrm


def test_an_ssh_target_keeps_the_login_it_always_had(monkeypatch):
    import dbabrain.lib.data_sources as data_sources

    monkeypatch.setattr(data_sources, "resolve_ssh_password", lambda **k: "pw")

    login = restore_script._ssh_login(_target(access="ssh", port=22), data_dir=None, key=None, key_base64=None)

    assert "method" not in login and restore_script._ssh_host_block(login)["access"] == "ssh"


# --------------------------------------------------------------------------- #
# The staging's SFTP calls, answered over WinRM
# --------------------------------------------------------------------------- #
class _Session:
    """A WinRM session as WinrmFiles sees it: each command one answer, every command kept."""

    def __init__(self, *answers: str, exit_code: int = 0) -> None:
        self.access = SimpleNamespace(host="sales-db.example.test", method="winrm", platform="windows")
        self.answers = list(answers)
        self.exit_code = exit_code
        self.sent: list[str] = []

    def run(self, script, **_kwargs):
        self.sent.append(script)
        return SimpleNamespace(exit_code=self.exit_code, stdout=self.answers.pop(0) if self.answers else "",
                               stderr="refused")


def test_a_folder_is_listed_with_each_entrys_kind_size_and_time():
    session = _Session("ENTRY\tF\t1024\t1765000000\ta.bak\nENTRY\tD\t0\t1765000001\tLOG\n")

    entries = remote_exec.WinrmFiles(session).listdir_attr("/C:/SQLBK_RESTORE/SALES_PIT")

    assert [(e.filename, e.st_size, e.st_mtime) for e in entries] == [("a.bak", 1024, 1765000000), ("LOG", 0, 1765000001)]
    assert not entries[0].st_mode & 0o040000 and entries[1].st_mode & 0o040000
    assert "'C:\\SQLBK_RESTORE\\SALES_PIT'" in session.sent[0]


def test_a_folder_that_is_not_there_is_no_such_file_as_sftp_says_it():
    with pytest.raises(FileNotFoundError) as raised:
        remote_exec.WinrmFiles(_Session("MISSING")).listdir_attr("/C:/nowhere")

    assert raised.value.errno == errno.ENOENT


def test_a_command_the_host_refuses_is_an_error_not_an_empty_folder():
    with pytest.raises(OSError, match="refused"):
        remote_exec.WinrmFiles(_Session("", exit_code=1)).listdir_attr("/C:/SQLBK_RESTORE")


def test_a_small_file_is_written_whole_from_its_bytes():
    session = _Session("")

    with remote_exec.WinrmFiles(session).open("/C:/SQLBK_RESTORE/SALES_PIT/.dbabrain-staging", "w") as handle:
        handle.write(b"dbabrain restore staging directory")

    assert "WriteAllBytes('C:\\SQLBK_RESTORE\\SALES_PIT\\.dbabrain-staging'" in session.sent[0]
    assert "ZGJhYnJhaW4gcmVzdG9yZSBzdGFnaW5nIGRpcmVjdG9yeQ==" in session.sent[0]


def test_a_file_is_never_read_over_this_way():
    with pytest.raises(OSError, match="only written whole"):
        remote_exec.WinrmFiles(_Session()).open("/C:/x/a.bak", "r")


def test_a_staged_file_is_given_its_backups_time_in_utc():
    session = _Session("")

    remote_exec.WinrmFiles(session).utime("/C:/SQLBK_RESTORE/SALES_PIT/a.bak", (1765000000, 1765000000))

    assert "LastWriteTimeUtc" in session.sent[0] and "AddSeconds(1765000000)" in session.sent[0]


def _dated(count: int) -> list[tuple[str, int]]:
    return [(f"/C:/SQLBK_RESTORE/SALES_PIT/{number}.trn", 1765000000 + number) for number in range(count)]


def test_many_staged_files_are_timed_fifty_to_a_command():
    """One command a file: 1,104 logs waited minutes after the last byte had landed (ORD 531, run 26356)."""
    session = _Session(*["\n".join(f"TIMED\t{number}" for number in range(size)) for size in (50, 50, 20)])

    assert remote_exec.WinrmFiles(session).utime_many(_dated(120)) == {}

    assert len(session.sent) == 3
    assert "'1765000000|C:\\SQLBK_RESTORE\\SALES_PIT\\0.trn'" in session.sent[0]
    assert "'1765000119|C:\\SQLBK_RESTORE\\SALES_PIT\\119.trn'" in session.sent[2]


def test_a_file_that_could_not_be_timed_is_named_with_its_reason_and_the_others_are_timed():
    session = _Session("TIMED\t0\nNOT\t1\tNo such file")
    files = remote_exec.WinrmFiles(session)
    target = SimpleNamespace(access=SimpleNamespace(host="sales-db.example.test", method="winrm", platform="windows"),
                             staging_files=lambda: files)

    answer = backup_copy.finish_staging(target, "/C:/SQLBK_RESTORE/SALES_PIT",
                                        [("0.trn", 1765000000), ("1.trn", 1765000001), ("2.trn", 1765000002),
                                         ("undated.trn", None)])

    assert answer == {"timed": 1, "not_timed": [
        {"path": "/C:/SQLBK_RESTORE/SALES_PIT/1.trn", "reason": "No such file"},
        {"path": "/C:/SQLBK_RESTORE/SALES_PIT/2.trn", "reason": "the host said nothing about it"}]}
    assert len(session.sent) == 1 and "undated" not in session.sent[0]


class _MemFiles:
    """The staging's files as WinrmFiles would answer them, in memory."""

    def __init__(self, files: dict[str, int] | None = None) -> None:
        self.files = dict(files or {})
        self.dirs: set[str] = set()
        self.written: dict[str, bytes] = {}

    def listdir_attr(self, path):
        if path not in self.dirs:
            raise FileNotFoundError(errno.ENOENT, "No such file", path)
        out = [SimpleNamespace(filename=p[len(path) + 1:], st_mode=0o100644, st_size=s, st_mtime=0)
               for p, s in self.files.items() if p.rsplit("/", 1)[0] == path]
        out += [SimpleNamespace(filename=d[len(path) + 1:], st_mode=0o040755, st_size=0, st_mtime=0)
                for d in self.dirs if d.rsplit("/", 1)[0] == path]
        return out

    def stat(self, path):
        if path not in self.dirs and path not in self.files:
            raise FileNotFoundError(errno.ENOENT, "No such file", path)

    def mkdir(self, path):
        self.dirs.add(path)

    def open(self, path, mode="w"):
        files = self

        class _W:
            def __enter__(self):
                return self

            def write(self, data):
                files.written[path] = data if isinstance(data, bytes) else data.encode()
                files.files[path] = len(files.written[path])

            def __exit__(self, *_a):
                return None

        return _W()

    def remove(self, path):
        self.files.pop(path, None)

    def utime(self, path, times):
        self.files.setdefault(path, 0)


class _WinrmTarget:
    def __init__(self, files: _MemFiles, free: int = 10 << 30) -> None:
        self.access = SimpleNamespace(host="sales-db.example.test", method="winrm", platform="windows")
        self.files = files
        self.free = free
        self.scripts: list[str] = []

    def staging_files(self):
        return self.files

    def sftp(self):
        pytest.fail("a WinRM target was asked for SFTP")

    def run(self, script, **_kwargs):
        self.scripts.append(script)
        return SimpleNamespace(exit_code=0, stdout=f"FREE {self.free}\n", stderr="")


def test_a_winrm_staging_is_made_marked_and_measured_without_sftp():
    files = _MemFiles()
    target = _WinrmTarget(files)

    result = backup_copy.prepare_target(target_session=target, target_dir="/C:/SQLBK_RESTORE/SALES_PIT",
                                        incoming=[("SALESDB_STG/FULL/a.bak", 100), ("SALESDB_STG/LOG/b.trn", 10)])

    assert "/C:/SQLBK_RESTORE/SALES_PIT/.dbabrain-staging" in files.written
    assert {"/C:/SQLBK_RESTORE/SALES_PIT/SALESDB_STG/FULL", "/C:/SQLBK_RESTORE/SALES_PIT/SALESDB_STG/LOG"} <= files.dirs
    assert [rel for rel, _size, _m in result.pending] == ["SALESDB_STG/FULL/a.bak", "SALESDB_STG/LOG/b.trn"]


def test_a_winrm_targets_free_space_is_read_by_powershell_over_the_session():
    target = _WinrmTarget(_MemFiles(), free=123456789)

    assert backup_copy._target_free_bytes(target, "/C:/SQLBK_RESTORE/SALES_PIT") == 123456789
    assert "GetPathRoot" in target.scripts[0]


def test_each_staged_file_is_timed_over_winrm():
    files = _MemFiles({"/C:/SQLBK_RESTORE/SALES_PIT/a.bak": 100})

    answer = backup_copy.finish_staging(_WinrmTarget(files), "/C:/SQLBK_RESTORE/SALES_PIT", [("a.bak", 1765000000)])

    assert answer == {"timed": 1, "not_timed": []}


def test_the_staging_command_opens_winrm_for_a_winrm_target(monkeypatch):
    opened = []
    monkeypatch.setattr(filecopy, "_winrm", lambda login, role: opened.append((login["host"], role)) or "session")

    session = cli_backup_copy._open({"method": "winrm", "platform": "windows", "host": "sales-db.example.test",
                                     "username": "corp\\dba", "password": "pw"}, role="target")

    assert session == "session" and opened == [("sales-db.example.test", "target")]


def test_a_winrm_login_is_never_a_copys_source():
    with pytest.raises(ValueError, match="target only"):
        cli_backup_copy._open({"method": "winrm", "platform": "windows", "host": "sales-db.example.test",
                               "username": "corp\\dba", "password": "pw"}, role="source")


# --------------------------------------------------------------------------- #
# The certificate pair, streamed
# --------------------------------------------------------------------------- #
class _PushSession:
    def __init__(self, *, lie: bool = False) -> None:
        self.landed: dict[str, bytes] = {}
        self.lie = lie

    def put_stream(self, path, chunks):
        data = b"".join(chunks)
        self.landed[path] = data
        counted = data + (b"!" if self.lie else b"")
        return len(counted), hashlib.sha256(counted).hexdigest()

    def sftp(self):
        pytest.fail("the pair went over SFTP to a WinRM host")

    def close(self):
        return None


def _push(monkeypatch, tmp_path, session):
    pair = tmp_path / "dbabrain_backup_cert.pvk"
    pair.write_bytes(b"PRIVATE KEY" * 50)
    monkeypatch.setattr(filetransfer, "open_session", lambda host: session)
    monkeypatch.setattr(filetransfer, "_ensure_dir", lambda host, directory: None)
    monkeypatch.setattr(filetransfer, "run", lambda host, command, **k: {
        "stdout": hashlib.sha256(pair.read_bytes()).hexdigest()})
    return pair, filetransfer.push({
        "host": {"runtime": "windows", "access": "winrm", "host": "sales-db.example.test", "username": "corp\\dba",
                 "password": "pw"},
        "local_path": str(pair), "remote_path": "C:/SQLBK_RESTORE/SALES_PIT/__dbabrain_cert/dbabrain_backup_cert.pvk"})


def test_the_certificate_pair_is_streamed_to_its_path_over_winrm(monkeypatch, tmp_path):
    session = _PushSession()

    pair, answer = _push(monkeypatch, tmp_path, session)

    assert session.landed == {"C:/SQLBK_RESTORE/SALES_PIT/__dbabrain_cert/dbabrain_backup_cert.pvk": pair.read_bytes()}
    assert answer["sha256"] == hashlib.sha256(pair.read_bytes()).hexdigest()


def test_a_pair_the_host_did_not_write_as_sent_fails_the_push(monkeypatch, tmp_path):
    with pytest.raises(filetransfer.FileTransferError, match="the host wrote"):
        _push(monkeypatch, tmp_path, _PushSession(lie=True))
