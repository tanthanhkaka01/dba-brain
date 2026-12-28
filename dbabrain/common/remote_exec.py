"""Single source of truth for **reaching a VM and running a command on it**.

Every app that needs a remote machine — the metrics cmd collectors, the SRE lab
provisioner, backup/restore's Linux targets, the control app driving the worker host —
used to carry its own paramiko connect and its own ``Invoke-Command`` wrapper. Same
three concerns re-implemented four times: *how do I authenticate*, *how do I open the
session*, *how do I run a command and read back rc/stdout/stderr*. This module owns all
three, for both transports:

* **ssh**   — paramiko, opened through :mod:`dbabrain.common.ssh` (key or password);
* **winrm** — PowerShell remoting, via ``pypsrp`` when installed, else a local
  ``powershell -Command Invoke-Command`` wrapper (Windows collector hosts);
* **local** — plain ``subprocess`` on this host, so a caller can treat "no remoting"
  as just another method instead of branching;
* **wmi**   — DCOM on port 135, for a Windows host with neither SSH nor WinRM (Windows Server
  2003); the session lives in :mod:`dbabrain.common.wmi` and runs commands under ``cmd.exe``.

**Input is a JSON object**, the same shape already stored in ``db_instances.json`` as
``cmd_access`` (plus the ``remote_credentials`` entry), so config travels straight into
the API with no per-app translation::

    access = {
        "method": "ssh",            # ssh | winrm | wmi | local
        "host": "192.0.2.5",
        "port": 22,                 # defaults: ssh 22, winrm 5985 (5986 with ssl), wmi 135
        "username": "ubuntu",       # may instead come from the credential object
        "auth_type": "key",         # ssh: key | password
        "key_file": "/keys/worker.key",   # an absolute path - no name is looked up
        "password_ref": "vm_pw",    # a ref in `secrets` or the environment (or password)
        "shell": "bash",            # bash | powershell | cmd
        "timeout_seconds": 30,
    }
    with open_session(access, secrets=secrets) as session:
        result = session.run("systemctl is-active docker")
    result.exit_code, result.stdout, result.stderr

:class:`RemoteResult` is JSON-shaped on the way out too (``result.to_dict()``), and
:meth:`RemoteAccess.to_dict` redacts the password so an access object is always safe to
log. Auth rules stay in ``common.ssh`` — this module is the session/execution layer on top of
it, never a second copy of it.

**Nothing is looked up here** (rules R09, 0.24.0). Until then a bare key name was found under
``data/ssh_keys/`` and a ``password_ref`` nobody had handed over was read from the encrypted store
on disk - so every module that reached a host through this one was a reader of ``data/`` without
importing anything that said so. The caller states the login: a key file by its absolute path, a
password, or a ref in ``secrets`` / the environment. An app turns a configured block into that
with ``lib.data_sources.ssh_login`` / ``request_fill``.
"""

from __future__ import annotations

from dbabrain.lib import errors, process_liveness
import base64
import contextlib
import os
import re
import shlex
import socket
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Iterator, Sequence

from dbabrain.lib.cmd_access import is_key_name
from dbabrain.lib.coerce import as_text
from dbabrain.lib.coerce import as_bool as _as_bool, as_int as _as_int
from dbabrain.lib.powershell import (  # noqa: F401 - one definition, see that module
    build_invoke_command_argv,
    build_invoke_command_script,
    encode_powershell_command,
    quote_powershell,
)
from dbabrain.lib.shell import (  # noqa: F401 - SHELL_* one definition, see that module
    POWERSHELL_NOT_FOUND_HINT, SHELL_BASH, SHELL_CMD, SHELL_POWERSHELL, powershell_executable)
from dbabrain.common.ssh import (
    SshAuthError,
    SshConnectError,
    SshError,
    SshTimeoutError,
    open_ssh_client,
)

__all__ = [
    "DEFAULT_SSH_PORT",
    "DEFAULT_SESSION_TIMEOUT_SECONDS",
    "DEFAULT_WINRM_PORT",
    "DEFAULT_WINRM_SSL_PORT",
    "LocalSession",
    "RemoteAccess",
    "RemoteAuthError",
    "RemoteConnectError",
    "RemoteExecError",
    "RemoteResult",
    "RemoteSession",
    "RemoteTimeoutError",
    "SUPPORTED_METHODS",
    "SUPPORTED_SHELLS",
    "SshSession",
    "WinrmSession",
    "build_invoke_command_argv",
    "build_invoke_command_script",
    "open_session",
    "quote_powershell",
    "resolve_secret_value",
    "run_command",
    "run_script",
    "shell_prelude",
    "env_on_stdin",
]

METHOD_LOCAL = "local"
METHOD_SSH = "ssh"
METHOD_WINRM = "winrm"
METHOD_WMI = "wmi"
SUPPORTED_METHODS = frozenset({METHOD_LOCAL, METHOD_SSH, METHOD_WINRM, METHOD_WMI})

SUPPORTED_SHELLS = frozenset({SHELL_BASH, SHELL_POWERSHELL, SHELL_CMD})

DEFAULT_SSH_PORT = 22
DEFAULT_WINRM_PORT = 5985
DEFAULT_WINRM_SSL_PORT = 5986
#: DCOM's endpoint mapper. WMI then moves to a port the host hands out, which no setting here can name.
DEFAULT_WMI_PORT = 135
#: How long to wait for a remote session to open. Not the command's own deadline — see
#: `command_timeout_seconds`; the two are separate on purpose.
DEFAULT_SESSION_TIMEOUT_SECONDS = 30
#: How long an SSH command's output is still read once its exit status has come. The status is the end
#: of the command: a process it started may keep the channel open for hours (an Oracle instance RMAN
#: restarted inherited RMAN's descriptor on the session's stdout). sshd may send the status before the
#: last of the output, so what still comes is read for this long - and not a moment more once the
#: channel says EOF, which is every ordinary command.
DEFAULT_OUTPUT_AFTER_EXIT_SECONDS = 5
#: One read off a channel. The old poll took 4 KiB per 50 ms - 80 KiB/s for a long listing.
_CHANNEL_CHUNK = 32768
_CHANNEL_POLL_SECONDS = 0.05


# --------------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------------- #
class RemoteExecError(errors.OperationFailed):
    """A remote session or command failed.

    Carries the transport context (``method``/``host``) plus whatever output was read
    before the failure, so a caller can log or re-wrap it without a second round trip.
    """

    def __init__(
        self,
        message: str,
        *,
        method: str = "",
        host: str = "",
        command: str = "",
        exit_code: int | None = None,
        stdout: str = "",
        stderr: str = "",
        duration_seconds: float = 0.0,
    ) -> None:
        super().__init__(message)
        self.method = method
        self.host = host
        self.command = command
        self.exit_code = exit_code
        self.stdout = stdout
        self.stderr = stderr
        self.duration_seconds = duration_seconds


class RemoteAuthError(RemoteExecError):
    """Credentials were rejected by the remote host."""

    kind = errors.KIND_UNREACHABLE


class RemoteConnectError(RemoteExecError):
    """The host could not be reached (port closed, no route, service down)."""

    kind = errors.KIND_UNREACHABLE


class RemoteTimeoutError(RemoteExecError):
    """Connect or command exceeded the configured timeout."""

    kind = errors.KIND_UNREACHABLE


class RemoteCommandTimeoutError(RemoteTimeoutError):
    """The command **started** and was cut off at its deadline - not a connect that timed out.

    The two must not look the same to a caller: a RESTORE LOG cut off mid-way leaves a database
    whose state has to be inspected, while a connect that never happened can simply be retried.
    It carries what the command had printed (``stdout`` / ``stderr``). A :class:`RemoteTimeoutError`,
    so every handler written for that one still catches it.
    """

    kind = errors.KIND_FAILED


#: What ``paramiko`` answers when a channel closed and the server never said how the command ended.
NO_EXIT_STATUS = -1
#: Said beside it: a bare ``-1`` reads as the command's own exit code, and it is no word on the command at all.
NO_EXIT_STATUS_SAID = ("dbabrain: no exit status came - the connection closed under the command, or a signal ended it on the "
                       "host. Whether it finished is not known; look on the host before running it again.")


# --------------------------------------------------------------------------- #
# Result
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class RemoteResult:
    """One command's outcome, JSON-shaped via :meth:`to_dict`."""

    method: str
    host: str
    command: str
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    duration_seconds: float = 0.0
    #: Over WinRM, which of its two backends ran the command: ``pypsrp``, or ``powershell`` - a
    #: local PowerShell driving ``Invoke-Command`` when ``pypsrp`` is not installed. The second is
    #: not the first's equal (a WORKGROUP host refuses it) and only a failure ever said which had
    #: run; a fallback in *how* is reported always. Empty for SSH and local.
    backend: str = ""

    @property
    def ok(self) -> bool:
        return self.exit_code == 0

    def check(self) -> "RemoteResult":
        """Return self when the command succeeded, else raise :class:`RemoteExecError`."""
        if self.ok:
            return self
        detail = (self.stderr or self.stdout or "").strip()
        raise RemoteExecError(
            f"Remote command exited with code {self.exit_code} on {self.host or 'local'}"
            + (f": {detail[:500]}" if detail else "."),
            method=self.method,
            host=self.host,
            command=self.command,
            exit_code=self.exit_code,
            stdout=self.stdout,
            stderr=self.stderr,
            duration_seconds=self.duration_seconds,
        )

    def to_dict(self) -> dict[str, Any]:
        item = {
            "method": self.method,
            "host": self.host,
            "command": self.command,
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "duration_ms": int(round(self.duration_seconds * 1000)),
        }
        if self.backend:
            item["backend"] = self.backend
        return item

    def to_completed_process(self) -> subprocess.CompletedProcess:
        """Adapt to ``subprocess.CompletedProcess`` for callers written against it."""
        return subprocess.CompletedProcess(
            args=self.command, returncode=self.exit_code, stdout=self.stdout, stderr=self.stderr
        )


# --------------------------------------------------------------------------- #
# Access object (the JSON input)
# --------------------------------------------------------------------------- #
def resolve_secret_value(
    values: dict[str, Any],
    *,
    secrets: dict[str, str] | None = None,
    value_key: str = "password",
    env_key: str = "password_env",
    ref_key: str = "password_ref",
) -> str:
    """:func:`dbabrain.lib.secret_value.resolve_secret_value`, failing as a :class:`RemoteExecError`.

    The rule is ``lib``'s since 0.24.0 so an app can resolve the same fields without importing
    ``common``; the words of a failure are the same either way.
    """
    from dbabrain.lib.secret_value import SecretValueError, resolve_secret_value as _resolve

    try:
        return _resolve(values, secrets=secrets, value_key=value_key,
                        env_key=env_key, ref_key=ref_key)
    except SecretValueError as exc:
        raise RemoteExecError(str(exc)) from exc


def _output_after_exit(value: Any) -> float:
    """``output_after_exit_seconds`` as stated on the access object, or its default; a wrong value is refused."""
    if value is None or str(value).strip() == "":
        return float(DEFAULT_OUTPUT_AFTER_EXIT_SECONDS)
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        raise RemoteExecError(f"output_after_exit_seconds must be a number of seconds; got {value!r}.") from None
    if not 0 <= seconds <= 600:
        raise RemoteExecError(f"output_after_exit_seconds must be 0 - 600; got {value!r}.")
    return seconds


@dataclass(frozen=True)
class RemoteAccess:
    """A normalized, validated remote-access spec — built from a JSON object.

    Construct with :meth:`from_json`; the raw dict is never used directly so every app
    gets the same defaults (ports, shell per platform, timeout) and the same validation.
    """

    method: str
    host: str = ""
    port: int = 0
    username: str = ""
    platform: str = ""
    shell: str = ""
    auth_type: str = "key"
    key_file: str | None = None
    password: str = field(default="", repr=False)
    #: What opens a sealed key file - resolved by the caller, never a ref looked up here.
    key_passphrase: str = field(default="", repr=False)
    # Opening the session. Short by design: a reachable host answers in seconds.
    timeout_seconds: int = DEFAULT_SESSION_TIMEOUT_SECONDS
    # Running a command over that session. None = unbounded, like `ssh host cmd`, because a
    # remote command may legitimately run for an hour. Never defaulted to the connect timeout.
    command_timeout_seconds: int | None = None
    # SSH: how long output is still read after the exit status (DEFAULT_OUTPUT_AFTER_EXIT_SECONDS).
    output_after_exit_seconds: float = DEFAULT_OUTPUT_AFTER_EXIT_SECONDS
    ssl: bool = False
    winrm_auth: str = "negotiate"
    cert_validation: bool = False
    enabled: bool = True

    # ------------------------------------------------------------------ #
    @classmethod
    def from_json(
        cls,
        access: dict[str, Any] | "RemoteAccess" | None,
        *,
        credential: dict[str, Any] | None = None,
        secrets: dict[str, str] | None = None,
        default_host: str = "",
        default_method: str = "",
        default_timeout_seconds: int = DEFAULT_SESSION_TIMEOUT_SECONDS,
    ) -> "RemoteAccess":
        """Normalize a ``cmd_access``-shaped JSON object into a :class:`RemoteAccess`.

        ``credential`` is an optional second JSON object (a ``remote_credentials`` entry:
        ``username`` + ``password``/``password_ref``/``password_env``); its values fill in
        anything the access object does not carry itself. ``secrets`` holds the values of the refs
        the objects name - a ``password_ref`` is found there or in the environment, never on disk.
        """
        if isinstance(access, RemoteAccess):
            return access
        values: dict[str, Any] = dict(access or {})
        merged: dict[str, Any] = {**(credential or {}), **values}
        if values.get("passphrase"):
            raise RemoteExecError("Remote access has no 'passphrase': what opens a sealed key_file is 'key_passphrase'.")

        method = str(values.get("method") or default_method or "").strip().lower()
        if not method:
            raise RemoteExecError(
                "Remote access needs a 'method' (one of: " + ", ".join(sorted(SUPPORTED_METHODS)) + ")."
            )
        if method not in SUPPORTED_METHODS:
            raise RemoteExecError(
                f"Unsupported remote access method '{method}'. Expected one of: "
                + ", ".join(sorted(SUPPORTED_METHODS))
                + "."
            )

        host = str(values.get("host") or default_host or "").strip()
        if method != METHOD_LOCAL and not host:
            raise RemoteExecError(f"Remote access method '{method}' needs a 'host'.")

        platform = str(values.get("platform") or "").strip().lower()
        ssl = _as_bool(values.get("ssl"), default=False)
        timeout_seconds = _as_int(
            values.get("timeout_seconds"), default=int(default_timeout_seconds or DEFAULT_SESSION_TIMEOUT_SECONDS)
        )
        timeout_seconds = max(1, timeout_seconds)

        if method == METHOD_SSH:
            port = _as_int(values.get("port"), default=DEFAULT_SSH_PORT)
        elif method == METHOD_WINRM:
            port = _as_int(values.get("port"), default=DEFAULT_WINRM_SSL_PORT if ssl else DEFAULT_WINRM_PORT)
        elif method == METHOD_WMI:
            port = DEFAULT_WMI_PORT
        else:
            port = 0

        shell = str(values.get("shell") or "").strip().lower()
        if shell and shell not in SUPPORTED_SHELLS:
            raise RemoteExecError(
                f"Unsupported shell '{shell}'. Expected one of: " + ", ".join(sorted(SUPPORTED_SHELLS)) + "."
            )
        if method == METHOD_WMI and shell not in ("", SHELL_CMD):
            # The host a WMI block exists for (Windows 2003) has no PowerShell to run a script in.
            raise RemoteExecError(f"Remote access method 'wmi' runs cmd.exe; shell '{shell}' cannot be used over it.")
        if not shell:
            # WinRM is PowerShell remoting by definition; WMI starts cmd.exe; SSH/local follow the platform.
            if method == METHOD_WMI:
                shell = SHELL_CMD
            else:
                shell = SHELL_POWERSHELL if (method == METHOD_WINRM or platform == "windows") else SHELL_BASH

        auth_type = str(values.get("auth_type")
                        or ("password" if method in (METHOD_WINRM, METHOD_WMI) else "key")).strip().lower()
        username = str(merged.get("username") or "").strip()

        key_file = str(values.get("key_file") or "").strip() or None
        if key_file and method == METHOD_SSH and auth_type != "password" and is_key_name(key_file):
            # A name would be looked up under data/ssh_keys/, which this layer does not read.
            raise RemoteExecError(
                f"key_file {key_file!r} is a name, which would be looked up under data/ssh_keys/; "
                "state the key's full path (rules R09 - lib.data_sources.ssh_login resolves one).")

        password = ""
        if method in (METHOD_WINRM, METHOD_WMI) or (method == METHOD_SSH and auth_type == "password"):
            password = resolve_secret_value(merged, secrets=secrets)
        elif method == METHOD_SSH and key_file:
            # Key auth: any password present is the key's passphrase, and it is optional —
            # never fail on a ref that does not resolve, the key alone is usually enough.
            try:
                password = resolve_secret_value(merged, secrets=secrets)
            except RemoteExecError:
                password = ""

        return cls(
            method=method,
            host=host,
            port=port,
            username=username,
            platform=platform,
            shell=shell,
            auth_type=auth_type,
            key_file=key_file,
            password=password,
            key_passphrase=(str(values.get("key_passphrase") or "")
                            if method == METHOD_SSH and key_file and auth_type != "password" else ""),
            timeout_seconds=timeout_seconds,
            command_timeout_seconds=(
                int(values["command_timeout_seconds"])
                if str(values.get("command_timeout_seconds") or "").strip()
                else None
            ),
            output_after_exit_seconds=_output_after_exit(values.get("output_after_exit_seconds")),
            ssl=ssl,
            winrm_auth=str(values.get("auth") or values.get("winrm_auth") or "negotiate").strip() or "negotiate",
            cert_validation=_as_bool(values.get("cert_validation"), default=False),
            enabled=_as_bool(values.get("enabled"), default=True),
        )

    # ------------------------------------------------------------------ #
    @property
    def is_powershell(self) -> bool:
        return self.shell == SHELL_POWERSHELL

    def describe(self) -> str:
        if self.method == METHOD_LOCAL:
            return "local"
        who = f"{self.username}@" if self.username else ""
        return f"{who}{self.host}:{self.port} ({self.method})"

    def to_dict(self) -> dict[str, Any]:
        """JSON view of the access object. **The password is redacted** so the result is
        always safe to log or embed in an event payload."""
        return {
            "method": self.method,
            "host": self.host,
            "port": self.port,
            "username": self.username,
            "platform": self.platform,
            "shell": self.shell,
            "auth_type": self.auth_type,
            "key_file": self.key_file,
            "password": "***" if self.password else "",
            "key_passphrase": "***" if self.key_passphrase else "",
            "timeout_seconds": self.timeout_seconds,
            "ssl": self.ssl,
            "winrm_auth": self.winrm_auth,
            "cert_validation": self.cert_validation,
            "enabled": self.enabled,
        }


# `_as_bool` / `_as_int` are `dbabrain.lib.coerce.as_bool` / `as_int` since 2026-08-15 — the same
# two functions, moved out when `cmd_access` parsing (which `lib` owns) needed them and could not
# import `common`. The private names are kept as aliases so this module's own call sites read as
# they always did; see the import at the top of the file.


# --------------------------------------------------------------------------- #
# Script/command shaping — shared by every transport
# --------------------------------------------------------------------------- #
def shell_prelude(env: dict[str, str] | None, *, shell: str) -> str:
    """Assignments prepended to a script so the remote shell sees ``env`` as variables.

    The remote side gets no environment from us (SSH's ``AcceptEnv`` is usually closed and
    WinRM starts a fresh session), so values travel inside the script text itself, each as text to its shell: a
    password with a typographic quote ended the PowerShell literal it stood in, and its middle was run.

    A ``cmd`` script is one command line (:func:`_script_to_command`), where nothing makes a ``"`` or a ``%`` plain text:
    a value that holds one is refused by its name, never handed on changed.
    """
    if not env:
        return ""
    lines: list[str] = []
    for name, value in env.items():
        if not _ENV_NAME.fullmatch(str(name)):
            # Written into the script as it is, in front of the value: a name with a `;` in it is a line of its own.
            raise RemoteExecError(f"{name!r} is not a variable name a shell can set")
        text = str(value)
        if shell == SHELL_POWERSHELL:
            lines.append(f"$env:{name} = {quote_powershell(text)}")
        elif shell == SHELL_CMD:
            if any(char in text for char in '"%\r\n'):
                raise RemoteExecError(f"the value of {name} holds a double quote, a percent sign or a line break, which a cmd "
                                      "command line cannot carry as it is - run this through PowerShell")
            lines.append(f'set "{name}={text}"')
        else:
            lines.append("export {}='{}'".format(name, text.replace("'", "'\\''")))
    return "\n".join(lines) + "\n"


#: The shell variables the env reader uses; unset again before the script's own first line.
_ENV_LINE = "__dbabrain_env"
_ENV_VALUE = "__dbabrain_v"
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

#: Reads ``NAME=<base64>`` lines off stdin up to an empty one and exports each, decoded. ``read``,
#: ``export`` and ``printf`` are builtins and ``base64 -d`` gets the value on a pipe, so a value is
#: on no argv; the ``x`` keeps a trailing newline the command substitution would strip.
ENV_READER = (
    f'while IFS= read -r {_ENV_LINE} && [ -n "${_ENV_LINE}" ]; do '
    f'{_ENV_VALUE}="$(printf %s "${{{_ENV_LINE}#*=}}" | base64 -d; printf x)"; '
    f'export "${{{_ENV_LINE}%%=*}}=${{{_ENV_VALUE}%x}}"; done; unset {_ENV_LINE} {_ENV_VALUE}\n'
)


def env_on_stdin(env: dict[str, str] | None, *, shell: str,
                 stdin: str | bytes | None = None) -> tuple[str, str | bytes | None]:
    """``(prelude, stdin)`` that give a POSIX shell ``env`` without writing a value down.

    :func:`shell_prelude` puts each value into the script's text, and over SSH that text is a file
    in the login's home while it runs, or the remote shell's argv for a single command: a database
    password sat on the database host's disk, or in its process list, for the whole run (2.0.0).
    Here the text holds the names and a reader; the values, base64, go first on the run's stdin
    and end at an empty line - whatever the caller hands as stdin follows them.

    PowerShell and cmd are not covered: a ``-File`` script's stdin is not dependable over Windows
    OpenSSH, and WinRM has none. They keep :func:`shell_prelude`.
    """
    if not env:
        return "", stdin
    if shell in (SHELL_POWERSHELL, SHELL_CMD):
        return shell_prelude(env, shell=shell), stdin
    lines = []
    for name, value in env.items():
        if not _ENV_NAME.fullmatch(str(name)):
            raise RemoteExecError(f"{name!r} is not a variable name a shell can export")
        encoded = base64.b64encode(str(value).encode("utf-8")).decode("ascii")
        lines.append(f"{name}={encoded}\n")
    block = "".join(lines) + "\n"
    if stdin is None:
        return ENV_READER, block
    if isinstance(stdin, bytes):
        return ENV_READER, block.encode("ascii") + stdin
    return ENV_READER, block + str(stdin)


def _script_to_command(script_text: str, *, shell: str) -> tuple[str, bytes | None]:
    """A ``cmd`` script as one command line - the only shell whose script is not a file.

    cmd.exe has no script-from-stdin mode worth relying on and no reason to be handed a file, so
    its lines are joined. bash and PowerShell scripts travel as a file (:func:`script_file_name`).
    """
    joined = " && ".join(line for line in str(script_text).splitlines() if line.strip())
    return f"cmd.exe /c {joined}", None


# --------------------------------------------------------------------------- #
# A script is a FILE on the machine that runs it (0.25.0)
# --------------------------------------------------------------------------- #
#: Until 0.25.0 a bash script was the remote shell's **stdin** (``bash -s``). Any command in it that
#: reads stdin - ``docker compose exec`` does, ``-i`` is its default - read the rest of the script
#: instead, and the run ended early: exit 0, no error, the tail never run. A PowerShell script
#: went as ``-EncodedCommand``, which runs out of command line past ~8 KB of script. So both are
#: written to a file first, private to the login, run with stdin closed, and removed.
SCRIPT_FILE_PREFIX = ".dbabrain_script_"


def script_file_name(shell: str) -> str:
    """A name no other run can hold: the file goes in the login's home, beside nothing of ours."""
    return f"{SCRIPT_FILE_PREFIX}{uuid.uuid4().hex}{'.ps1' if shell == SHELL_POWERSHELL else '.sh'}"


def script_file_bytes(script_text: str, *, shell: str) -> bytes:
    """The file's bytes. PowerShell's carry a BOM: without one Windows PowerShell 5.1 reads a
    ``-File`` script in the ANSI codepage, and a non-ASCII path in it becomes a path nothing has."""
    body = str(script_text).encode("utf-8")
    return b"\xef\xbb\xbf" + body if shell == SHELL_POWERSHELL else body


def script_file_command(path: str, *, shell: str, stdin_open: bool = False) -> str:
    """The command line that runs the file at ``path`` - stdin closed, the file gone afterwards.

    For bash the file is removed by a ``trap`` in the same command, so it goes even when the
    connection drops mid-run; the caller removes it again, which covers a run that never started.

    ``stdin_open`` leaves the session's stdin to the script: the caller hands it something to read
    there (a secret that must not be written into the file). Closed by default because a
    ``docker exec -i`` inside a script fed on stdin used to eat the rest of it (0.25.0).
    """
    if shell == SHELL_POWERSHELL:
        return f"powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File {quote_powershell(path)}"
    quoted = shlex.quote(path)
    return f"trap {shlex.quote('rm -f ' + quoted)} EXIT; bash {quoted}" + ("" if stdin_open else " < /dev/null")


def windows_path(path: str) -> str:
    """A path Windows OpenSSH's SFTP reported, as PowerShell needs it.

    SFTP speaks POSIX there: ``normalize()`` answers ``/C:/Users/x/y.ps1``, and ``-File`` on that
    fails with "The given path's format is not supported" - a message that reads like a
    permissions or quoting problem and is neither.
    """
    text = str(path)
    if len(text) > 2 and text[0] == "/" and text[2] == ":":
        text = text[1:]
    return text.replace("/", "\\")


def _join_command(command: str | Sequence[str], *, cwd: str | None = None) -> str:
    """Render a command (string or argv) as one remote command line, optionally under ``cwd``."""
    if isinstance(command, (list, tuple)):
        text = " ".join(shlex.quote(str(part)) for part in command)
    else:
        text = str(command)
    if cwd:
        text = f"cd {shlex.quote(str(cwd))} && {text}"
    return text


# --------------------------------------------------------------------------- #
# Sessions
# --------------------------------------------------------------------------- #
class RemoteSession:
    """A connection to one machine. Subclasses implement the transport.

    Use as a context manager so the connection is closed on every path::

        with open_session(access) as session:
            session.run("uptime").check()
    """

    def __init__(self, access: RemoteAccess) -> None:
        self.access = access

    # -- transport face ------------------------------------------------- #
    def run(
        self,
        command: str | Sequence[str],
        *,
        timeout_seconds: int | None = None,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        stdin: str | bytes | None = None,
        check: bool = False,
        on_output: Any = None,
    ) -> RemoteResult:
        """Run one command on the machine and return its rc/stdout/stderr.

        ``on_output`` is called with each stdout line as it arrives (local, SSH; WinRM when the
        command ends). A command cut off at ``timeout_seconds`` raises
        :class:`RemoteCommandTimeoutError` carrying what it had printed.
        """
        raise NotImplementedError

    def run_script(
        self,
        script: str | Path,
        *,
        shell: str | None = None,
        timeout_seconds: int | None = None,
        env: dict[str, str] | None = None,
        check: bool = False,
        stdin: str | bytes | None = None,
    ) -> RemoteResult:
        """Ship a whole script (text, or a local file whose text is read) and run it.

        ``stdin`` is what the script reads on its standard input; without it the input is empty.
        It is how a secret reaches a script without being written into it (2.0.0): the script is a
        file on the host's disk for as long as it runs, and a value inside it - even 0600, even
        removed after - stays in the disk's blocks and in a session that dropped.
        """
        raise NotImplementedError

    def close(self) -> None:
        return None

    # -- plumbing ------------------------------------------------------- #
    def __enter__(self) -> "RemoteSession":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def _timeout(self, timeout_seconds: int | None) -> int | None:
        """How long this *command* may run — **not** the connect timeout.

        The two are different questions and must not share a number: opening a session to a
        reachable host takes seconds, while the command it then runs can legitimately take
        an hour (`docker compose up` pulling a 1.5 GB image, an RMAN duplicate, a restore).
        Capping commands at the connect timeout silently killed exactly the long operations
        this module exists to drive.

        So a command is **unbounded by default**, matching a plain ``ssh host cmd``. A caller
        that needs a bound passes one explicitly (metrics does, per metric), or sets
        ``command_timeout_seconds`` on the access object.
        """
        if timeout_seconds is not None:
            return max(1, int(timeout_seconds))
        if self.access.command_timeout_seconds:
            return max(1, int(self.access.command_timeout_seconds))
        return None

    def _script_text(self, script: str | Path, *, shell: str, env: dict[str, str] | None) -> str:
        if isinstance(script, Path):
            # utf-8-sig: PowerShell scripts authored on Windows carry a BOM.
            body = script.read_text(encoding="utf-8-sig")
        else:
            body = str(script)
        return shell_prelude(env, shell=shell) + body

    def _script_parts(self, script: str | Path, *, shell: str, env: dict[str, str] | None,
                      stdin: str | bytes | None) -> tuple[str, str | bytes | None]:
        """The script's text and what it reads on stdin: the env's values go on stdin
        (:func:`env_on_stdin`), so the text - a file on the host - names them only."""
        body = self._script_text(script, shell=shell, env=None)
        prelude, stdin = env_on_stdin(env, shell=shell, stdin=stdin)
        return prelude + body, stdin

    def _result(self, command: str, exit_code: int, stdout: str, stderr: str, started: float) -> RemoteResult:
        return RemoteResult(
            method=self.access.method,
            host=self.access.host,
            command=command,
            exit_code=int(exit_code),
            stdout=stdout,
            stderr=stderr,
            duration_seconds=round(time.monotonic() - started, 3),
        )


def _past_its_time(timeout: int | None, still_running: list[int]) -> str:
    left = f" Still running after it was stopped: pid {', '.join(map(str, still_running))}." if still_running else ""
    return f"Local command timed out after {timeout} seconds.{left}"


def _what_is_left(process: subprocess.Popen, exc: subprocess.TimeoutExpired) -> tuple[str, str]:
    """What a stopped command had written. A pipe still held by something outside its tree is not waited for."""
    try:
        said, wrong = process.communicate(timeout=5)
        return said or "", wrong or ""
    except subprocess.TimeoutExpired:
        return as_text(exc.stdout), as_text(exc.stderr)


class LocalSession(RemoteSession):
    """"Remote" execution on this host — the no-remoting case, same API as the rest."""

    def run(
        self,
        command: str | Sequence[str],
        *,
        timeout_seconds: int | None = None,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        stdin: str | bytes | None = None,
        check: bool = False,
        on_output: Any = None,
    ) -> RemoteResult:
        timeout = self._timeout(timeout_seconds)
        argv: list[str] | str
        if isinstance(command, (list, tuple)):
            argv = [str(part) for part in command]
            shown = _join_command(argv)
        else:
            argv = str(command)
            shown = argv
        process_env = os.environ.copy()
        process_env.update({str(k): str(v) for k, v in (env or {}).items()})
        started = time.monotonic()
        if on_output is not None:
            result = self._run_streaming(argv, shown=shown, cwd=cwd, env=process_env, stdin=stdin,
                                         timeout=timeout, on_output=on_output, started=started)
            return result.check() if check else result
        text = stdin if isinstance(stdin, str) else (stdin.decode("utf-8") if stdin else None)
        try:
            process = subprocess.Popen(argv, shell=not isinstance(argv, list), cwd=cwd, env=process_env, text=True,
                                       stdin=None if text is None else subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except FileNotFoundError as exc:
            raise RemoteExecError(f"Command not found: {exc}", method=self.access.method, command=shown) from exc
        try:
            said, wrong = process.communicate(input=text, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            still_running = process_liveness.stop_started(process)
            said, wrong = _what_is_left(process, exc)
            raise RemoteCommandTimeoutError(
                _past_its_time(timeout, still_running),
                method=self.access.method,
                command=shown,
                stdout=said,
                stderr=wrong,
                duration_seconds=round(time.monotonic() - started, 3),
            ) from exc
        except BaseException:
            process_liveness.stop_and_collect(process)   # Ctrl-C while waiting: it must not outlive the call
            raise
        result = self._result(shown, process.returncode, said or "", wrong or "", started)
        return result.check() if check else result

    def _run_streaming(self, argv: list[str] | str, *, shown: str, cwd: str | None, env: dict[str, str],
                       stdin: str | bytes | None, timeout: int | None, on_output: Any,
                       started: float) -> RemoteResult:
        """``run`` with each stdout line handed to ``on_output`` as it arrives."""
        try:
            process = subprocess.Popen(
                argv, shell=not isinstance(argv, list), cwd=cwd, env=env, text=True, encoding="utf-8",
                errors="replace", stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL)
        except FileNotFoundError as exc:
            raise RemoteExecError(f"Command not found: {exc}", method=self.access.method, command=shown) from exc
        lines: list[str] = []
        errors: list[str] = []

        def read_out() -> None:
            assert process.stdout is not None
            for line in process.stdout:
                lines.append(line)
                on_output(line)

        def read_err() -> None:
            assert process.stderr is not None
            errors.append(process.stderr.read())

        readers = [threading.Thread(target=read_out, daemon=True), threading.Thread(target=read_err, daemon=True)]
        for reader in readers:
            reader.start()
        if stdin is not None and process.stdin is not None:
            process.stdin.write(stdin if isinstance(stdin, str) else stdin.decode("utf-8"))
            process.stdin.close()
        try:
            exit_code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            still_running = process_liveness.stop_started(process)
            for reader in readers:
                reader.join(timeout=5)
            raise RemoteCommandTimeoutError(
                _past_its_time(timeout, still_running), method=self.access.method, command=shown,
                stdout="".join(lines), stderr="".join(errors),
                duration_seconds=round(time.monotonic() - started, 3)) from exc
        for reader in readers:
            reader.join()
        return self._result(shown, exit_code, "".join(lines), "".join(errors), started)

    def run_script(
        self,
        script: str | Path,
        *,
        shell: str | None = None,
        timeout_seconds: int | None = None,
        env: dict[str, str] | None = None,
        check: bool = False,
        stdin: str | bytes | None = None,
    ) -> RemoteResult:
        target_shell = (shell or self.access.shell or SHELL_BASH).lower()
        text, stdin = self._script_parts(script, shell=target_shell, env=env, stdin=stdin)
        if target_shell == SHELL_CMD:
            return self.run(_script_to_command(text, shell=SHELL_CMD)[0], timeout_seconds=timeout_seconds,
                            check=check, stdin=stdin)
        # mkstemp: created exclusively, readable by this user only - a PowerShell env prelude can
        # still hold a value. The run gets an empty stdin, never this process's own.
        handle, path = tempfile.mkstemp(prefix=SCRIPT_FILE_PREFIX,
                                        suffix=".ps1" if target_shell == SHELL_POWERSHELL else ".sh")
        try:
            with os.fdopen(handle, "wb") as file:
                file.write(script_file_bytes(text, shell=target_shell))
            if target_shell == SHELL_POWERSHELL:
                argv = [powershell_executable(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
                        "Bypass", "-File", path]
            else:
                argv = ["bash", path]
            return self.run(argv, timeout_seconds=timeout_seconds, stdin="" if stdin is None else stdin,
                            check=check)
        finally:
            try:
                os.remove(path)
            except OSError:
                pass


#: The longest a closed connection's own thread is waited for. It ends within milliseconds of being woken; one that has not by
#: then is left, and whoever looks for threads left running finds it.
_THREAD_END_SECONDS = 2.0


def close_ssh_client(client) -> None:
    """Close a client and wait for the thread paramiko reads its connection with.

    ``SSHClient.close`` returns while that thread still waits on the socket, for up to a tenth of a second. In a process
    that ends with its command nobody sees it; one that stays (``common.cli_standing``) looks for threads its request left
    running, found this one, and was ended for it - one in twenty of the metric processes kept for a pass.

    The thread is woken rather than sat out, by a second handle on its socket: shut down before the close, the socket is a
    failed connection to the thread and it says so on stderr; after it, the thread knows the connection was closed.
    """
    transport = client.get_transport() if hasattr(client, "get_transport") else None
    waker = None
    with contextlib.suppress(AttributeError, OSError):  # Never connected, or closed by the other end: nothing waits.
        waker = transport.sock.dup()
    client.close()
    if waker is not None:
        with contextlib.suppress(OSError):
            waker.shutdown(socket.SHUT_RDWR)
        waker.close()
    if isinstance(transport, threading.Thread):
        transport.join(_THREAD_END_SECONDS)


class SshSession(RemoteSession):
    """One paramiko SSH connection, opened lazily and reused for every command.

    The connection itself (key vs password, no silent agent fallback) is opened by
    :func:`dbabrain.common.ssh.open_ssh_client`; this class owns the *session*: running
    commands, shipping scripts, and the SFTP file operations callers need alongside.
    """

    def __init__(self, access: RemoteAccess) -> None:
        super().__init__(access)
        self._client = None
        self._sftp = None

    # -- connection ----------------------------------------------------- #
    @property
    def client(self):
        """The underlying paramiko ``SSHClient`` (connecting on first use).

        Exposed as an escape hatch for callers that need paramiko directly — SFTP tuning,
        ``get_transport().open_session()`` for incremental reads. New code should prefer
        :meth:`run` / :meth:`run_script`.
        """
        return self._connect()

    def _connect(self):
        if self._client is not None:
            return self._client
        access = self.access
        key_filename = access.key_file if access.auth_type != "password" else None
        started = time.monotonic()
        try:
            self._client = open_ssh_client(
                access.host,
                access.username,
                port=access.port or DEFAULT_SSH_PORT,
                password=access.password or None,
                key_filename=key_filename,
                passphrase=(access.key_passphrase or None) if key_filename else None,
                timeout=access.timeout_seconds,
                # Key auth with no key file configured means the host is set up against the
                # agent / the user's default keys; let paramiko find them.
                allow_agent_fallback=not access.password and not key_filename,
                announce=False,
                close=close_ssh_client,
            )
        except SshError as exc:
            raise _classify_ssh_error(exc, access, round(time.monotonic() - started, 3)) from exc
        return self._client

    def close(self) -> None:
        if self._sftp is not None:
            try:
                self._sftp.close()
            except Exception:  # noqa: BLE001 - closing a dead session must not mask the real error.
                pass
            self._sftp = None
        if self._client is not None:
            try:
                close_ssh_client(self._client)
            except Exception:  # noqa: BLE001
                pass
            self._client = None

    def reconnect(self) -> None:
        """Drop and reopen the session — needed after a change that only applies to a fresh
        login (adding the user to a group, for instance)."""
        self.close()
        self._connect()

    # -- execution ------------------------------------------------------ #
    def run(
        self,
        command: str | Sequence[str],
        *,
        timeout_seconds: int | None = None,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        stdin: str | bytes | None = None,
        check: bool = False,
        on_output: Any = None,
    ) -> RemoteResult:
        timeout = self._timeout(timeout_seconds)
        text = _join_command(command, cwd=cwd)
        if env:
            # The command line is the remote shell's argv, which `ps` shows to every login there:
            # a POSIX shell gets the values on stdin (env_on_stdin).
            prelude, stdin = env_on_stdin(env, shell=self.access.shell, stdin=stdin)
            text = prelude + text
        client = self._connect()
        started = time.monotonic()
        if on_output is not None:
            result = self._run_streaming(client, text, timeout=timeout, on_output=on_output, started=started,
                                         stdin=stdin)
            return result.check() if check else result
        try:
            stdin_ch, stdout_ch, stderr_ch = client.exec_command(text, timeout=timeout, get_pty=False)
            if stdin is not None:
                stdin_ch.write(stdin if isinstance(stdin, bytes) else str(stdin).encode("utf-8"))
                flush = getattr(stdin_ch, "flush", None)
                if callable(flush):
                    flush()  # paramiko buffers stdin; a sudo password must land before we wait.
            try:
                stdin_ch.channel.shutdown_write()
            except Exception:  # noqa: BLE001 - already closed by the peer; harmless.
                pass
        except (socket.timeout, TimeoutError) as exc:
            raise RemoteCommandTimeoutError(
                f"SSH command timed out after {timeout} seconds on {self.access.host}:{self.access.port}.",
                method=self.access.method,
                host=self.access.host,
                command=text,
                duration_seconds=round(time.monotonic() - started, 3),
            ) from exc
        except Exception as exc:  # noqa: BLE001 - channel/transport failures mid-command.
            raise RemoteExecError(
                f"SSH command execution error on {self.access.host}:{self.access.port}: {exc}",
                method=self.access.method,
                host=self.access.host,
                command=text,
                duration_seconds=round(time.monotonic() - started, 3),
            ) from exc
        # Never stdout_ch.read(): it ends only when every process holding the channel lets go of it,
        # and an instance RMAN restarted held it for hours after the command was over.
        result = self._collect(stdout_ch.channel, text, timeout=timeout, started=started)
        return result.check() if check else result

    def _run_streaming(self, client: Any, text: str, *, timeout: int | None, on_output: Any,
                       started: float, stdin: str | bytes | None = None) -> RemoteResult:
        """``run`` with each stdout line handed to ``on_output`` as it arrives.

        A channel of its own, polled, because a whole-output read gives nothing until the command
        ends - and a restore runs for an hour saying ``NN percent processed`` as it goes. The
        deadline is the command's whole run, not a gap between two reads.
        """
        try:
            channel = client.get_transport().open_session(timeout=self.access.timeout_seconds or None)
            channel.exec_command(text)
            if stdin is not None:
                # A secret the command reads first (sqlcmd's password) goes here, never into `text`,
                # which is the remote shell's argv. It used to be dropped on this path.
                channel.sendall(stdin if isinstance(stdin, bytes) else str(stdin).encode("utf-8"))
                channel.shutdown_write()
        except Exception as exc:  # noqa: BLE001 - channel/transport failures mid-command.
            raise RemoteExecError(
                f"SSH command execution error on {self.access.host}:{self.access.port}: {exc}",
                method=self.access.method, host=self.access.host, command=text,
                duration_seconds=round(time.monotonic() - started, 3)) from exc
        return self._collect(channel, text, timeout=timeout, started=started, on_output=on_output)

    def _collect(self, channel: Any, text: str, *, timeout: int | None, started: float,
                 on_output: Any = None) -> RemoteResult:
        """Read a started command's stdout and stderr until its exit status, and its result.

        **The exit status is the end of the command**, for ``run`` and the streaming run alike. Reading
        to the end of the output instead waits for every process the command started: a restore once sat
        27 minutes on a database already open, because the instance RMAN restarted had inherited RMAN's
        own descriptor on the session's stdout, and the step then read an exit code that had been there
        all along. After the status, what still comes is read for ``output_after_exit_seconds`` - sshd
        may send the status before the last of the output - and no longer than the channel's EOF, which
        an ordinary command sends at once. The deadline is the command's whole run, not a gap between
        two reads.
        """
        deadline = started + timeout if timeout else None
        out, err = bytearray(), bytearray()
        echoed = 0  # how much of `out` has been handed on, up to its last complete line

        def take() -> bool:
            nonlocal echoed
            moved = False
            while channel.recv_ready():
                chunk = channel.recv(_CHANNEL_CHUNK)
                if not chunk:
                    break
                out.extend(chunk)
                moved = True
            while channel.recv_stderr_ready():
                chunk = channel.recv_stderr(_CHANNEL_CHUNK)
                if not chunk:
                    break
                err.extend(chunk)
                moved = True
            end = out.rfind(b"\n") + 1
            if on_output is not None and end > echoed:
                for line in bytes(out[echoed:end]).decode("utf-8", "replace").splitlines(keepends=True):
                    on_output(line)
                echoed = end
            return moved

        def drained() -> bool:
            return bool(channel.eof_received) and not channel.recv_ready() and not channel.recv_stderr_ready()

        try:
            timed_out = False
            while not channel.exit_status_ready():
                moved = take()
                if deadline is not None and time.monotonic() >= deadline:
                    timed_out = True
                    break
                if not moved:
                    time.sleep(_CHANNEL_POLL_SECONDS)
            if not timed_out:
                # A command that ends before the first poll leaves everything here - handed on too,
                # or a quick run shows nothing at all (a 0.04 s RESTORE on the labs).
                settle = time.monotonic() + self.access.output_after_exit_seconds
                while True:
                    moved = take()
                    if drained() or time.monotonic() >= settle:
                        break
                    if not moved:
                        time.sleep(_CHANNEL_POLL_SECONDS)
            if on_output is not None and echoed < len(out):
                on_output(bytes(out[echoed:]).decode("utf-8", "replace"))
            exit_code = None if timed_out else channel.recv_exit_status()
            # Closed here, held or not: a borrowed session must not keep a channel some process still holds.
            channel.close()
        except Exception as exc:  # noqa: BLE001 - channel/transport failures mid-command.
            raise RemoteExecError(
                f"SSH command execution error on {self.access.host}:{self.access.port}: {exc}",
                method=self.access.method, host=self.access.host, command=text,
                duration_seconds=round(time.monotonic() - started, 3)) from exc
        stdout, stderr = bytes(out).decode("utf-8", "replace"), bytes(err).decode("utf-8", "replace")
        if exit_code == NO_EXIT_STATUS:
            stderr = f"{stderr.rstrip()}\n{NO_EXIT_STATUS_SAID}".lstrip()
        if timed_out:
            raise RemoteCommandTimeoutError(
                f"SSH command timed out after {timeout} seconds on {self.access.host}:{self.access.port}.",
                method=self.access.method, host=self.access.host, command=text, stdout=stdout, stderr=stderr,
                duration_seconds=round(time.monotonic() - started, 3))
        return self._result(text, exit_code, stdout, stderr, started)

    def run_script(
        self,
        script: str | Path,
        *,
        shell: str | None = None,
        timeout_seconds: int | None = None,
        env: dict[str, str] | None = None,
        check: bool = False,
        stdin: str | bytes | None = None,
    ) -> RemoteResult:
        target_shell = (shell or self.access.shell or SHELL_BASH).lower()
        text, stdin = self._script_parts(script, shell=target_shell, env=env, stdin=stdin)
        if target_shell == SHELL_CMD:
            return self.run(_script_to_command(text, shell=SHELL_CMD)[0], timeout_seconds=timeout_seconds,
                            check=check, stdin=stdin)
        name, path = self._place_script(text, shell=target_shell)
        try:
            return self.run(script_file_command(path, shell=target_shell, stdin_open=stdin is not None),
                            timeout_seconds=timeout_seconds, check=check, stdin=stdin)
        finally:
            try:
                self.sftp().remove(name)
            except Exception:  # noqa: BLE001 - the trap removed it already; nothing to report.
                pass

    def run_script_through(self, script: str, command: Any, *, first_on_stdin: str = "", timeout_seconds: int | None = None,
                           env: dict[str, str] | None = None) -> RemoteResult:
        """A bash script as the file ``command(path)`` runs - ``sudo ... bash <path>`` (:mod:`dbabrain.common.run_as`).

        ``first_on_stdin`` stands before everything the script reads there: what ``sudo`` asks for."""
        text, stdin = self._script_parts(script, shell=SHELL_BASH, env=env, stdin=None)
        name, path = self._place_script(text, shell=SHELL_BASH)
        try:
            return self.run(f"trap {shlex.quote('rm -f ' + shlex.quote(path))} EXIT; {command(path)}",
                            timeout_seconds=timeout_seconds, stdin=first_on_stdin + str(stdin or ""))
        finally:
            try:
                self.sftp().remove(name)
            except Exception:  # noqa: BLE001 - the trap removed it already; nothing to report.
                pass

    def _place_script(self, text: str, *, shell: str) -> tuple[str, str]:
        """Write the script into the login's home: ``(name for SFTP, path for the command line)``.

        A POSIX file is created exclusively and made private **before** a byte is written - the
        env prelude can hold a passphrase. A Windows OpenSSH server keeps the home folder's ACL.
        """
        name = script_file_name(shell)
        try:
            sftp = self.sftp()
            windows = shell == SHELL_POWERSHELL
            with sftp.open(name, "w" if windows else "wx") as handle:
                if not windows:
                    sftp.chmod(name, 0o600)
                handle.write(script_file_bytes(text, shell=shell))
            placed = sftp.normalize(name)
        except Exception as exc:  # noqa: BLE001 - reported as the session's own error.
            raise RemoteExecError(
                f"Could not place the script on {self.access.host}: {exc}",
                method=self.access.method, host=self.access.host) from exc
        return name, windows_path(placed) if windows else placed

    def run_sudo(
        self,
        command: str,
        *,
        sudo_password: str | None = None,
        timeout_seconds: int | None = None,
        check: bool = False,
    ) -> RemoteResult:
        """Run a shell command as root via ``sudo -S`` — the password goes over stdin,
        never onto the remote argv where ``ps`` would show it."""
        wrapped = f"sudo -S -p '' sh -c {shlex.quote(str(command))}"
        stdin = f"{sudo_password}\n" if sudo_password else None
        return self.run(wrapped, timeout_seconds=timeout_seconds, stdin=stdin, check=check)

    def open_stream(self, command: str, *, timeout_seconds: float | None = None):
        """Start ``command`` and hand back its ``(stdin, stdout, stderr)`` - for a caller that pipes
        bytes itself: a tar stream read from one host and written into another (``backup_copy``,
        ``ssh_relay``). The caller reads, writes and waits for the exit status; the connection
        stays this session's, and closes with it.

        Those callers used to open their own paramiko clients - an executor of their own beside
        this one. This is the one door (since 0.25.0: one way to run anything on a host).
        """
        return self._connect().exec_command(command, timeout=timeout_seconds)

    # -- files (SFTP) --------------------------------------------------- #
    def sftp(self):
        """The lazily-opened SFTP client for this session."""
        if self._sftp is None:
            self._sftp = self._connect().open_sftp()
        return self._sftp

    def exists(self, path: str) -> bool:
        try:
            self.sftp().stat(_posix(path))
            return True
        except FileNotFoundError:
            return False

    def mkdirs(self, path: str) -> None:
        """``mkdir -p`` over SFTP: create every missing component of ``path``."""
        sftp = self.sftp()
        current = ""
        for part in PurePosixPath(_posix(path)).parts:
            current = str(PurePosixPath(current) / part) if current else part
            if current == "/":
                continue
            try:
                sftp.stat(current)
            except FileNotFoundError:
                try:
                    sftp.mkdir(current)
                except OSError as exc:
                    raise RemoteExecError(
                        f"Cannot create {current} on {self.access.host} as {self.access.username}: {exc}. "
                        f"Create the base directory once with sudo and chown it to {self.access.username}.",
                        method=self.access.method,
                        host=self.access.host,
                    ) from exc

    def write_text(self, path: str, content: str, *, mode: int | None = None) -> None:
        posix = _posix(path)
        parent = posix.rsplit("/", 1)[0]
        if parent:
            self.mkdirs(parent)
        with self.sftp().open(posix, "w") as handle:
            # The mode first: a lab's `.env` holds its password, and was the umask's to read until it was written.
            if mode is not None:
                self.sftp().chmod(posix, mode)
            handle.write(str(content).encode("utf-8"))

    def put(self, local_path: str | Path, remote_path: str) -> None:
        posix = _posix(remote_path)
        parent = posix.rsplit("/", 1)[0]
        if parent:
            self.mkdirs(parent)
        self.sftp().put(str(local_path), posix)

    def get(self, remote_path: str, local_path: str | Path) -> None:
        self.sftp().get(_posix(remote_path), str(local_path))


#: The two WinRM backends, as an answer names them (``backend``). Which one runs is decided by the
#: install - ``pypsrp`` when the ``[winrm]`` extra is there - so the way to pin it is to install it.
WINRM_BACKEND_PYPSRP = "pypsrp"
WINRM_BACKEND_POWERSHELL = "powershell"

#: What a Windows host says when `Invoke-Command` cannot authenticate at all. The local-PowerShell
#: fallback hands these back verbatim as a CLIXML blob, which reads as a problem with the host.
_WINRM_AUTH_MARKERS = ("0x8009030e", "specified logon session does not exist",
                       "Access is denied", "cannot process the request")


def _name_the_missing_backend(result: RemoteResult, *, host: str) -> RemoteResult:
    """Say that this ran without ``pypsrp`` when the fallback could not authenticate.

    The fallback is not equivalent to the pypsrp backend, and until 2026-09-05 nothing said so.
    An install without the ``[winrm]`` extra drives `Invoke-Command` through a local PowerShell,
    and against a WORKGROUP host that fails with `0x8009030e ... A specified logon session does
    not exist` — wording that sends the reader to the host, its credentials and its TrustedHosts
    list, none of which is wrong. Measured that day on one estate: the same command, the same
    credential and the same host answered `exit 0` the moment `pypsrp` was installed, while
    the backup of that instance had been failing for two days and its OS metrics had been
    recording `WARNING: Command exited with code 1` every cycle without anyone reading them as a
    broken transport.

    Only on failure, and only for the markers above: a fallback that works is not worth a word.
    """
    if result.exit_code == 0:
        return result
    haystack = f"{result.stderr or ''}\n{result.stdout or ''}".lower()
    if not any(marker.lower() in haystack for marker in _WINRM_AUTH_MARKERS):
        return result
    # Through `packaging`, never spelled out: a hint naming a distribution that is not the installed
    # one sends the reader to a package that is not there. A guard test enforces this.
    from dbabrain.lib.packaging import install_hint

    hint = (f"\n[dbabrain] WinRM to {host} ran through the local-PowerShell fallback because "
            "`pypsrp` is not installed, and that backend could not authenticate. Install the "
            f"WinRM extra (`{install_hint('winrm')}`) and try again before treating this as a "
            "problem with the host.")
    return replace(result, stderr=(result.stderr or "") + hint)



#: The PowerShell side of :meth:`WinrmSession.put_stream`: each pipeline object is base64 bytes, appended
#: to the file as it arrives and counted (bytes, SHA256) by .NET; the end block answers the count. The
#: begin block lifts the remoting deserializer's input cap exactly as pypsrp's own copy.ps1 does - without
#: it a long stream is refused part way - and only warns where a host has no such field.
_STREAM_WRITE_SCRIPT = r"""param([string]$Path)
begin {
    $ErrorActionPreference = 'Stop'
    $flags = [System.Reflection.BindingFlags]'NonPublic, Instance'
    try {
        $o = $Host.GetType().GetProperty('ExternalHost', $flags).GetValue($Host, $null)
        $o = $o.GetType().GetField('_transportManager', $flags).GetValue($o)
        $o = $o.GetType().GetProperty('Fragmentor', $flags).GetValue($o, $null)
        $o = $o.GetType().GetProperty('DeserializationContext', $flags).GetValue($o, $null)
        $o.GetType().GetProperty('MaximumAllowedMemory', $flags).SetValue($o, $null, $null)
    } catch { Write-Warning ('MaximumAllowedMemory left as it is: ' + $_.Exception.Message) }
    $dir = [System.IO.Path]::GetDirectoryName($Path)
    if ($dir -and -not [System.IO.Directory]::Exists($dir)) { [void][System.IO.Directory]::CreateDirectory($dir) }
    $fd = [System.IO.File]::Create($Path)
    $algo = [System.Security.Cryptography.SHA256]::Create()
    $total = [long]0
}
process {
    $bytes = [System.Convert]::FromBase64String([string]$_)
    [void]$algo.TransformBlock($bytes, 0, $bytes.Length, $bytes, 0)
    $fd.Write($bytes, 0, $bytes.Length)
    $total += $bytes.Length
}
end {
    $fd.Close()
    [void]$algo.TransformFinalBlock((New-Object byte[] 0), 0, 0)
    'WROTE ' + $total + ' ' + [System.BitConverter]::ToString($algo.Hash).Replace('-', '').ToLowerInvariant()
}
"""


class WinrmSession(RemoteSession):
    """PowerShell remoting to a Windows host.

    Two backends, picked at run time: ``pypsrp`` when it is installed (works from Linux
    too), otherwise a local ``powershell -Command Invoke-Command`` wrapper, which needs a
    PowerShell on this host. There is no persistent connection to hold, so each call opens
    its own — ``close()`` is a no-op and the session is safe to keep around.
    """

    def run(
        self,
        command: str | Sequence[str],
        *,
        timeout_seconds: int | None = None,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        stdin: str | bytes | None = None,
        check: bool = False,
        on_output: Any = None,
    ) -> RemoteResult:
        text = _join_command(command, cwd=None)
        if cwd:
            text = f"Set-Location {quote_powershell(cwd)}; {text}"
        if self.access.shell == SHELL_CMD:
            text = f"& cmd.exe /c {quote_powershell(text)}"
        result = self.run_script(text, shell=SHELL_POWERSHELL, timeout_seconds=timeout_seconds, env=env, check=check)
        if on_output is not None:
            # WinRM answers whole: the lines are handed on when the command ends.
            for line in (result.stdout or "").splitlines(keepends=True):
                on_output(line)
        return result

    def run_script(
        self,
        script: str | Path,
        *,
        shell: str | None = None,
        timeout_seconds: int | None = None,
        env: dict[str, str] | None = None,
        check: bool = False,
        stdin: str | bytes | None = None,
    ) -> RemoteResult:
        if stdin is not None:
            # A PowerShell remoting pipeline has no stdin to hand a script; refused rather than
            # dropped, so a secret meant for stdin is never quietly lost - nor moved into the text.
            raise RemoteExecError("a script's stdin is offered over SSH and locally, not over WinRM",
                                  method=self.access.method, host=self.access.host)
        # WinRM is PowerShell remoting; a bash script cannot run over it.
        text = self._script_text(script, shell=SHELL_POWERSHELL, env=env)
        # Unbounded when the caller set no deadline, as over SSH and locally. This fell back to the
        # connect timeout, so every WinRM caller that passed none - a patch, a host operation - was
        # cut at 30 s, and `sqlcmd_run` carried its own "very large number" to get round it. The
        # connect timeout still bounds each HTTP round trip (`_run_via_pypsrp`).
        timeout = self._timeout(timeout_seconds)
        try:
            from pypsrp.client import Client  # type: ignore[import-not-found]
        except ImportError:
            result = self._run_via_local_powershell(text, timeout)
            result = _name_the_missing_backend(result, host=self.access.host)
            result = replace(result, backend=WINRM_BACKEND_POWERSHELL)
        else:
            result = replace(self._run_via_pypsrp(Client, text, timeout), backend=WINRM_BACKEND_PYPSRP)
        return result.check() if check else result

    # ------------------------------------------------------------------ #
    def _run_via_pypsrp(self, client_cls, script_text: str, timeout: int | None) -> RemoteResult:
        access = self.access
        # Basic auth over plain HTTP cannot negotiate message encryption; anything else can.
        encryption = "never" if (access.winrm_auth.lower() == "basic" and not access.ssl) else "auto"
        # One HTTP round trip: the connect timeout, and never longer than the command may run.
        connect = int(access.timeout_seconds or DEFAULT_SESSION_TIMEOUT_SECONDS)
        round_trip = min(connect, timeout) if timeout else connect
        started = time.monotonic()
        outcome: dict[str, Any] = {}

        def _execute() -> None:
            try:
                client = self._pypsrp_client(client_cls, encryption=encryption, connection_timeout=round_trip)
                outcome["result"] = client.execute_ps(script_text)
            except BaseException as exc:  # noqa: BLE001 - carried across the thread, re-raised below.
                outcome["error"] = exc

        # `timeout` has to be enforced here, by wall clock. None of pypsrp's timeouts bound how
        # long a *command* may run: `connection_timeout`/`read_timeout` bound one HTTP round trip
        # and `operation_timeout` bounds one WSMan Receive, so `execute_ps` simply polls in a loop
        # for as long as the remote script keeps running. A metric declaring `timeout: 60` was
        # measured holding the collector for 490 seconds against an unresponsive host, and because
        # the pass is one queue that stalled every other server's metrics behind it — including the
        # lock metrics that should have raised CRITICAL. The subprocess fallback below never had
        # this hole (`subprocess.run(timeout=...)` bounds it), so only the pypsrp path needs the guard.
        #
        # The thread is a daemon and is abandoned rather than joined on timeout: pypsrp offers no
        # cancel, and waiting for it would reintroduce exactly the stall being fixed. It dies with
        # the process, and cannot hold up interpreter exit.
        worker = threading.Thread(target=_execute, name=f"winrm-{access.host}", daemon=True)
        worker.start()
        worker.join(timeout)
        if worker.is_alive():
            raise RemoteCommandTimeoutError(
                f"WinRM command timed out after {timeout} seconds on {access.host}.",
                method=access.method,
                host=access.host,
                duration_seconds=round(time.monotonic() - started, 3),
            )
        error = outcome.get("error")
        if error is not None:
            raise RemoteExecError(
                f"WinRM execution failed on {access.host}:{access.port}: {error}",
                method=access.method,
                host=access.host,
                duration_seconds=round(time.monotonic() - started, 3),
            ) from error
        stdout, stderr, exit_code = outcome["result"]
        return self._result("<powershell script>", int(exit_code or 0),
                            as_text(stdout), _ps_streams_text(stderr), started)

    def _run_via_local_powershell(self, script_text: str, timeout: int | None) -> RemoteResult:
        """Fallback: drive ``Invoke-Command`` from a PowerShell on this host.

        The credential and the script both travel through environment variables rather than
        the command line, so neither the password nor the script body is visible in the
        process table on this host.
        """
        access = self.access
        # No username and no password is the current identity - the node's own Windows login,
        # which is how a restore reached a Windows target with no host password stored.
        integrated = not access.username and not access.password
        wrapper = (_INVOKE_COMMAND_AS_CURRENT_USER if integrated else _INVOKE_COMMAND_WRAPPER).format(
            username=quote_powershell(self._winrm_username()),
            host=quote_powershell(access.host),
            port=access.port,
            auth=quote_powershell(_powershell_auth(access.winrm_auth)),
            use_ssl="$true" if access.ssl else "$false",
            check_certificate="$true" if access.cert_validation else "$false",
        )
        env = os.environ.copy()
        env["DBABRAIN_WINRM_PASSWORD"] = access.password
        env["DBABRAIN_WINRM_SCRIPT_B64"] = encode_powershell_command(script_text)
        started = time.monotonic()
        try:
            completed = subprocess.run(
                [
                    powershell_executable(),
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-EncodedCommand",
                    encode_powershell_command(wrapper),
                ],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                env=env,
            )
        except subprocess.TimeoutExpired as exc:
            raise RemoteCommandTimeoutError(
                f"WinRM command timed out after {timeout} seconds on {access.host}.",
                method=access.method,
                host=access.host,
                stdout=as_text(exc.stdout),
                stderr=as_text(exc.stderr),
                duration_seconds=round(time.monotonic() - started, 3),
            ) from exc
        except FileNotFoundError as exc:
            raise RemoteExecError(
                f"WinRM needs either pypsrp or a local PowerShell. {POWERSHELL_NOT_FOUND_HINT}",
                method=access.method,
                host=access.host,
            ) from exc
        return self._result(
            "Invoke-Command", completed.returncode, completed.stdout or "", completed.stderr or "", started
        )

    def _pypsrp_client(self, client_cls, *, encryption: str | None = None, connection_timeout: int | None = None):
        access = self.access
        if encryption is None:
            encryption = "never" if (access.winrm_auth.lower() == "basic" and not access.ssl) else "auto"
        return client_cls(
            access.host,
            username=self._winrm_username() or None,
            password=access.password or None,
            ssl=access.ssl,
            port=access.port,
            auth=access.winrm_auth,
            encryption=encryption,
            connection_timeout=connection_timeout or int(access.timeout_seconds or DEFAULT_SESSION_TIMEOUT_SECONDS),
            cert_validation=access.cert_validation,
        )

    # -- files (over WinRM: no SFTP) -------------------------------------- #
    # `send-file` / `fetch-file` to a host reached by WinRM died with "'WinrmSession' object has
    # no attribute 'sftp'" (an image build sent to a Windows build host): every file path here was SFTP.
    # pypsrp copies a file over the remoting channel itself - base64 in chunks, so slow for a large file, and
    # a host with OpenSSH is still the faster way - and the local-PowerShell fallback has no such call, so a
    # host without pypsrp here is refused by name.
    def sftp(self):
        raise RemoteExecError(
            f"{self.access.host} is reached by WinRM, which has no SFTP: this file operation needs an "
            "ssh access (Windows OpenSSH), or send-file / fetch-file, which copy over WinRM.",
            method=self.access.method, host=self.access.host)

    def _file_client(self):
        try:
            from pypsrp.client import Client  # type: ignore[import-not-found]
        except ImportError as exc:
            from dbabrain.lib.packaging import install_hint

            raise RemoteExecError(
                f"copying a file to or from {self.access.host} over WinRM needs pypsrp "
                f"(`{install_hint('winrm')}`); the local-PowerShell fallback cannot copy files.",
                method=self.access.method, host=self.access.host) from exc
        return self._pypsrp_client(Client)

    def put(self, local_path: str | Path, remote_path: str) -> None:
        try:
            self._file_client().copy(str(local_path), str(remote_path))
        except RemoteExecError:
            raise
        except Exception as exc:  # noqa: BLE001 - pypsrp's own errors, named with the host
            raise RemoteExecError(f"WinRM copy to {self.access.host}:{remote_path} failed: {exc}",
                                  method=self.access.method, host=self.access.host) from exc

    def get(self, remote_path: str, local_path: str | Path) -> None:
        try:
            self._file_client().fetch(str(remote_path), str(local_path))
        except RemoteExecError:
            raise
        except Exception as exc:  # noqa: BLE001 - pypsrp's own errors, named with the host
            raise RemoteExecError(f"WinRM fetch of {self.access.host}:{remote_path} failed: {exc}",
                                  method=self.access.method, host=self.access.host) from exc

    def put_stream(self, remote_path: str, chunks: Iterable[bytes]) -> tuple[int, str]:
        """Write the bytes ``chunks`` yields into ``remote_path`` on the host; ``(bytes, sha256)`` as the
        host's .NET counted them while writing.

        A restore's plaintext is decrypted in this process from the repository's ``.age`` and must
        reach a Windows target reached only by WinRM without ever being a file here (R54: no plain
        copy anywhere but on the target). :meth:`put` takes a local file - pypsrp's ``Client.copy``
        reads one - so the bytes go over the same remoting pipeline it uses (base64 objects into a
        PowerShell ``process`` block), fed from the iterator instead. The file is written straight at
        ``remote_path`` (a caller's partial name), never in the host's %TEMP% as ``copy.ps1`` does.
        The count is the writer's own; a caller proving what landed reads it back with
        :meth:`file_facts`.
        """
        try:
            from pypsrp.powershell import PowerShell, RunspacePool  # type: ignore[import-not-found]
        except ImportError:
            self._file_client()  # raises the install hint, by name
            raise
        client = self._file_client()
        wsman = client.wsman

        def objects(block: int) -> Iterator[list[str]]:
            pending = bytearray()
            for chunk in chunks:
                pending += chunk
                while len(pending) >= block:
                    yield [base64.b64encode(bytes(pending[:block])).decode("ascii")]
                    del pending[:block]
            if pending:
                yield [base64.b64encode(bytes(pending)).decode("ascii")]

        try:
            with RunspacePool(wsman) as pool:
                # The bytes of one object: what fits a WSMan envelope once base64 and PSRP's headers are
                # added - pypsrp's own sizing for copy(), and like it read once the pool is open: opening
                # raises the envelope from 150 KB to the 500 KB a host of PowerShell 3+ takes. Read before,
                # every object went at the small size: 3.3 MB/s where 4.3 was there.
                block = max(1024, int((wsman.max_payload_size - 82) / 4 * 3))
                shell = PowerShell(pool)
                shell.add_script(_STREAM_WRITE_SCRIPT).add_argument(remote_path)
                output = shell.invoke(input=objects(block))
                if shell.had_errors:
                    said = "; ".join(str(item) for item in shell.streams.error) or "no error text"
                    raise RemoteExecError(f"writing {remote_path} on {self.access.host} failed: {said}",
                                          method=self.access.method, host=self.access.host)
        except RemoteExecError:
            raise
        except Exception as exc:  # noqa: BLE001 - pypsrp's own errors and the iterator's, named with the host
            raise RemoteExecError(f"writing {remote_path} on {self.access.host} over WinRM failed: "
                                  f"{type(exc).__name__}: {exc}",
                                  method=self.access.method, host=self.access.host) from exc
        for line in reversed([str(item) for item in (output or [])]):
            parts = line.split()
            if parts[:1] == ["WROTE"] and len(parts) == 3:
                return int(parts[1]), parts[2].lower()
        raise RemoteExecError(f"writing {remote_path} on {self.access.host}: no count came back ({output!r})",
                              method=self.access.method, host=self.access.host)

    def file_facts(self, path: str) -> tuple[int, str] | None:
        """``(bytes, sha256)`` of a file on the host, or None when it is not there.

        Hashed by .NET over a read stream, not ``Get-FileHash`` (PowerShell 4+): a Windows Server
        2008 R2 host has PowerShell 2.0, as ``file-checksum`` and ``delete-verified-files`` found."""
        literal = quote_powershell(path)
        result = self.run(
            f"if (Test-Path -LiteralPath {literal} -PathType Leaf) {{ "
            f"$s = [System.IO.File]::OpenRead({literal}); "
            f"try {{ $h = [System.BitConverter]::ToString("
            f"[System.Security.Cryptography.SHA256]::Create().ComputeHash($s)).Replace('-', ''); "
            f"\"FACTS $($s.Length) $h\" }} finally {{ $s.Close() }} }} else {{ 'ABSENT' }}", check=True)
        for line in (result.stdout or "").splitlines():
            parts = line.split()
            if parts[:1] == ["FACTS"] and len(parts) == 3:
                return int(parts[1]), parts[2].lower()
            if parts[:1] == ["ABSENT"]:
                return None
        raise RemoteExecError(f"could not read {path} on {self.access.host}: {result.stdout!r}",
                              method=self.access.method, host=self.access.host)

    def mkdirs(self, path: str) -> None:
        self.run(f"New-Item -ItemType Directory -Force -Path {quote_powershell(path)} | Out-Null", check=True)

    def staging_files(self) -> "WinrmFiles":
        """The SFTP calls a restore's staging makes, over this session - see :class:`WinrmFiles`."""
        return WinrmFiles(self)

    def move_onto(self, staged: str, destination: str) -> None:
        self.run(f"Move-Item -Force -LiteralPath {quote_powershell(staged)} -Destination {quote_powershell(destination)}",
                 check=True)

    def remove(self, path: str) -> None:
        self.run(f"Remove-Item -Force -LiteralPath {quote_powershell(path)} -ErrorAction SilentlyContinue")

    def _winrm_username(self) -> str:
        """Qualify a bare username with the host, so a local account authenticates as
        ``HOST\\user`` instead of being resolved against this machine's domain."""
        username = self.access.username
        if not username or "\\" in username or "@" in username:
            return username
        return f"{self.access.host}\\{username}"


class WinrmFiles:
    """The few SFTP calls a restore's staging makes, answered over WinRM.

    A restore onto a Windows host reached by WinRM alone (ports 445 and 5985, no 22) stages its files the way an SSH
    host's are staged - the folder walked, made, marked and proven writable, each staged file given its backup's time -
    and ``backup_copy`` asks for all of it in SFTP's words. These are those words, each one PowerShell command on the
    host: ``listdir_attr``, ``stat``, ``mkdir``, ``open(path, "w")`` for a small file (the marker, the write probe),
    ``remove``, ``utime`` - and :meth:`utime_many`, which SFTP does not have. Bulk bytes never go this way - a restore's
    plaintext is streamed by :meth:`WinrmSession.put_stream`. A path is SFTP's form of a drive path (``/C:/x``) or the
    drive path itself; a missing one raises ``FileNotFoundError`` (ENOENT), as paramiko does.
    """

    def __init__(self, session: "WinrmSession") -> None:
        self._session = session

    @staticmethod
    def native(path: str) -> str:
        text = str(path or "")
        if re.match(r"^/[A-Za-z]:[\\/]", text):
            text = text[1:]
        return text.replace("/", "\\")

    def _ask(self, script: str, path: str) -> list[str]:
        result = self._session.run(script)
        lines = [line.rstrip("\r") for line in (result.stdout or "").splitlines() if line.strip()]
        if "MISSING" in lines:
            import errno as _errno

            raise FileNotFoundError(_errno.ENOENT, "No such file", path)
        if result.exit_code != 0:
            raise OSError(f"{path} on {self._session.access.host}: "
                          f"{(result.stderr or result.stdout or '').strip()[:400] or f'exit {result.exit_code}'}")
        return lines

    #: One entry per line: kind, bytes, modified (epoch seconds, UTC), name - tab-separated.
    _ENTRY = ("'ENTRY' + [char]9 + $(if ($_.PSIsContainer) {{ 'D' }} else {{ 'F' }}) + [char]9 + "
              "$(if ($_.PSIsContainer) {{ 0 }} else {{ $_.Length }}) + [char]9 + "
              "[long](($_.LastWriteTimeUtc - (New-Object DateTime 1970,1,1,0,0,0,([DateTimeKind]::Utc))).TotalSeconds) + "
              "[char]9 + $_.Name")

    @staticmethod
    def _entries(lines: list[str]) -> list[Any]:
        from types import SimpleNamespace

        out = []
        for line in lines:
            parts = line.split("\t", 4)
            if len(parts) != 5 or parts[0] != "ENTRY":
                continue
            mode = (0o040755 if parts[1] == "D" else 0o100644)
            out.append(SimpleNamespace(filename=parts[4], st_mode=mode, st_size=int(parts[2] or 0),
                                       st_mtime=int(parts[3] or 0)))
        return out

    def listdir_attr(self, path: str) -> list[Any]:
        literal = quote_powershell(self.native(path))
        return self._entries(self._ask(
            f"if (-not (Test-Path -LiteralPath {literal} -PathType Container)) {{ 'MISSING' }} else {{ "
            f"Get-ChildItem -LiteralPath {literal} -Force | ForEach-Object {{ {self._ENTRY.format()} }} }}", path))

    def stat(self, path: str) -> Any:
        literal = quote_powershell(self.native(path))
        found = self._entries(self._ask(
            f"if (-not (Test-Path -LiteralPath {literal})) {{ 'MISSING' }} else {{ "
            f"Get-Item -LiteralPath {literal} -Force | ForEach-Object {{ {self._ENTRY.format()} }} }}", path))
        if not found:
            raise OSError(f"{path} on {self._session.access.host}: no answer")
        return found[0]

    def mkdir(self, path: str) -> None:
        self._ask(f"[void][System.IO.Directory]::CreateDirectory({quote_powershell(self.native(path))})", path)

    def remove(self, path: str) -> None:
        literal = quote_powershell(self.native(path))
        self._ask(f"if (-not (Test-Path -LiteralPath {literal} -PathType Leaf)) {{ 'MISSING' }} else {{ "
                  f"Remove-Item -LiteralPath {literal} -Force -ErrorAction Stop }}", path)

    def utime(self, path: str, times: tuple[int, int]) -> None:
        literal = quote_powershell(self.native(path))
        self._ask(f"if (-not (Test-Path -LiteralPath {literal} -PathType Leaf)) {{ 'MISSING' }} else {{ "
                  f"(Get-Item -LiteralPath {literal} -Force).LastWriteTimeUtc = "
                  f"(New-Object DateTime 1970,1,1,0,0,0,([DateTimeKind]::Utc)).AddSeconds({int(times[1])}) }}", path)

    #: Files per command of :meth:`utime_many`: their paths stay far inside the 32 KB an environment variable
    #: holds, which is how the local-PowerShell way of ``run`` hands a script over.
    TIMED_PER_COMMAND = 50

    def utime_many(self, times: Sequence[tuple[str, int]]) -> dict[str, str]:
        """Each ``(path, epoch seconds)`` given its time; ``{path: reason}`` of those that were not.

        A command over WinRM opens a session of its own, so one command a file made a chain of 1,104 logs
        wait minutes after its last byte had landed."""
        refused: dict[str, str] = {}
        for at in range(0, len(times), self.TIMED_PER_COMMAND):
            some = times[at:at + self.TIMED_PER_COMMAND]
            asked = ", ".join(quote_powershell(f"{int(when)}|{self.native(path)}") for path, when in some)
            lines = self._ask(
                "$from = New-Object DateTime 1970,1,1,0,0,0,([DateTimeKind]::Utc); $n = 0; "
                f"foreach ($one in @({asked})) {{ $when, $path = $one -split '\\|', 2; try {{ "
                "if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw 'No such file' }; "
                "(Get-Item -LiteralPath $path -Force).LastWriteTimeUtc = $from.AddSeconds([long]$when); "
                "'TIMED' + [char]9 + $n } catch { 'NOT' + [char]9 + $n + [char]9 + $_.Exception.Message }; $n++ }",
                some[0][0])
            said = {parts[1]: parts for parts in (line.split("\t", 2) for line in lines) if len(parts) > 1}
            for number, (path, _when) in enumerate(some):
                answer = said.get(str(number), ["", "", "the host said nothing about it"])
                if answer[0] != "TIMED":
                    refused[path] = answer[-1]
        return refused

    def open(self, path: str, mode: str = "r") -> "_WinrmSmallFile":
        if mode not in ("w", "wb"):
            raise OSError(f"{path}: over WinRM a staging file is only written whole (mode 'w'), not {mode!r}.")
        return _WinrmSmallFile(self, path)

    def write_whole(self, path: str, data: bytes) -> None:
        encoded = base64.b64encode(data).decode("ascii")
        self._ask(f"[System.IO.File]::WriteAllBytes({quote_powershell(self.native(path))}, "
                  f"[System.Convert]::FromBase64String('{encoded}'))", path)


class _WinrmSmallFile:
    """A marker or a probe: collected here, written whole when it is closed."""

    def __init__(self, files: WinrmFiles, path: str) -> None:
        self._files, self._path, self._data = files, path, bytearray()

    def write(self, data: str | bytes) -> None:
        self._data += data.encode("utf-8") if isinstance(data, str) else bytes(data)

    def close(self) -> None:
        self._files.write_whole(self._path, bytes(self._data))

    def __enter__(self) -> "_WinrmSmallFile":
        return self

    def __exit__(self, kind, *_rest) -> None:
        if kind is None:
            self.close()


# Kept as a module constant so the remoting shape is readable in one place.
_INVOKE_COMMAND_WRAPPER = """
$ErrorActionPreference = 'Stop'
$password = ConvertTo-SecureString $env:DBABRAIN_WINRM_PASSWORD -AsPlainText -Force
$credential = [System.Management.Automation.PSCredential]::new({username}, $password)
$scriptText = [System.Text.Encoding]::Unicode.GetString([System.Convert]::FromBase64String($env:DBABRAIN_WINRM_SCRIPT_B64))
$scriptBlock = [ScriptBlock]::Create($scriptText)
$params = @{{
    ComputerName = {host}
    Port = {port}
    Credential = $credential
    Authentication = {auth}
}}
if ({use_ssl}) {{
    $params.UseSSL = $true
    if (-not {check_certificate}) {{
        $params.SessionOption = New-PSSessionOption -SkipCACheck -SkipCNCheck -SkipRevocationCheck
    }}
}}
Invoke-Command @params -ScriptBlock $scriptBlock
"""

#: The same, as the identity this process runs under: no ``-Credential`` at all.
_INVOKE_COMMAND_AS_CURRENT_USER = """
$ErrorActionPreference = 'Stop'
$scriptText = [System.Text.Encoding]::Unicode.GetString([System.Convert]::FromBase64String($env:DBABRAIN_WINRM_SCRIPT_B64))
$scriptBlock = [ScriptBlock]::Create($scriptText)
$params = @{{
    ComputerName = {host}
    Port = {port}
}}
if ({use_ssl}) {{
    $params.UseSSL = $true
    if (-not {check_certificate}) {{
        $params.SessionOption = New-PSSessionOption -SkipCACheck -SkipCNCheck -SkipRevocationCheck
    }}
}}
Invoke-Command @params -ScriptBlock $scriptBlock
"""


# `build_invoke_command_script` / `build_invoke_command_argv` are `dbabrain.lib.powershell`
# since 2026-08-15: building the script is not an execution, and `backup_restore` was
# importing this whole transport to get one. Re-exported at the top of this file.


def _powershell_auth(auth: str) -> str:
    normalized = str(auth or "").strip().lower()
    if normalized in {"basic", "credssp", "digest", "kerberos", "negotiate"}:
        return normalized.capitalize()
    return "Default"


def _classify_ssh_error(exc: SshError, access: RemoteAccess, duration: float) -> RemoteExecError:
    """Re-raise a ``common.ssh`` connect failure as the matching ``remote_exec`` error.

    ``open_ssh_client`` already made the auth-vs-unreachable call from the paramiko
    exception type; this only carries that verdict — and the transport context — across
    the module boundary.
    """
    kwargs: dict[str, Any] = {"method": access.method, "host": access.host, "duration_seconds": duration}
    if isinstance(exc, SshAuthError):
        return RemoteAuthError(f"{exc} (auth_type={access.auth_type}).", **kwargs)
    if isinstance(exc, SshTimeoutError):
        return RemoteTimeoutError(str(exc), **kwargs)
    if isinstance(exc, SshConnectError):
        return RemoteConnectError(str(exc), **kwargs)
    return RemoteExecError(str(exc), **kwargs)


def _posix(path: str | Path) -> str:
    return str(path).replace("\\", "/")


# `_text` is `dbabrain.lib.coerce.as_text` since 2026-08-16 — the same five lines were here
# and in the other of `common`/`metrics`.


def _ps_streams_text(value: Any) -> str:
    """The error text out of what ``pypsrp.execute_ps`` returns as its second value.

    That value is a ``PSDataStreams`` object, not a string. Passing it through :func:`_text` gave
    ``<pypsrp.powershell.PSDataStreams object at 0x...>`` — so every failing PowerShell script run
    over WinRM reported an object address instead of the reason it failed. The metrics collectors
    have been showing that for as long as WinRM has been in use; it is the sort of message that
    reads as "the tool is broken" and hides that the host said something useful.

    Warnings are left out. They are frequent and benign here, and folding them into stderr would
    turn every script that prints one into an apparent failure at the layers above.
    """
    if value in (None, ""):
        return ""
    records = getattr(value, "error", None)
    if records is None:
        return as_text(value)
    return "\n".join(as_text(record).strip() for record in records if as_text(record).strip())


# --------------------------------------------------------------------------- #
# Entry points
# --------------------------------------------------------------------------- #
def open_session(
    access: dict[str, Any] | RemoteAccess,
    *,
    credential: dict[str, Any] | None = None,
    secrets: dict[str, str] | None = None,
    **normalize_kwargs: Any,
) -> RemoteSession:
    """Open a session to the machine described by the ``access`` JSON object.

    The session is a context manager; use it when you have several commands to run so they
    share one connection. For a single command, :func:`run_command` is the one-liner.
    """
    resolved = RemoteAccess.from_json(
        access, credential=credential, secrets=secrets, **normalize_kwargs
    )
    if resolved.method == METHOD_SSH:
        return SshSession(resolved)
    if resolved.method == METHOD_WINRM:
        return WinrmSession(resolved)
    if resolved.method == METHOD_WMI:
        # Imported here: `common.wmi` builds on this module's session classes.
        from dbabrain.common.wmi import WmiSession

        return WmiSession(resolved)
    assert_local_host(getattr(resolved, "host", ""), method=resolved.method)
    return LocalSession(resolved)


# --------------------------------------------------------------------------- #
# A session's connection, for a caller that moves bytes over it itself
# --------------------------------------------------------------------------- #
# The file copy (`filecopy`, `repoencrypt`) holds a session and streams through its connection:
# a `cat` on a channel with a large window, a child process with a connection of its own, an SFTP
# client per reader. Until 0.38.0 it called paramiko for that itself - seven calls in two modules,
# an executor beside this one (R44). These are those calls, here: the connection is still the
# session's (`session.client`), and how a channel is opened, timed and tuned is said once.

def stream_on(connection: Any, command: str, *, timeout_seconds: float | None = None, bufsize: int = -1):
    """:meth:`SshSession.open_stream` for a caller that holds the session's connection: start
    ``command`` and hand back its ``(stdin, stdout, stderr)``. The caller reads, writes and waits
    for the exit status."""
    return connection.exec_command(command, bufsize=bufsize, timeout=timeout_seconds)


def channel_on(connection: Any, command: str, *, window_bytes: int, timeout_seconds: float | None = None):
    """``command`` started on a channel of its own with a ``window_bytes`` window - what a large
    file streamed by ``cat`` needs: the default window makes the peer wait for an adjust every
    2 MB (43 MB/s against 25 measured into the repository, 0.37.0). ``timeout_seconds`` is the
    channel's stall limit. The channel is the caller's to read or write, and to close.

    ``None`` when the connection has no transport to open one on (a stand-in without one): the
    caller falls back to :func:`stream_on`.
    """
    transport = connection.get_transport() if hasattr(connection, "get_transport") else None
    if transport is None:
        return None
    channel = transport.open_session(window_size=window_bytes)
    if timeout_seconds is not None:
        channel.settimeout(timeout_seconds)
    channel.exec_command(command)
    return channel


def sftp_on(connection: Any):
    """An SFTP client of the caller's own on the session's connection - for a reader that closes
    it with its file, apart from the session's lazily opened one (:meth:`SshSession.sftp`)."""
    return connection.open_sftp()


def raise_rekey_limits(connection: Any, *, rekey_bytes: int, rekey_packets: int) -> None:
    """Raise the connection's own re-key thresholds (paramiko re-keys every 512 MB of its own
    accord). A connection without a transport is left as it is."""
    transport = connection.get_transport() if hasattr(connection, "get_transport") else None
    packetizer = getattr(transport, "packetizer", None)
    if packetizer is not None:
        packetizer.REKEY_BYTES = rekey_bytes
        packetizer.REKEY_PACKETS = rekey_packets


# Hosts that mean "this machine" — anything else with method=local is a config mistake.
_LOCAL_HOSTS = {"", "localhost", "127.0.0.1", "::1", "0.0.0.0", "local", "."}


def is_local_host(host: str) -> bool:
    """True when ``host`` names the machine this process runs on."""
    value = str(host or "").strip().lower()
    return value in _LOCAL_HOSTS or value == str(socket.gethostname()).strip().lower()


def assert_local_host(host: str, *, method: str = METHOD_LOCAL) -> None:
    """Refuse ``method: local`` when ``host`` names a different machine.

    ``local`` runs the command right here — inside the worker container. Pointed at a remote
    host it does not fail: it succeeds and returns **this machine's** numbers under that host's
    name. That is worse than an outage, because the target looks monitored and healthy.

    It happened: ``ACME-192-0-2-111`` was declared Ubuntu 22.04 with ``method: local``, and its
    OS metrics reported the dbabrain image (Ubuntu 24.04) with a hostname of ``dbcd646aaa1c`` —
    a container id, different on every run, because `docker compose run` makes a new container
    each time. CPU, memory, disk and uptime for that server were the collector's own for months.
    The only visible symptom was `OS_EVENTLOG_CRITICAL` complaining that journalctl was missing,
    which is true of the container and irrelevant to the host.

    Failing loudly turns silently wrong data into a config error someone can fix.
    """
    if is_local_host(host):
        return
    clean = str(host or "").strip()
    raise RemoteExecError(
        f"cmd_access.method='local' but host={clean!r} is another machine. Local execution would "
        f"report THIS host's CPU/memory/disk under {clean!r}. Use method='ssh' (Linux) or "
        f"'winrm' (Windows) with a credential, or clear host if the target really is this node.",
        method=method,
        command="",
    )


def run_command(
    access: dict[str, Any] | RemoteAccess,
    command: str | Sequence[str],
    *,
    credential: dict[str, Any] | None = None,
    secrets: dict[str, str] | None = None,
    timeout_seconds: int | None = None,
    env: dict[str, str] | None = None,
    cwd: str | None = None,
    check: bool = False,
    **normalize_kwargs: Any,
) -> RemoteResult:
    """Run one command on the machine described by ``access`` and close the connection."""
    with open_session(
        access, credential=credential, secrets=secrets, **normalize_kwargs
    ) as session:
        return session.run(command, timeout_seconds=timeout_seconds, env=env, cwd=cwd, check=check)


def run_script(
    access: dict[str, Any] | RemoteAccess,
    script: str | Path,
    *,
    credential: dict[str, Any] | None = None,
    secrets: dict[str, str] | None = None,
    shell: str | None = None,
    timeout_seconds: int | None = None,
    env: dict[str, str] | None = None,
    check: bool = False,
    stdin: str | bytes | None = None,
    **normalize_kwargs: Any,
) -> RemoteResult:
    """Ship a script (text or a local file) to the machine described by ``access`` and run it."""
    with open_session(
        access, credential=credential, secrets=secrets, **normalize_kwargs
    ) as session:
        return session.run_script(
            script, shell=shell, timeout_seconds=timeout_seconds, env=env, check=check, stdin=stdin
        )
