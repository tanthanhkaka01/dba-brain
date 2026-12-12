"""SMB - list, fetch and delete files on a Windows share, and register the login Windows uses for it.

Until 0.24.0 the SQL Server restore reached its backup shares itself: ``smbclient`` on a Linux
worker, a local PowerShell ``Get-ChildItem`` / ``Remove-Item`` over a UNC path on a Windows master,
``cmdkey`` to store the login first. Each app that met a share would have grown its own way, and the
backup app already had three. The operator's rule (R10): an app does not reach a host itself - it
asks ``common.cli``. So the share is reached here, one way per platform, and the app keeps what is
its own - which files, which window, what counts as obsolete.

**One answer shape whatever reached the share.** ``smbclient`` where there is no UNC (a Linux node),
the UNC path itself where there is (Windows, after ``cmdkey``). A file is ``{"path", "name",
"size_bytes", "modified_epoch"}`` with ``path`` backslash-separated and relative to the directory
listed, which is the layout the restore stages into.

**Every value is in the request** (R09): the host, the share, the login and its password. The
password never reaches a command line - ``smbclient`` reads it from an auth file this module writes
0600 and deletes, and every request arrives on stdin (R14). On Windows the login is written to the
credential manager by ``CredWriteW`` itself (2.88.31): ``cmdkey /pass:`` put it on a command line, where
any process list showed it - the operator, 2026-12-08: *never expose a password*. Held by
``tests/common/test_no_secret_reaches_a_command_line.py``.

**A file dbabrain recorded on a host reached over WMI is deleted over its share** (2.88.31,
:func:`stat_entry`, :func:`remove_file`, :func:`count_entries`, :func:`remove_empty_folder`) - by
``delete-verified-file``, which hashes it over the same share and holds it to its stored facts first.
These four do no check of their own: they are that command's hands, never a CLI command.
"""

from __future__ import annotations

from dbabrain.lib import errors
from dbabrain.lib.secret_temp import secret_temp_dir
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

__all__ = ["SmbError", "delete", "get", "listing", "register_credential"]

#: A listing of one directory tree - not a transfer.
LIST_TIMEOUT_SECONDS = 600
#: One file: a full backup of a large database is many GB, so this is generous and still bounded.
GET_TIMEOUT_SECONDS = 3600

BACKENDS = ("smbclient", "unc")

#: ``min_protocol`` (2026-12-07): the oldest SMB dialect ``smbclient`` may speak to this share. A
#: Windows Server 2003 host speaks SMB1 (``NT1``) only, and Samba 4.x's client starts at SMB2: it
#: waited 20 s on 192.0.2.36 and gave up ("Protocol negotiation timed out"). Absent keeps
#: smbclient's own minimum. The caller states it, from the instance's ``cmd_access.smb_min_protocol``.
MIN_PROTOCOLS = ("NT1", "SMB2", "SMB2_02", "SMB2_10", "SMB3", "SMB3_00", "SMB3_02", "SMB3_11")


class SmbError(errors.RequestError):
    """The request cannot be run as written, or the share refused it."""


# --------------------------------------------------------------------------- #
# The request
# --------------------------------------------------------------------------- #
def _share(request: dict[str, Any]) -> tuple[str, str]:
    host = str(request.get("host") or "").strip()
    share = str(request.get("share") or "").strip().strip("\\/")
    if not host or not share:
        raise SmbError('needs "host" and "share" - the share is //host/share; common.cli reads no '
                       "configuration (rules R09), so the caller states both.")
    return host, share


def _login(request: dict[str, Any]) -> tuple[str, str, str]:
    """``(domain, username, password)``; a ``DOMAIN\\user`` username is split, as Windows writes it."""
    username = str(request.get("username") or "")
    domain = str(request.get("domain") or "")
    for separator in ("\\", "/"):
        if separator in username and not domain:
            domain, username = username.split(separator, 1)
            break
    return domain, username, str(request.get("password") or "")


def _backend(request: dict[str, Any]) -> str:
    """Where this node can reach a share from: its own UNC paths on Windows, ``smbclient`` elsewhere."""
    backend = str(request.get("backend") or ("unc" if os.name == "nt" else "smbclient")).strip().lower()
    if backend not in BACKENDS:
        raise SmbError(f'"backend" must be one of {", ".join(BACKENDS)}; got {backend!r}.')
    return backend


def _timeout(request: dict[str, Any], default: int) -> int:
    try:
        return max(1, int(request.get("timeout_seconds") or default))
    except (TypeError, ValueError) as exc:
        raise SmbError(f'"timeout_seconds" must be a number; got {request.get("timeout_seconds")!r}.') from exc


#: ``io_timeout_seconds`` (2.1.0, 1.532): the bounds of smbclient's wait for each SMB request (its ``-t``).
IO_TIMEOUT_RANGE = (5, 3600)


def smbclient_options(request: dict[str, Any]) -> list[str]:
    """The ``smbclient`` arguments the request's ``min_protocol`` and ``io_timeout_seconds`` ask for -
    none when it states neither."""
    options: list[str] = []
    value = str(request.get("min_protocol") or "").strip().upper()
    if value:
        if value not in MIN_PROTOCOLS:
            raise SmbError(f'"min_protocol" must be one of {", ".join(MIN_PROTOCOLS)}; got {value!r}.')
        options.append(f"--option=client min protocol={value}")
    # smbclient gives each SMB request 20 s and then fails the whole transfer with
    # NT_STATUS_IO_TIMEOUT: over a slow link (50.253, ~3.6 MB/s) a 14 GB file's parallel reads
    # outwaited it eight times. The caller states it, from the backup entry's offload_smb_timeout_seconds.
    raw = request.get("io_timeout_seconds")
    if raw is not None and raw != "":
        low, high = IO_TIMEOUT_RANGE
        if isinstance(raw, bool) or not isinstance(raw, int) or not low <= raw <= high:
            raise SmbError(f'"io_timeout_seconds" must be a whole number of seconds, {low} to {high}; got {raw!r}.')
        options += ["-t", str(raw)]
    return options


def _subpath(value: Any) -> str:
    """A path under the share, backslash-separated, no leading or trailing separator.

    It becomes part of an ``smbclient -c`` command line, where a quote ends the path and ``!`` starts a
    program on this node (1.1.0, 1.415). No name on a Windows share holds a quote or a control character."""
    text = str(value or "").replace("/", "\\").strip("\\")
    if '"' in text or any(ord(char) < 32 for char in text):
        raise SmbError(f"a path on a share holds no quote and no control character: {text!r}")
    return text


def _unc(host: str, share: str, subpath: str = "") -> Path:
    return Path(f"\\\\{host}\\{share}" + (f"\\{subpath}" if subpath else ""))


# --------------------------------------------------------------------------- #
# smbclient
# --------------------------------------------------------------------------- #
def _auth_file(request: dict[str, Any]) -> Path:
    """The login as an ``smbclient -A`` file, readable by this user only, so no password is an arg."""
    domain, username, password = _login(request)
    # In memory (a tmpfs) on a Linux node: a run killed before its cleanup leaves no password on disk.
    handle, name = tempfile.mkstemp(suffix=".smbauth", dir=secret_temp_dir())
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        stream.write(f"username = {username}\npassword = {password}\n")
        if domain:
            stream.write(f"domain = {domain}\n")
    os.chmod(name, 0o600)
    return Path(name)


def _smbclient(request: dict[str, Any], commands: list[str], *, timeout_seconds: int) -> subprocess.CompletedProcess[str]:
    """One ``smbclient`` session running ``commands``; killed as a process group past the timeout.

    The group, not the process: a hung transfer's children kept the pipes open, and ``communicate``
    then waited on them for ever after the timeout had fired.
    """
    host, share = _share(request)
    options = smbclient_options(request)  # refused before the password is written anywhere
    auth = _auth_file(request)
    args = ["smbclient", f"//{host}/{share}", "-A", str(auth), *options, "-c", "; ".join(commands)]
    new_session = os.name != "nt"
    try:
        try:
            process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                       start_new_session=new_session)
        except FileNotFoundError as exc:
            raise SmbError("smbclient is not installed on this node - install samba-client (smbclient), "
                           "or reach the share from Windows, where the UNC path is used instead.") from exc
        try:
            stdout, stderr = process.communicate(timeout=timeout_seconds)
        except subprocess.TimeoutExpired as exc:
            try:
                os.killpg(process.pid, signal.SIGKILL) if new_session else process.kill()
            except OSError:
                process.kill()
            process.communicate()
            raise SmbError(f"smbclient timed out after {timeout_seconds}s on //{host}/{share}") from exc
        return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
    finally:
        auth.unlink(missing_ok=True)


#: One entry of ``smbclient ls``: ``  NAME   A   11121102848  Wed Jun 24 01:01:11 2026``.
_ENTRY = re.compile(r"\s+(\S+)\s+([AHSRDN]+)\s+(\d+)\s+(\w{3}\s+\w{3}\s+\d+\s+\d+:\d+:\d+\s+\d{4})")


def parse_ls(output: str, *, subpath: str) -> list[dict[str, Any]]:
    """The files of a recursive ``smbclient ls``, relative to ``subpath``.

    ``smbclient`` prints each directory as a header line with backslashes (``\\a\\b\\<db>\\FULL``)
    and its entries under it. The prefix is what makes a path *relative*: when a multi-segment
    sub-path was compared unnormalized, every file kept its full sub-path and staged several
    directories too deep, where the restore does not look, with no error anywhere.
    """
    normalized = _subpath(subpath)
    prefix = f"\\{normalized}\\" if normalized else "\\"
    current = ""
    files: list[dict[str, Any]] = []
    for line in output.splitlines():
        if line.startswith("\\"):
            header = line.rstrip()
            current = header[len(prefix):] if header.startswith(prefix) else header.lstrip("\\")
            continue
        match = _ENTRY.match(line)
        if not match or "D" in match.group(2):
            continue
        name = match.group(1)
        try:
            # smbclient prints the time in this node's local zone.
            modified = time.mktime(time.strptime(" ".join(match.group(4).split()), "%a %b %d %H:%M:%S %Y"))
        except (ValueError, OverflowError):
            modified = None
        files.append({"path": f"{current}\\{name}" if current else name, "name": name,
                      "size_bytes": int(match.group(3)), "modified_epoch": modified})
    return files


# --------------------------------------------------------------------------- #
# The operations
# --------------------------------------------------------------------------- #
def listing(request: dict[str, Any]) -> dict[str, Any]:
    """Every file under ``path`` on the share - recursively unless ``recurse`` is false."""
    host, share = _share(request)
    subpath = _subpath(request.get("path"))
    recurse = request.get("recurse", True) is not False
    suffixes = tuple(str(item).lower() for item in (request.get("suffixes") or []))
    timeout = _timeout(request, LIST_TIMEOUT_SECONDS)
    backend = _backend(request)
    if backend == "smbclient":
        commands = (["recurse ON"] if recurse else []) + ["prompt OFF"]
        if subpath:
            commands.append(f'cd "{subpath}"')
        commands.append("ls")
        done = _smbclient(request, commands, timeout_seconds=timeout)
        if done.returncode != 0:
            raise SmbError(f"smbclient could not list //{host}/{share}/{subpath}: "
                           f"{(done.stderr or done.stdout).strip() or f'exit code {done.returncode}'}")
        files = parse_ls(done.stdout, subpath=subpath)
    else:
        _register_if_given(request, host)
        root = _unc(host, share, subpath)
        if not root.exists():
            raise SmbError(f"{root} cannot be reached - the share is down, the path is wrong, or this "
                           "login has no access to it.")
        files = []
        walker = os.walk(root) if recurse else [(str(root), [], [e.name for e in os.scandir(root) if e.is_file()])]
        for folder, _dirs, names in walker:
            for name in names:
                full = Path(folder) / name
                try:
                    stats = full.stat()
                except OSError:
                    continue
                files.append({"path": str(full.relative_to(root)), "name": name,
                              "size_bytes": int(stats.st_size), "modified_epoch": float(stats.st_mtime)})
    if suffixes:
        files = [item for item in files if item["name"].lower().endswith(suffixes)]
    return {"backend": backend, "host": host, "share": share, "path": subpath, "files": files,
            "count": len(files)}


def get(request: dict[str, Any]) -> dict[str, Any]:
    """One file from the share to ``local_path`` on this node.

    A non-zero ``smbclient`` exit is an answer, not a failure: with a file still being written the
    exit code says nothing reliable, so the caller compares ``bytes`` with the size it listed.
    """
    host, share = _share(request)
    remote = _subpath(request.get("remote_path"))
    local = str(request.get("local_path") or "").strip()
    if not remote or not local:
        raise SmbError('needs "remote_path" (under the share) and "local_path" (the file to write here).')
    target = Path(local)
    target.parent.mkdir(parents=True, exist_ok=True)
    timeout = _timeout(request, GET_TIMEOUT_SECONDS)
    backend = _backend(request)
    exit_code, detail = 0, ""
    if backend == "smbclient":
        done = _smbclient(request, ["prompt OFF", f"lcd {target.parent}", f'get "{remote}" "{target.name}"'],
                          timeout_seconds=timeout)
        exit_code, detail = done.returncode, (done.stderr or "").strip()
    else:
        _register_if_given(request, host)
        try:
            shutil.copyfile(_unc(host, share, remote), target)
        except OSError as exc:
            exit_code, detail = 1, str(exc)
    size = target.stat().st_size if target.exists() else None
    return {"backend": backend, "remote_path": remote, "local_path": str(target), "bytes": size,
            "exit_code": exit_code, "detail": detail[:2000]}


def delete(request: dict[str, Any]) -> dict[str, Any]:
    """Delete ONE file on the share - forced (0.38.0, 1.329).

    A share has no host to run a script on: nothing can hash the file where it lies, so this cannot
    hold it to stored facts the way ``delete-verified-file`` does. It is therefore the forced delete
    and nothing else - refused without ``"force": true``, and refused for two files or more: one
    command deletes one file. A file dbabrain recorded on a Windows host is deleted through that
    host (``delete-verified-file`` over WinRM or SSH), not through its share.
    """
    host, share = _share(request)
    if request.get("force") is not True:
        raise SmbError(
            'smb-delete is refused: a file on a share cannot be held to its bytes and sha256 from here. '
            'A file dbabrain recorded is deleted through its host (delete-verified-file over WinRM or '
            'SSH). To clear ONE stray file on the share, state "force": true with that one path.')
    if not isinstance(request.get("paths"), list):
        raise SmbError('needs "paths": the ONE file to delete, relative to the share.')
    paths = [_subpath(item) for item in request["paths"] if _subpath(item)]
    if len(paths) != 1:
        raise SmbError(f"smb-delete deletes ONE file per command; got {len(paths)}. Nothing was deleted - "
                       "call it once for each file.")
    if any(char in paths[0] for char in "*?["):
        raise SmbError(f"smb-delete names one file, never a pattern: {paths[0]!r}.")
    timeout = _timeout(request, LIST_TIMEOUT_SECONDS)
    backend = _backend(request)
    results: list[dict[str, Any]] = []
    if backend == "unc":
        _register_if_given(request, host)
    for path in paths:
        if backend == "smbclient":
            done = _smbclient(request, [f'del "{path}"'], timeout_seconds=timeout)
            failed = done.returncode != 0 or "NT_STATUS" in (done.stdout + done.stderr)
            results.append({"path": path, "status": "FAILED" if failed else "DELETED", "bytes": None,
                            "error": (done.stderr or done.stdout).strip()[:500] if failed else ""})
            continue
        full = _unc(host, share, path)
        try:
            size = full.stat().st_size
            full.unlink()
            results.append({"path": path, "status": "DELETED", "bytes": int(size), "error": ""})
        except OSError as exc:
            results.append({"path": path, "status": "FAILED", "bytes": None, "error": str(exc)[:500]})
    return {"backend": backend, "host": host, "share": share, "results": results,
            "deleted": sum(1 for item in results if item["status"] == "DELETED"),
            "failed": sum(1 for item in results if item["status"] == "FAILED")}


def register_credential(request: dict[str, Any]) -> dict[str, Any]:
    """Store a login in the Windows credential manager, so the UNC paths to ``target`` open.

    Windows only: a Linux node reaches a share through ``smbclient``, which takes the login with
    every call, so there is nothing to register there - said, not treated as a failure. Written by
    ``CredWriteW`` in this process: the password is never an argument of another program.
    """
    target = str(request.get("target") or "").strip()
    domain, username, password = _login(request)
    if not target or not username or not password:
        raise SmbError('needs "target" (the host), "username" and "password".')
    if os.name != "nt":
        return {"registered": False, "target": target,
                "reason": "not Windows - smbclient takes the login with each call"}
    user = f"{domain}\\{username}" if domain else username
    _credential_write(target, user, password)
    return {"registered": True, "target": target, "reason": ""}


#: ``CRED_TYPE_DOMAIN_PASSWORD`` - the login Windows' SMB client offers a server; what ``cmdkey /add`` wrote.
_CRED_TYPE_DOMAIN_PASSWORD = 2
#: ``CRED_PERSIST_LOCAL_MACHINE`` - kept for this user on this machine, as ``cmdkey /add`` kept it.
_CRED_PERSIST_LOCAL_MACHINE = 2


def _credential_write(target: str, user: str, password: str) -> None:
    """``CredWriteW`` - the credential manager written from this process, the password in its memory only."""
    import ctypes
    from ctypes import wintypes

    class _Credential(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                    ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                    ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.c_void_p),
                    ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
                    ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
                    ("UserName", wintypes.LPWSTR)]

    blob = password.encode("utf-16-le")
    buffer = ctypes.create_string_buffer(blob, len(blob))
    credential = _Credential(Type=_CRED_TYPE_DOMAIN_PASSWORD, TargetName=target, CredentialBlobSize=len(blob),
                             CredentialBlob=ctypes.cast(buffer, ctypes.c_void_p), Persist=_CRED_PERSIST_LOCAL_MACHINE,
                             UserName=user)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.CredWriteW.argtypes = [ctypes.POINTER(_Credential), wintypes.DWORD]
    advapi32.CredWriteW.restype = wintypes.BOOL
    try:
        if not advapi32.CredWriteW(ctypes.byref(credential), 0):
            raise SmbError(f"the credential manager could not store the login for {target}: "
                           f"{ctypes.FormatError(ctypes.get_last_error())}")
    finally:
        ctypes.memset(buffer, 0, len(blob))


def _register_if_given(request: dict[str, Any], host: str) -> None:
    """A UNC path opens with whatever Windows holds for the host; a login in the request is stored first."""
    _domain, username, password = _login(request)
    if username and password:
        register_credential({**request, "target": host})


# --------------------------------------------------------------------------- #
# One entry, by delete-verified-file only (2.88.31)
# --------------------------------------------------------------------------- #
#: What smbclient says for a name that is not there.
NOT_FOUND_MARKERS = ("NT_STATUS_OBJECT_NAME_NOT_FOUND", "NT_STATUS_OBJECT_PATH_NOT_FOUND", "NT_STATUS_NO_SUCH_FILE")


def stat_entry(request: dict[str, Any], path: str) -> dict[str, Any] | None:
    """``{"name", "size_bytes", "modified_epoch", "directory"}`` of one name on the share, or ``None``
    when nothing is there. A folder is said to be one - never mistaken for a missing file."""
    host, share = _share(request)
    subpath = _subpath(path)
    if not subpath:
        raise SmbError("a share's root is not an entry to look at.")
    if _backend(request) == "smbclient":
        done = _smbclient(request, [f'ls "{subpath}"'], timeout_seconds=_timeout(request, LIST_TIMEOUT_SECONDS))
        said = done.stdout + done.stderr
        if any(marker in said for marker in NOT_FOUND_MARKERS):
            return None
        if done.returncode != 0:
            raise SmbError(f"smbclient could not look at //{host}/{share}/{subpath}: "
                           f"{said.strip() or f'exit code {done.returncode}'}")
        name = subpath.rsplit("\\", 1)[-1]
        for line in done.stdout.splitlines():
            match = _ENTRY.match(line)
            if match and match.group(1).lower() == name.lower():
                try:
                    modified = time.mktime(time.strptime(" ".join(match.group(4).split()), "%a %b %d %H:%M:%S %Y"))
                except (ValueError, OverflowError):
                    modified = None
                return {"name": match.group(1), "size_bytes": int(match.group(3)), "modified_epoch": modified,
                        "directory": "D" in match.group(2)}
        raise SmbError(f"smbclient listed //{host}/{share}/{subpath} without it: {done.stdout.strip()[:300]!r}")
    _register_if_given(request, host)
    full = _unc(host, share, subpath)
    try:
        stats = full.stat()
    except FileNotFoundError:
        return None
    return {"name": full.name, "size_bytes": int(stats.st_size), "modified_epoch": float(stats.st_mtime),
            "directory": full.is_dir()}


def remove_file(request: dict[str, Any], path: str) -> str:
    """Remove one file on the share - never a folder, never a pattern. ``""`` when it went, else why not.
    Only after :mod:`dbabrain.common.deleteverified` held it to its facts."""
    host, share = _share(request)
    subpath = _subpath(path)
    if not subpath or any(char in subpath for char in "*?["):
        raise SmbError(f"one file is removed, named in full: {path!r}.")
    if _backend(request) == "smbclient":
        done = _smbclient(request, [f'del "{subpath}"'], timeout_seconds=_timeout(request, LIST_TIMEOUT_SECONDS))
        said = (done.stdout + done.stderr).strip()
        return "" if done.returncode == 0 and "NT_STATUS" not in said else (said or f"exit code {done.returncode}")[:500]
    _register_if_given(request, host)
    try:
        os.remove(_unc(host, share, subpath))
    except OSError as exc:
        return str(exc)[:500]
    return ""


def count_entries(request: dict[str, Any], path: str) -> int:
    """How many entries one folder on the share holds - files and folders, hidden ones included."""
    host, share = _share(request)
    subpath = _subpath(path)
    if _backend(request) == "smbclient":
        mask = f"{subpath}\\*" if subpath else "*"
        done = _smbclient(request, [f'ls "{mask}"'], timeout_seconds=_timeout(request, LIST_TIMEOUT_SECONDS))
        said = done.stdout + done.stderr
        if "NT_STATUS_NO_SUCH_FILE" in said:
            return 0
        if done.returncode != 0:
            raise SmbError(f"smbclient could not list //{host}/{share}/{subpath}: {said.strip()[:300]}")
        return sum(1 for line in done.stdout.splitlines()
                   if (match := _ENTRY.match(line)) and match.group(1) not in (".", ".."))
    _register_if_given(request, host)
    return len(os.listdir(_unc(host, share, subpath)))


def remove_empty_folder(request: dict[str, Any], path: str) -> str:
    """Remove one folder on the share - the non-recursive call, which refuses a folder holding anything."""
    host, share = _share(request)
    subpath = _subpath(path)
    if not subpath:
        raise SmbError("a share's root is never removed.")
    if _backend(request) == "smbclient":
        done = _smbclient(request, [f'rmdir "{subpath}"'], timeout_seconds=_timeout(request, LIST_TIMEOUT_SECONDS))
        said = (done.stdout + done.stderr).strip()
        return "" if done.returncode == 0 and "NT_STATUS" not in said else (said or f"exit code {done.returncode}")[:500]
    _register_if_given(request, host)
    try:
        os.rmdir(_unc(host, share, subpath))
    except OSError as exc:
        return str(exc)[:500]
    return ""
