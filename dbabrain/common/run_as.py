"""As whom a host's metrics are read: root, an administrator, or the login that signs in (``cmd_access.run_as``).

The Linux collectors asked ``sudo -n`` alone, so on a host whose ``sudo`` wants a password seven rows said *not read*: root's keys,
who failed to log on, the program behind a port. The login could have read them all; nobody had said that it should.

* ``login`` - the account that signs in, as it always was.
* ``root`` - Linux over SSH: each script runs through ``sudo``. The login's stored password goes over stdin, never into a command line,
  which ``ps`` shows to every account of the host. A login that is root, or whose ``sudo`` asks nothing, needs none.
* ``administrator`` - Windows has no ``sudo``: the login itself has to be an administrator, with its full rights.

**Asked once a batch, before the first script, and there is no step down.** A host that refuses fails every script of the batch with
its own words; none is read as the login instead, or an inventory of root's would be told as empty. The password is tried once: a
wrong one offered by every collector of a pass is how an account gets locked.

This is the metrics' alone. Nothing a backup or a restore runs comes through here.
"""

from __future__ import annotations

import shlex
from typing import Any

from dbabrain.common import remote_exec
from dbabrain.lib.cmd_access import RUN_AS_ADMINISTRATOR, RUN_AS_LOGIN, RUN_AS_ROOT

#: What :func:`ask` found: the login is the one wanted; ``sudo`` asks nothing; ``sudo`` takes the login's password.
ITSELF, FREE, WITH_PASSWORD = "itself", "free", "with_password"

_SAID = "dbabrain-run-as:"
_ROOT = (f'if [ "$(id -u)" -eq 0 ]; then echo {_SAID}{ITSELF}; elif sudo -n true 2>/dev/null; then echo {_SAID}{FREE}; '
         f"else sudo -k -S -p '' true && echo {_SAID}{WITH_PASSWORD}; fi")
_WINDOWS = ("$me = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())\n"
            "if ($me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) "
            f"{{ '{_SAID}{ITSELF}' }} else {{ '{_SAID}no' }}\n")
#: Windows 2003 has no PowerShell; ``net session`` answers an administrator alone.
_CMD = f"net session >nul 2>&1 && echo {_SAID}{ITSELF} || echo {_SAID}no"
#: Seconds a script is left to end by itself past its own limit before ``timeout`` ends it: the login cannot end what runs as root.
_GRACE = 5


class RunAsRefused(remote_exec.RemoteAuthError):
    """The host does not let the login be whom ``run_as`` names."""


def stored_password(access: dict[str, Any], credential: dict[str, Any] | None, secrets: dict[str, str] | None) -> str:
    """The login's password, also where it signs in by key; ``""`` when none is stored."""
    try:
        return remote_exec.resolve_secret_value({**(credential or {}), **access}, secrets=secrets)
    except remote_exec.RemoteExecError:
        return ""


def ask(access: dict[str, Any], *, credential: dict[str, Any] | None, secrets: dict[str, str] | None, timeout_seconds: int) -> str:
    """How the login of ``access`` becomes whom its ``run_as`` names. Raises :class:`RunAsRefused` with the host's own words."""
    wanted = str(access.get("run_as") or RUN_AS_LOGIN)
    if wanted == RUN_AS_LOGIN:
        return ITSELF
    with remote_exec.open_session(access, credential=credential, secrets=secrets, default_timeout_seconds=timeout_seconds) as session:
        if wanted == RUN_AS_ROOT:
            password = stored_password(access, credential, secrets)
            answer = session.run(_ROOT, timeout_seconds=timeout_seconds, stdin=f"{password}\n" if password else "")
        elif session.access.method == remote_exec.METHOD_WMI:
            answer = session.run(_CMD, timeout_seconds=timeout_seconds)
        else:
            answer = session.run_script(_WINDOWS, shell=remote_exec.SHELL_POWERSHELL, timeout_seconds=timeout_seconds)
        said = next((line.strip()[len(_SAID):] for line in str(answer.stdout).splitlines() if line.strip().startswith(_SAID)), "")
        if said in (ITSELF, FREE, WITH_PASSWORD):
            return said
        who, host = session.access.username or "the login", session.access.host
    if wanted == RUN_AS_ADMINISTRATOR:
        why = ("it is no administrator there, or the host strips its rights over the network (a local account under "
               "LocalAccountTokenFilterPolicy)")
    else:
        why = " ".join(str(answer.stderr).split()) or f"sudo ended with {answer.exit_code} and said nothing"
        why += "" if password else "; no password is stored for this login"
    raise RunAsRefused(f"cmd_access.run_as is {wanted}, and {host} does not let {who} be it: {why}. Nothing was read in its place.",
                       method=str(access.get("method") or ""), host=host)


def run_script(access: dict[str, Any], script: str, *, how: str, credential: dict[str, Any] | None, secrets: dict[str, str] | None,
               timeout_seconds: int, env: dict[str, str] | None = None) -> remote_exec.RemoteResult:
    """One bash script as root, by ``how`` of :func:`ask` (``free`` or ``with_password``).

    The file is the login's, private to it, as every script's is; root reads it. The password is the first line of stdin and ``sudo``
    takes that line alone; what follows is the script's environment, which its first lines read."""
    with remote_exec.open_session(access, credential=credential, secrets=secrets, default_timeout_seconds=timeout_seconds) as session:
        def through_sudo(path: str) -> str:
            sudo = "sudo -k -S -p ''" if how == WITH_PASSWORD else "sudo -n"
            return f"{sudo} timeout -k {_GRACE} {int(timeout_seconds) + _GRACE} bash {shlex.quote(path)}"

        first = f"{stored_password(access, credential, secrets)}\n" if how == WITH_PASSWORD else ""
        return session.run_script_through(script, through_sudo, first_on_stdin=first, timeout_seconds=timeout_seconds, env=env)
