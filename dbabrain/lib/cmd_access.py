"""How to reach a *host*, as configuration — the ``cmd_access`` vocabulary.

The mirror of :mod:`dbabrain.lib.sql_access`, and split out for the same reason on the same day.
Opening an SSH session and running a command are operations and stay in ``common.remote_exec`` /
``common.host_ops``; deciding what ``method: "winrm"`` *means*, which port it implies, and whether
a block needs a credential at all is a rule about values. Two consumers read that rule —
``metrics`` (to run a collector on the host) and ``host_ops`` (to restart it, control its services,
patch it) — and ``metrics`` reads it while loading its target list, in-process, once per target.

Nothing here connects to anything or reads a file; every function takes the block it was handed.

**A missing credential is not always an error, and the two cases that make it legitimate are the
reason this is a function rather than a lookup**: ``method: local`` has nothing to log in to, and
SSH key auth uses the node's own key. Anything else without a resolvable credential raises, because
an OS login is never guessed at.
"""

from __future__ import annotations

import re

from dbabrain.lib import errors
from pathlib import PurePath
from typing import Any

from dbabrain.lib.coerce import as_bool

PLATFORM_WINDOWS = "windows"
PLATFORM_LINUX = "linux"
SUPPORTED_PLATFORMS = {PLATFORM_WINDOWS, PLATFORM_LINUX}

#: ``local`` runs inside the dbabrain container. With a *remote* host that silently reports the
#: container's own CPU and disk under that host's name, which is why
#: ``remote_exec.assert_local_host`` refuses the combination — see ``docs/04_metrics_engine.md``.
#: ``wmi`` is for a Windows host with neither SSH nor WinRM - Windows Server 2003; ``common.wmi``
#: carries it and runs ``cmd.exe`` there.
SUPPORTED_CMD_ACCESS_METHODS = {"local", "ssh", "winrm", "wmi"}

#: Every key a ``cmd_access`` block may carry, declared rather than scattered across the two
#: resolvers below — the shared-object reference (``data/shared_config_objects.json``) is checked
#: against this tuple, so a field added to one and not the other fails the suite instead of
#: becoming a setting the docs do not mention.
#:
#: ``platform`` is deliberately **not** here. It is read from the *instance* and written into the
#: resolved block by :func:`resolve_cmd_access`; inside ``cmd_access`` it is ignored, which is worth
#: stating because putting it there looks like it works.
CMD_ACCESS_FIELDS: tuple[str, ...] = (
    "enabled",
    "method",
    "host",
    "port",
    "shell",
    # The version of that shell on the host - "3.0" for Windows PowerShell 3.0. A script that states
    # a higher minimum (`#Requires -Version`) is refused before it is shipped, instead of failing on
    # the host at 01:00 with a message about something else.
    "shell_version",
    "auth_type",
    "key_file",
    "ssl",
    # WinRM: how the session signs in, and - with ``ssl`` - whether the host must prove who it is.
    "winrm_auth",
    "cert_validation",
    # The oldest SMB dialect the host's drive shares are read with (NT1 for Server 2003).
    "smb_min_protocol",
    # Seconds, read by the session itself (``common.remote_exec``), not by the resolvers below: how long it may
    # take to open, how long one command may run, how long output is still read once a command has ended.
    "timeout_seconds",
    "command_timeout_seconds",
    "output_after_exit_seconds",
    "credential_name",
    "username",
    "password",
    "password_ref",
    "key_passphrase",
    # As whom the host's metrics are read (``common.run_as``): the login itself, root through sudo, or an administrator.
    "run_as",
)

#: What ``run_as`` may say. ``login`` where it says nothing: the account that signs in.
RUN_AS_LOGIN, RUN_AS_ROOT, RUN_AS_ADMINISTRATOR = "login", "root", "administrator"
RUN_AS = (RUN_AS_LOGIN, RUN_AS_ROOT, RUN_AS_ADMINISTRATOR)

#: The fields whose value is itself a secret: resolved into a request, never stated in a file, and shown nowhere - no
#: evidence, no dry run, no log line. One list, read by everything that prints a block: a copy that named the key's
#: passphrase by a name nothing reads left it in the clear.
SECRET_FIELDS: tuple[str, ...] = ("password", "key_passphrase")

__all__ = [
    "CMD_ACCESS_FIELDS",
    "PLATFORM_LINUX",
    "PLATFORM_WINDOWS",
    "RUN_AS",
    "RUN_AS_ADMINISTRATOR",
    "RUN_AS_LOGIN",
    "RUN_AS_ROOT",
    "SECRET_FIELDS",
    "SUPPORTED_CMD_ACCESS_METHODS",
    "SUPPORTED_PLATFORMS",
    "infer_platform_from_os",
    "resolve_cmd_access",
    "resolve_cmd_credential",
    "resolve_platform",
    "run_as_refusal",
    "script_refusal",
    "script_shell",
    "script_minimum_version",
    "version_tuple",
]

#: The shell each kind of script is written for, by its extension.
SCRIPT_SHELLS = {".ps1": "powershell", ".sh": "bash", ".cmd": "cmd", ".bat": "cmd"}

#: PowerShell's own statement of the version a script needs - the host's PowerShell refuses the script
#: below it too, so dbabrain reads the same line rather than a second declaration that could disagree.
_REQUIRES_VERSION = re.compile(r"^\s*#requires\s+-version\s+(\d+(?:\.\d+)*)\b", re.IGNORECASE | re.MULTILINE)
_VERSION = re.compile(r"^\d+(?:\.\d+)*$")


def version_tuple(text: Any) -> tuple[int, ...] | None:
    """``"3.0"`` as ``(3, 0)``; ``None`` for anything that is not dotted numbers."""
    value = str(text or "").strip()
    if not _VERSION.match(value):
        return None
    return tuple(int(part) for part in value.split("."))


def script_shell(script_name: str) -> str:
    """The shell a script runs in, from its extension - empty when the extension says none."""
    return SCRIPT_SHELLS.get(PurePath(str(script_name or "")).suffix.lower(), "")


def script_minimum_version(script_text: str, shell: str) -> str:
    """The shell version the script states it needs (PowerShell's ``#Requires -Version``), or empty."""
    if shell != "powershell":
        return ""
    found = _REQUIRES_VERSION.search(str(script_text or ""))
    return found.group(1) if found else ""


def script_refusal(script_name: str, script_text: str, *, shell: str, shell_version: str) -> str:
    """Why this script cannot run in the host's stated shell, or ``""`` when nothing says it cannot.

    ``shell`` and ``shell_version`` are the host's ``cmd_access`` (*the config should say plainly what
    runs there, PowerShell or SSH, and which version*). A host that states no version is not refused -
    not stated is a state - and a script that states no minimum fits any.
    """
    needs_shell = script_shell(script_name)
    stated_shell = str(shell or "").strip().lower()
    name = PurePath(str(script_name or "")).name
    # sh and bash both run a .sh script here: the scripts are written for POSIX sh with bash's extras.
    family = {"sh": "bash"}
    if needs_shell and stated_shell and family.get(needs_shell, needs_shell) != family.get(stated_shell, stated_shell):
        return (f"{name} is a {needs_shell} script, and the host's cmd_access.shell is {stated_shell}: it "
                "would be run by the wrong interpreter.")
    minimum = script_minimum_version(script_text, needs_shell or stated_shell)
    stated = version_tuple(shell_version)
    needed = version_tuple(minimum)
    if stated is not None and needed is not None:
        # "3" is 3.0, not older than it: a tuple compares (3,) below (3, 0).
        width = max(len(stated), len(needed))
        stated, needed = stated + (0,) * (width - len(stated)), needed + (0,) * (width - len(needed))
    if minimum and stated is not None and needed is not None and stated < needed:
        return (f"{name} needs {needs_shell or stated_shell} {minimum} (its #Requires -Version), and the host "
                f"states {stated_shell or needs_shell} {str(shell_version).strip()} (cmd_access.shell_version).")
    return ""


#: Beside the SSH keys: which secret ref opens each sealed key (1.0.0) - ``{"<key file name>":
#: {"passphrase_ref": "<ref>"}}``. Names only; the passphrases are in the encrypted secret store.
PASSPHRASES_FILENAME = "passphrases.json"


#: What a WinRM session is opened with beside its login, as the block states it.
WINRM_FIELDS: tuple[str, ...] = ("ssl", "winrm_auth", "cert_validation")


def winrm_fields(block: Any) -> dict[str, Any]:
    """The :data:`WINRM_FIELDS` that ``block`` - a ``cmd_access``, a host block, a login - states, and nothing it does
    not: what everything that builds one login from another carries whole. ``ssl`` was carried alone, so a host whose
    certificate the inventory says to check was backed up and restored over a session that checked none."""
    return {name: block[name] for name in WINRM_FIELDS if block.get(name) not in (None, "", False)}


def is_key_name(key_file: str) -> bool:
    """Whether ``key_file`` names a key by its bare file name - one to be found under
    ``data/ssh_keys/`` - rather than giving a path.

    One rule for the reader that finds it (``lib.data_sources.resolve_ssh_key``) and for the
    ``common`` code that refuses it, since ``common`` reads no configuration (rules R09). A path is
    anything with a directory part, so ``/keys/id_rsa`` counts as one on a Windows master too,
    where it names nothing but is not a name to look up either.
    """
    text = str(key_file or "").strip()
    return bool(text) and PurePath(text).name == text and not PurePath(text).is_absolute()


def resolve_platform(item: dict[str, Any]) -> str:
    """The target's platform, from ``platform`` or inferred from the ``os`` text."""
    platform = str(item.get("platform") or "").strip().lower()
    if not platform:
        platform = infer_platform_from_os(str(item.get("os") or ""))
    if platform and platform not in SUPPORTED_PLATFORMS:
        raise errors.InvalidConfig(
            f"Unsupported platform '{platform}' for db instance {item.get('ip') or item.get('target_id')}."
        )
    return platform


def infer_platform_from_os(os_text: str) -> str:
    normalized = str(os_text or "").strip().lower()
    if normalized.startswith("windows"):
        return PLATFORM_WINDOWS
    if normalized.startswith("linux"):
        return PLATFORM_LINUX
    return ""


def resolve_cmd_access(item: dict[str, Any], *, platform: str, host: str) -> dict[str, Any]:
    """Normalize a db instance's ``cmd_access`` block (method, port, shell, platform).

    It validates only what is genuinely a config error — an unknown method — and leaves defaults
    to :meth:`remote_exec.RemoteAccess.from_json`, which is where they belong. The port and
    ``auth_type`` filled in here are the ones the *method* implies, not the session's.
    """
    raw = item.get("cmd_access")
    if raw in (None, ""):
        return {}
    if not isinstance(raw, dict):
        raise errors.InvalidConfig(
            f"cmd_access must be an object for db instance {item.get('ip') or item.get('target_id')}."
        )
    enabled = bool(raw.get("enabled", True))
    method = str(raw.get("method") or "").strip().lower()
    if enabled and method not in SUPPORTED_CMD_ACCESS_METHODS:
        raise errors.InvalidConfig(
            f"cmd_access.method must be one of {sorted(SUPPORTED_CMD_ACCESS_METHODS)}, "
            f"got '{method or '<missing>'}'."
        )
    resolved = dict(raw)
    resolved["enabled"] = enabled
    resolved["method"] = method
    resolved["host"] = str(raw.get("host") or host or "").strip()
    resolved["shell"] = str(raw.get("shell") or "").strip().lower()
    if str(raw.get("shell_version") or "").strip():
        if version_tuple(raw.get("shell_version")) is None:
            raise errors.InvalidConfig(
                f"cmd_access.shell_version must be dotted numbers such as 3.0 or 5.1, got "
                f"{raw.get('shell_version')!r} for db instance {item.get('ip') or item.get('target_id')}."
            )
        if not resolved["shell"]:
            raise errors.InvalidConfig(
                "cmd_access.shell_version says the version of cmd_access.shell, which is not stated, for db "
                f"instance {item.get('ip') or item.get('target_id')}."
            )
        resolved["shell_version"] = str(raw.get("shell_version")).strip()
    resolved["platform"] = platform
    if method == "winrm":
        resolved["port"] = int(raw.get("port") or 5985)
        resolved["ssl"] = as_bool(raw.get("ssl"), default=False)
    elif method == "wmi":
        resolved["port"] = 135
    elif method == "ssh":
        resolved["port"] = int(raw.get("port") or 22)
        resolved["auth_type"] = str(raw.get("auth_type") or "key").strip().lower()
        key_file = str(raw.get("key_file") or "").strip()
        if key_file:
            resolved["key_file"] = key_file
    return resolved


def run_as_refusal(cmd_access: Any, *, platform: str) -> str:
    """Why ``cmd_access.run_as`` cannot be on this host, or ``""``. Asked by what reads metrics alone: a backup that reaches
    the same host does not become anybody by this field, and is not refused for it."""
    if not isinstance(cmd_access, dict):
        return ""
    wanted, method = str(cmd_access.get("run_as") or RUN_AS_LOGIN), str(cmd_access.get("method") or "").strip().lower()
    if wanted not in RUN_AS:
        return f"cmd_access.run_as must be one of: {', '.join(RUN_AS)}, got {wanted!r}"
    if wanted == RUN_AS_ROOT and (platform != PLATFORM_LINUX or method != "ssh"):
        return (f"cmd_access.run_as root is for a Linux host reached over ssh; this one is {platform or 'of no stated platform'} over "
                f"{method or 'no method'}" + (" - administrator is Windows' word" if platform == PLATFORM_WINDOWS else ""))
    if wanted == RUN_AS_ADMINISTRATOR and (platform != PLATFORM_WINDOWS or method == "local"):
        return (f"cmd_access.run_as administrator is for a Windows host reached from here; this one is {platform or 'of no stated platform'} "
                f"over {method or 'no method'}" + (" - root is Linux' word" if platform == PLATFORM_LINUX else ""))
    return ""


def resolve_cmd_credential(
    cmd_access: dict[str, Any], groups: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """The ``remote_credentials`` entry a ``cmd_access`` block names, or ``None``.

    ``groups`` is what ``data_sources.load_remote_credentials()`` returns — handed in rather than
    read here, because finding the file is a question about the machine and this is a question
    about the block.

    **A block that carries its own login is answered from itself**, and ``groups`` is never
    consulted. That is what makes ``run-cmd`` reachable for a host in no inventory at all: state
    ``username`` plus ``password`` (or ``password_ref``, which ``remote_exec`` resolves from the
    environment before the secret store) and the request is self-contained, the same way
    ``connection`` is for ``run-sql``. A ``credential_name`` still wins when both are present —
    naming an entry is asking for *that* entry, not for whatever else the block happens to hold.
    """
    if not cmd_access or not bool(cmd_access.get("enabled", True)):
        return None
    method = str(cmd_access.get("method") or "").lower()
    if method == "local":
        return None
    credential_name = str(cmd_access.get("credential_name") or "").strip()
    inline_user = str(cmd_access.get("username") or "").strip()
    if not credential_name and inline_user and (
        cmd_access.get("password") or cmd_access.get("password_ref")
    ):
        inline = {"credential_name": f"inline:{inline_user}", "username": inline_user}
        for key in ("password", "password_ref"):
            if cmd_access.get(key):
                inline[key] = cmd_access[key]
        return inline
    if not credential_name:
        if method == "ssh" and str(cmd_access.get("auth_type") or "key").strip().lower() != "password":
            return None
        raise errors.InvalidConfig(f"cmd_access.credential_name is required for method '{method}'.")
    for group in groups:
        host = str(group.get("host") or "").strip()
        if host and str(cmd_access.get("host") or "").strip() not in {"", host}:
            continue
        for credential in group.get("credentials", []) or []:
            if str(credential.get("credential_name") or "") == credential_name:
                return dict(credential)
    raise errors.NotConfigured(f"Remote credential not found: {credential_name}")
