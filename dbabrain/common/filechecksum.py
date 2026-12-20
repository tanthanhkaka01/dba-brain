"""Hash files on the host that holds them - ``common.cli file-checksum``.

The one way this tool takes a file's sha256 (0.34.0, 1.210; rules R43). Before it there were two:
``filetransfer._hash_command`` for pack/pull/push and ``file_transfer._SHA256_COMMAND`` for
pack-files, each with its own idea of the Windows command, and a backup catalog would have been a
third. Both now build their command here.

**The hash runs where the file is.** Streaming a 60 GB FULL to this process to hash it costs the
same bytes as copying it, which is the cost a checksum before and after a copy must not double. So
a batch of paths goes to the host as one command and comes back as one line per file.

**Windows hashes through .NET, not ``Get-FileHash``.** ``Get-FileHash`` arrived in PowerShell 4.0;
Windows Server 2008 R2 ships 2.0, and this estate still has 2008 R2 hosts. The same script works on
every version, so there is one Windows path, not a fallback.

**A Windows Server 2003 host (cmd_access ``wmi``) is hashed by this node, over SMB** (2026-12-07).
It has no PowerShell, its ``certutil`` hashes SHA-1 only and its .NET is 1.1, so nothing it ships
can take a SHA-256. The file is read through the drive's administrative share (``D$``, SMB1 - NT 5
speaks nothing newer) and hashed here as it streams: the bytes on the host, read once more. The
folder is still listed on the host itself (``dir`` under cmd.exe).

A missing file is an answer, not an error: it is listed under ``missing``, and the caller - a
restore gate, the scrub - decides what a missing backup means. So is a file whose bytes could not be
read once it was opened - a bad block, a CRC error (2026-12-18): listed under ``unreadable`` with the
host's own words, and the other files of its batch hashed as ever.
"""

from __future__ import annotations

import hashlib
import os
import re
import shlex
from datetime import datetime, timezone
from typing import Any

from dbabrain.common.hostcmd import WINDOWS, Host, HostCommandError, open_session, parse_host, run
from dbabrain.lib import errors

# The algorithm list is the catalog's (lib.integrity), one definition.
from dbabrain.lib.integrity import ALGORITHMS, SHA256  # noqa: E402,F401 - re-exported
from dbabrain.lib.declared import declared

#: The longest command one batch may build. Windows is the tight one: the script travels as
#: UTF-16 base64 in ``-EncodedCommand`` (about 2.7 characters per character) and cmd.exe stops at
#: 8191, so a batch is cut well under that; Linux allows far more, but a bound keeps one call's
#: stdout and one failure's blast radius small. Windows' paths got 200 characters less when its script learnt to
#: say a file it could not read or open (2026-12-18): the script and its paths together stay as long as before.
MAX_COMMAND_CHARS = {WINDOWS: 2200, "posix": 60000}

#: Seconds one batch may take. A 60 GB FULL hashes at disk speed - minutes, not seconds. Named for
#: what it limits: a verified delete hashes the file first and takes this same limit.
#: The most files one ``folder`` request hashes; more is said (``truncated``), never silently cut.
DEFAULT_MAX_FILES = 5000


class FileChecksumError(errors.OperationFailed):
    """The files could not be hashed: no host, a host that refused, an answer that could not be read."""


def _utc(epoch: float | int | None) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(float(epoch), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ps_literal(path: str) -> str:
    # A PowerShell single-quoted string: only the quote itself needs escaping, by doubling it.
    return "'" + path.replace("'", "''") + "'"


def windows_script(paths: list[str]) -> str:
    """The PowerShell that hashes ``paths``: one tab-separated line per path, ``OK``, ``MISSING`` or ``UNREADABLE``.

    ``UNREADABLE`` (2026-12-18): the file was opened and its bytes could not be read - a bad block, a CRC error. Only
    the read is caught, each file on its own (the hash object started again, since a read that failed half way leaves
    it holding part of a file): the other files of the batch are hashed and said. Until then the first such file
    ended the script (exit 1) and the whole batch read as a host that could not be reached - every file of
    the entry, every run, for one damaged .trn on a failing USB disk. A file that cannot be OPENED
    (access denied, held by another process) is not damage: it is said ``NOTOPENED`` and fails the batch, as it
    always did. Its open is caught on its own: a .NET error outside a ``try`` ends only its statement, so the hash
    after it would read the stream left from the file before (or none) and call a refused file damaged."""
    listed = ",".join(_ps_literal(p) for p in paths)
    return (
        "$sha=[System.Security.Cryptography.SHA256]::Create();"
        "$epoch=New-Object DateTime 1970,1,1,0,0,0,([DateTimeKind]::Utc);"
        f"foreach($p in @({listed})){{"
        "if(Test-Path -LiteralPath $p -PathType Leaf){"
        "$i=Get-Item -LiteralPath $p;$t=[int64]($i.LastWriteTimeUtc-$epoch).TotalSeconds;"
        "try{$s=[System.IO.File]::OpenRead($i.FullName)}"
        "catch{$m=$_.Exception.Message -replace '\\s+',' ';\"NOTOPENED`t$m`t`t`t$p\";continue}"
        "try{$sha.Initialize();$h=[BitConverter]::ToString($sha.ComputeHash($s)).Replace('-','').ToLower();"
        "\"OK`t$h`t$($i.Length)`t$t`t$p\"}"
        "catch{$m=$_.Exception.Message -replace '\\s+',' ';\"UNREADABLE`t$m`t$($i.Length)`t$t`t$p\"}"
        "finally{$s.Close()}}"
        "else{\"MISSING`t`t`t`t$p\"}}"
    )


def _posix_arg(path: str) -> str:
    # A name starting with "-" would be read as an option; "./" keeps it a name without `--`.
    return shlex.quote(path if not path.startswith("-") else f"./{path}")


def posix_commands(paths: list[str]) -> tuple[str, str]:
    """``sha256sum`` and ``stat`` over ``paths`` - two commands, each reporting what it could read."""
    quoted = " ".join(_posix_arg(p) for p in paths)
    return f"sha256sum {quoted}", f"stat -c '%s %Y %n' {quoted}"


def hash_command(shell: str, path: str) -> str:
    """The command that prints one file's sha256 on ``shell`` (``powershell`` or ``bash``).

    For the callers that hash a single file inside a session they already hold (pack, pull, push,
    pack-files); its output's first word is the hash on both shells.
    """
    if shell == "powershell":
        # `foreach` is a statement and cannot be piped; a script block run with `&` can. Only an OK line carries a
        # hash: an UNREADABLE line's second field is the read error, never printed where a hash is read.
        return ("&{" + windows_script([path]) + "}|Where-Object{$_.StartsWith(\"OK`t\")}"
                "|ForEach-Object{($_ -split \"`t\")[1]}")
    return f"sha256sum {_posix_arg(path)}"


def _batches(paths: list[str], *, windows: bool) -> list[list[str]]:
    budget = MAX_COMMAND_CHARS[WINDOWS if windows else "posix"]
    batches: list[list[str]] = []
    current: list[str] = []
    used = 0
    for path in paths:
        cost = len(path) + 4
        if current and used + cost > budget:
            batches.append(current)
            current, used = [], 0
        current.append(path)
        used += cost
    if current:
        batches.append(current)
    return batches


def _unescape_sha256sum(name: str) -> str:
    # sha256sum prefixes a line with "\" when the name holds a backslash or a newline, and escapes
    # those two; every other name is printed as given. Read left to right: two replace() calls in
    # either order turn the `\\n` of a name like `odd\name` into a newline.
    return re.sub(r"\\(.)", lambda m: "\n" if m.group(1) == "n" else m.group(1), name)


def _parse_posix(paths: list[str], hashed: str, stated: str) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for line in hashed.splitlines():
        escaped = line.startswith("\\")
        body = line[1:] if escaped else line
        digest, sep, name = body.partition("  ")
        if not sep or len(digest) != 64:
            continue
        name = _unescape_sha256sum(name) if escaped else name
        found[name] = {"path": name, "sha256": digest.lower(), "size_bytes": None, "mtime_utc": None}
    for line in stated.splitlines():
        parts = line.split(" ", 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[2] in found:
            found[parts[2]]["size_bytes"] = int(parts[0])
            found[parts[2]]["mtime_utc"] = _utc(int(parts[1])) if parts[1].isdigit() else None
    answered: dict[str, dict[str, Any]] = {}
    for path in paths:
        item = found.get(path) or found.get(f"./{path}")
        if item:
            answered[path] = {**item, "path": path}
    return answered


def _parse_posix_sizes(paths: list[str], stated: str) -> dict[str, tuple[int | None, str | None]]:
    """``stat``'s size and last change of each asked path it could read - for a file whose bytes were not."""
    sizes: dict[str, tuple[int | None, str | None]] = {}
    for line in stated.splitlines():
        parts = line.split(" ", 2)
        if len(parts) == 3 and parts[0].isdigit():
            name = parts[2][2:] if parts[2].startswith("./-") else parts[2]
            if name in paths:
                sizes[name] = (int(parts[0]), _utc(int(parts[1])) if parts[1].isdigit() else None)
    return sizes


def _parse_windows(paths: list[str], out: str) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for line in out.splitlines():
        parts = line.rstrip("\r").split("\t", 4)
        if len(parts) == 5 and parts[0] == "OK" and len(parts[1]) == 64:
            found[parts[4]] = {
                "path": parts[4], "sha256": parts[1].lower(),
                "size_bytes": int(parts[2]) if parts[2].isdigit() else None,
                "mtime_utc": _utc(int(parts[3])) if parts[3].lstrip("-").isdigit() else None,
            }
    return {path: found[path] for path in paths if path in found}


def _unreadable_item(path: str, reason: str, size: Any = None, mtime: Any = None) -> dict[str, Any]:
    """One ``unreadable`` item - an ``output_hashed_file`` with no hash and the read error that stopped it."""
    return {"path": path, "sha256": None, "size_bytes": size, "mtime_utc": mtime,
            "reason": " ".join(str(reason or "").split())[:500] or "its bytes could not be read"}


def _parse_windows_unreadable(paths: list[str], out: str) -> dict[str, dict[str, Any]]:
    """The ``UNREADABLE`` lines of a Windows answer: each file opened whose bytes could not be read."""
    found: dict[str, dict[str, Any]] = {}
    for line in out.splitlines():
        parts = line.rstrip("\r").split("\t", 4)
        if len(parts) == 5 and parts[0] == "UNREADABLE":
            found[parts[4]] = _unreadable_item(
                parts[4], parts[1], int(parts[2]) if parts[2].isdigit() else None,
                _utc(int(parts[3])) if parts[3].lstrip("-").isdigit() else None)
    return {path: found[path] for path in paths if path in found}


def _parse_windows_refused(paths: list[str], out: str) -> dict[str, str]:
    """The ``NOTOPENED`` lines of a Windows answer: each file the host would not open, with its words."""
    found: dict[str, str] = {}
    for line in out.splitlines():
        parts = line.rstrip("\r").split("\t", 4)
        if len(parts) == 5 and parts[0] == "NOTOPENED":
            found[parts[4]] = parts[1]
    return {path: found[path] for path in paths if path in found}


#: What sha256sum says of a path that is not a file there - read as missing, as Windows reads a path that is no file
#: (``Test-Path -PathType Leaf``).
_POSIX_NOT_A_FILE = ("No such file or directory", "Is a directory", "Not a directory")
#: What it says of a file it could not OPEN - not damage: the host refused, and the batch fails as it always did (the
#: scrub then reads it inside its container, or says it could not check).
_POSIX_NOT_OPENED = ("Permission denied", "Operation not permitted", "Too many levels of symbolic links",
                     "File name too long")


def _posix_errors(paths: list[str], stderr: str) -> dict[str, str]:
    """Each asked path sha256sum named on stderr, with what it said - ``sha256sum: <name>: <error>``. The name is
    the one asked, as the command line carried it, or shell-quoted (coreutils quotes a name it prints when it must)."""
    said: dict[str, str] = {}
    lines = [line.rstrip("\r") for line in (stderr or "").splitlines() if line.startswith("sha256sum: ")]
    for path in paths:
        forms = {path, f"./{path}" if path.startswith("-") else path, shlex.quote(path),
                 shlex.quote(f"./{path}") if path.startswith("-") else shlex.quote(path)}
        for line in lines:
            body = line[len("sha256sum: "):]
            name = next((form for form in forms if body.startswith(form + ": ")), None)
            if name is not None:
                said[path] = body[len(name) + 2:].strip()
                break
    return said


def _hash_here(paths: list[str]) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Each file here, and each one opened whose bytes could not be read (an ``OSError`` while reading - never
    while opening, which still fails the request)."""
    found: dict[str, dict[str, Any]] = {}
    unreadable: dict[str, dict[str, Any]] = {}
    for path in paths:
        if not os.path.isfile(path):
            continue
        stat = os.stat(path)
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            try:
                for chunk in iter(lambda: handle.read(1 << 20), b""):
                    digest.update(chunk)
            except OSError as exc:
                unreadable[path] = _unreadable_item(path, f"{type(exc).__name__}: {exc}", stat.st_size,
                                                    _utc(stat.st_mtime))
                continue
        found[path] = {"path": path, "sha256": digest.hexdigest(), "size_bytes": stat.st_size,
                       "mtime_utc": _utc(stat.st_mtime)}
    return found, unreadable


#: What smbclient says for a file or folder that is not there - a missing file, not a failed read.
_SMB_NOT_FOUND = ("NT_STATUS_OBJECT_NAME_NOT_FOUND", "NT_STATUS_OBJECT_PATH_NOT_FOUND", "NT_STATUS_NO_SUCH_FILE")


def _share_request(host: Host, share: str, *, timeout: int) -> dict[str, Any]:
    # The dialect is the host's, stated on its block (cmd_access.smb_min_protocol): a host reached
    # over WMI is old enough to speak SMB1 only, and smbclient's own minimum then waits 20 s and fails.
    if not host.smb_min_protocol:
        raise FileChecksumError(f"{host.host} is reached over wmi and its files are hashed over its share: "
                                "state host.smb_min_protocol (cmd_access.smb_min_protocol on its instance - "
                                "NT1 for Windows Server 2003).")
    return {"host": host.host, "share": share, "username": host.username, "password": host.password,
            "min_protocol": host.smb_min_protocol, "timeout_seconds": timeout}


def _read_share_file(login: dict[str, Any], subpath: str) -> tuple[str, int]:
    """``(sha256, bytes read)`` of one file on a share, streamed - nothing is written on this node. ``login`` is
    the share login :func:`_share_request` builds from the host, not a request anybody sends."""
    from dbabrain.common import filecopy, smb

    digest, size = hashlib.sha256(), 0
    if os.name == "nt":
        smb._register_if_given(login, login["host"])
        with open(smb._unc(login["host"], login["share"], subpath), "rb") as handle:
            for chunk in iter(lambda: handle.read(filecopy.CHUNK), b""):
                digest.update(chunk)
                size += len(chunk)
        return digest.hexdigest(), size
    reader = filecopy._SmbclientReader(login, subpath)
    try:
        while True:
            chunk = reader.read(filecopy.CHUNK)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
    finally:
        failure = reader.finish()
    if failure:
        raise FileChecksumError(f"reading \\\\{login['host']}\\{login['share']}\\{subpath} failed: {failure}")
    return digest.hexdigest(), size


def _hash_over_share(host: Host, paths: list[str], *, timeout: int) -> dict[str, dict[str, Any]]:
    """Each file of a host reached over WMI, hashed here as it is read over its drive's share."""
    from dbabrain.common import smb
    from dbabrain.lib import wmi_run

    found: dict[str, dict[str, Any]] = {}
    for path in paths:
        try:
            share, subpath = wmi_run.admin_share(path)
        except ValueError as exc:
            raise FileChecksumError(str(exc)) from exc
        login = _share_request(host, share, timeout=timeout)
        folder, _, name = subpath.rpartition("\\")
        try:
            listed = smb.listing({**login, "path": folder, "recurse": False})
        except smb.SmbError as exc:
            if any(marker in str(exc) for marker in _SMB_NOT_FOUND):
                continue
            raise FileChecksumError(f"listing {folder or share} on {host.host}: {exc}") from exc
        entry = next((item for item in listed["files"] if item["name"].lower() == name.lower()), None)
        if entry is None:
            continue
        sha, size = _read_share_file(login, subpath)
        if size != entry["size_bytes"]:
            # Listed at one size and read at another: still being written, or changed under the read.
            raise FileChecksumError(f"{path} on {host.host} was listed at {entry['size_bytes']} bytes and read "
                                    f"at {size}: it changed while it was hashed")
        found[path] = {"path": path, "sha256": sha, "size_bytes": size,
                       "mtime_utc": _utc(entry["modified_epoch"]) if entry.get("modified_epoch") else None}
    return found


def _hash_on(host: Host, paths: list[str], *,
             timeout: int) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Each file hashed on ``host``, and each one it opened but could not read (``unreadable``)."""
    if host.is_wmi:
        # Read by this node over the share: a failed read there may be the link as well as the disk, so it is
        # never called damage - it fails the request, as before.
        return _hash_over_share(host, paths, timeout=timeout), {}
    windows = host.runtime == WINDOWS
    found: dict[str, dict[str, Any]] = {}
    unreadable: dict[str, dict[str, Any]] = {}
    session = open_session(host)
    try:
        for batch in _batches(paths, windows=windows):
            if windows:
                result = run(host, windows_script(batch), timeout=timeout, session=session)
                got = _parse_windows(batch, result["stdout"] or "")
                bad = _parse_windows_unreadable(batch, result["stdout"] or "")
                refused = _parse_windows_refused(batch, result["stdout"] or "")
                if refused:
                    path, why = next(iter(refused.items()))
                    raise FileChecksumError(f"hashing on {host.host} failed: {path} could not be opened: {why}"
                                            + (f" (and {len(refused) - 1} more)" if len(refused) > 1 else ""))
                found.update(got)
                unreadable.update(bad)
                # Every path answers OK, MISSING or UNREADABLE; a batch that answered nothing did not run, and one
                # that stopped part way (exit 1 - a file it could not open) is a failed batch, as it always was.
                stdout = result["stdout"] or ""
                answered = len(got) + len(bad) + sum(1 for line in stdout.splitlines() if line.startswith("MISSING\t"))
                if result["exit_code"] != 0 and answered < len(batch):
                    raise FileChecksumError(
                        f"hashing on {host.host} failed (exit {result['exit_code']}): "
                        f"{(result['stderr'] or stdout or '').strip()[-400:]}")
                continue
            hash_cmd, stat_cmd = posix_commands(batch)
            hashed = run(host, hash_cmd, timeout=timeout, session=session)
            stated = run(host, stat_cmd, timeout=timeout, session=session)
            said = _posix_errors(batch, hashed["stderr"] or "")
            refused = {path: why for path, why in said.items() if any(m in why for m in _POSIX_NOT_OPENED)}
            if refused:
                path, why = next(iter(refused.items()))
                raise FileChecksumError(f"hashing on {host.host} failed: {path}: {why}"
                                        + (f" (and {len(refused) - 1} more)" if len(refused) > 1 else ""))
            # A non-zero exit with nothing read and no file named means the command itself did not run (no
            # sha256sum, a dead container); with some read, or each file named, it answered per file.
            if hashed["exit_code"] != 0 and not (hashed["stdout"] or "").strip() and not said:
                stderr = (hashed["stderr"] or "").strip()
                raise FileChecksumError(
                    f"hashing on {host.host} failed (exit {hashed['exit_code']}): {stderr[-400:]}")
            got = _parse_posix(batch, hashed["stdout"] or "", stated["stdout"] or "")
            found.update(got)
            sizes = _parse_posix_sizes(batch, stated["stdout"] or "")
            for path, why in said.items():
                if path not in got and not any(m in why for m in _POSIX_NOT_A_FILE):
                    # Opened, and its bytes could not be read: an Input/output error is a bad block.
                    unreadable[path] = _unreadable_item(path, why, *sizes.get(path, (None, None)))
    finally:
        close = getattr(session, "close", None)
        if close:
            close()
    return found, unreadable


def _list_folder(host: Host | None, folder: str, *, timeout: int) -> list[str] | None:
    """Every file under ``folder`` where it is - ``None`` when the folder is not there.

    One command: ``find`` on a POSIX host, ``Get-ChildItem -Recurse`` on Windows (PowerShell 2.0 has
    no ``-File``, so folders are left out by ``PSIsContainer``)."""
    if host is None or host.is_local:
        if not os.path.isdir(folder):
            return None
        return [os.path.join(root, name) for root, _dirs, names in os.walk(folder) for name in names]
    if host.is_wmi:
        # cmd.exe: a quote or a percent sign in the folder would be read by it, and no backup folder
        # here holds one.
        if any(char in folder for char in '"%^&|<>'):
            raise FileChecksumError(f"a folder listed over WMI holds no quote, %, ^, &, | or angle bracket: {folder!r}")
        root = folder.rstrip("\\")
        out = run(host, f'if exist "{root}\\" (dir /s /b /a-d "{root}" 2>nul) else echo NOFOLDER',
                  timeout=timeout)["stdout"] or ""
        lines = [line.rstrip("\r") for line in out.splitlines() if line.strip()]
        if "NOFOLDER" in lines:
            return None
        return lines
    if host.runtime == WINDOWS:
        script = (f"$root = {_ps_literal(folder)}\n"
                  "if (-not (Test-Path -LiteralPath $root -PathType Container)) { 'NOFOLDER'; exit 0 }\n"
                  "Get-ChildItem -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue |"
                  " Where-Object { -not $_.PSIsContainer } | ForEach-Object { 'FILE|' + $_.FullName }\n")
        out = run(host, script, timeout=timeout)["stdout"] or ""
        lines = [line.rstrip("\r") for line in out.splitlines()]
        if "NOFOLDER" in lines:
            return None
        return [line[5:] for line in lines if line.startswith("FILE|")]
    quoted = _posix_arg(folder)
    result = run(host, f"if [ -d {quoted} ]; then find {quoted} -type f -print; else echo NOFOLDER; fi",
                 timeout=timeout)
    lines = [line for line in (result["stdout"] or "").splitlines() if line]
    if lines[:1] == ["NOFOLDER"]:
        return None
    if result["exit_code"] != 0 and not lines:
        raise FileChecksumError(f"listing {folder} on {host.host} failed (exit {result['exit_code']}): "
                                f"{(result['stderr'] or '').strip()[-400:]}")
    return lines


def _folder_on_the_host(host: Host | None, folder: str, container: str) -> str:
    """The folder as the host sees it, for a folder inside a container - through its mounts, the
    translation the PostgreSQL restore step already asks docker for."""
    if not container:
        return folder
    if host is None or host.is_local:
        raise FileChecksumError("container needs a host: the folder is translated through its mounts there.")
    from dbabrain.common.restorestep import RestoreStepError
    from dbabrain.common.restorestep.postgresql import _container_mounts, _to_host_path

    try:
        return _to_host_path(_container_mounts(host, container, sudo=host.sudo), container, folder)
    except RestoreStepError as exc:
        raise FileChecksumError(str(exc)) from exc


def _folder_paths(request: dict[str, Any], host: Host | None, *, timeout: int) -> tuple[list[str], dict[str, Any]]:
    """The ``folder`` form: the files under it whose name matches ``include``, and what was listed."""
    import fnmatch

    folder = str(request.get("folder") or "").strip()
    include = request.get("include") or ["*"]
    if not isinstance(include, list) or not all(isinstance(item, str) and item for item in include):
        raise FileChecksumError('include must be a list of file name patterns, e.g. ["*.bak", "*.trn"].')
    try:
        max_files = int(request.get("max_files") or DEFAULT_MAX_FILES)
    except (TypeError, ValueError) as exc:
        raise FileChecksumError(f"max_files must be a whole number; got {request.get('max_files')!r}.") from exc
    if max_files <= 0:
        raise FileChecksumError("max_files must be greater than zero.")
    container = str(request.get("container") or "").strip()
    host_folder = _folder_on_the_host(host, folder, container)
    listed = _list_folder(host, host_folder, timeout=timeout)
    patterns = [item.lower() for item in include]

    def name_of(path: str) -> str:
        return path.replace("\\", "/").rsplit("/", 1)[-1].lower()

    names = sorted(path for path in (listed or [])
                   if any(fnmatch.fnmatchcase(name_of(path), pattern) for pattern in patterns))
    return names[:max_files], {"folder": folder, "host_folder": host_folder, "folder_found": listed is not None,
                               "listed": len(names), "truncated": len(names) > max_files}


@declared(answers="output_file_checksum")
def checksum(request: dict[str, Any]) -> dict[str, Any]:
    """Hash ``paths`` on ``host`` (or here, with no host) and say which could not be read.

    Request::

        {"host": {...},                 // hostcmd's block; omit to hash on this machine
         "paths": ["/opt/backup/APPDB_FULL_20261029.bak", ...],
         "algorithm": "sha256",         // the only one; stated so a later one is a choice
         "timeout_seconds": 3600}       // required (1.518): the caller's entry states it

    Or, instead of ``paths``, every file under a folder (0.34.0, 1.215 - a catalog backfill)::

        {"host": {...}, "folder": "/var/opt/mssql/backup", "include": ["*.bak", "*.trn"],
         "container": "mssql",          // the folder is inside it: read through its mounts on the host
         "max_files": 5000}

    Answer: ``files`` (``path``, ``sha256``, ``size_bytes``, ``mtime_utc``) in the order asked,
    ``missing`` (the paths that are not a file there), ``unreadable`` (files opened whose bytes could not be
    read - each with its ``reason``, ``sha256`` null), ``file_count``, ``bytes_total``; with a
    folder also ``folder``, ``host_folder`` (the paths in ``files`` are under it), ``folder_found``,
    ``listed`` and ``truncated``.
    """
    algorithm = str(request.get("algorithm") or SHA256).strip().lower()
    if algorithm not in ALGORITHMS:
        raise FileChecksumError(f"algorithm must be one of {', '.join(ALGORITHMS)}; got {algorithm!r}.")
    # Stated by the request (1.518 phase 4) - the caller's entry's hash_timeout_seconds; 3600 was this code's.
    timeout = request.get("timeout_seconds")
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1:
        raise FileChecksumError("timeout_seconds is required: how long the hashing may take, a whole number of "
                                f"seconds, 1 or more; got {timeout!r}.")
    raw_host = request.get("host")
    host = parse_host(raw_host) if raw_host else None
    raw_paths = request.get("paths")
    listing: dict[str, Any] = {}
    if request.get("folder") not in (None, ""):
        if raw_paths:
            raise FileChecksumError("give paths or folder, not both.")
        try:
            paths, listing = _folder_paths(request, host, timeout=timeout)
        except HostCommandError as exc:
            raise FileChecksumError(str(exc)) from exc
    else:
        if not isinstance(raw_paths, list) or not raw_paths:
            raise FileChecksumError("paths is required: a non-empty list of files to hash (or a folder).")
        paths = []
        for item in raw_paths:
            text = str(item or "").strip()
            if text and text not in paths:
                paths.append(text)
        if not paths:
            raise FileChecksumError("paths holds no file name.")

    try:
        if not paths:
            found, unreadable = {}, {}
        elif host and not host.is_local:
            found, unreadable = _hash_on(host, paths, timeout=timeout)
        else:
            found, unreadable = _hash_here(paths)
    except HostCommandError as exc:
        raise FileChecksumError(str(exc)) from exc

    files = [found[path] for path in paths if path in found]
    return {
        **listing,
        "algorithm": algorithm,
        "host": host.host if host and not host.is_local else "local",
        "files": files,
        "missing": [path for path in paths if path not in found and path not in unreadable],
        # There, opened, and its bytes could not be read (2026-12-18): neither hashed nor missing - the caller
        # decides what a damaged backup means, as it does a missing one.
        "unreadable": [unreadable[path] for path in paths if path in unreadable],
        "file_count": len(files),
        "bytes_total": sum(int(item.get("size_bytes") or 0) for item in files),
    }
