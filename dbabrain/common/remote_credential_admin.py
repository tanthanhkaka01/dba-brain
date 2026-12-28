r"""Registering the OS login of one host, as a single operation.

The mirror of :mod:`dbabrain.common.instance_admin`, for the credential that logs in to the
*machine* rather than to a database. Until this existed there was no command at all: 18 of this
estate's 22 `remote_credentials` groups were copied between nodes by hand, and a host-only record
registered with `instance-add` was a target nothing could log in to, because the second half of
its configuration had no command to write it.

Three fields fail in ways that do not name themselves, and all three are the reason this is a
command rather than a documented hand-edit:

* **`cmd_access.method: "local"` runs inside the dbabrain container.** Pointed at a remote host it
  reports the *container's* CPU, disk and uptime under that host's name - not an error, a wrong
  answer. Refused here rather than at collection time.
* **`auth_type` defaults to `key` on SSH.** A block that means password authentication and does
  not say so resolves to no credential at all (`cmd_access.resolve_cmd_credential` returns None
  for key auth, deliberately, because the node's own key is the login), so the password that was
  carefully encrypted is never read. Required explicitly whenever a password is involved.
* **`platform` belongs on the instance, not inside `cmd_access`.** `resolve_cmd_access` writes it
  into the resolved block from the record, so a copy inside the raw block is either redundant or
  a second, disagreeing answer.

**The password never touches the disk unencrypted**, the same as `instance-add`: read the store,
add the entry, write the store back.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from dbabrain.lib import data_sources
from dbabrain.common.instance_admin import InstanceAdminError, _as_written, _read, _served, _store_secret
from dbabrain.lib import login_addresses
from dbabrain.lib.cmd_access import (RUN_AS_LOGIN, SECRET_FIELDS, SUPPORTED_CMD_ACCESS_METHODS, SUPPORTED_PLATFORMS, WINRM_FIELDS,
                                     run_as_refusal)
from dbabrain.lib.json_io import atomic_write_text

#: What each access method listens on when the caller does not say. The same numbers
#: `dbabrain.lib.cmd_access.resolve_cmd_access` fills in, stated here so the file that is written
#: reads the way a hand-written one does instead of relying on a default at load time.
DEFAULT_CMD_PORTS: dict[str, int] = {"ssh": 22, "winrm": 5985, "wmi": 135}

#: The shell each platform is driven through. Wrong here is not subtle - a PowerShell collector
#: handed to `bash` fails on its first line - but it is another field nobody should have to know.
DEFAULT_SHELL: dict[str, str] = {"windows": "powershell", "linux": "bash"}

#: A method whose host has one shell whatever the platform says: a host reached over WMI is one
#: with no PowerShell (Windows Server 2003), and `remote_exec` refuses any other.
METHOD_SHELL: dict[str, str] = {"wmi": "cmd"}

#: What of a block only one method reads. A host moved to another method leaves these behind; every other field of its block
#: says something about the host, and stays.
METHOD_FIELDS: dict[str, tuple[str, ...]] = {"winrm": WINRM_FIELDS, "ssh": ("auth_type", "key_file"), "wmi": ("auth_type",)}

#: A login written in the block itself. The registered one the block then names is used in its place, so it goes.
INLINE_LOGIN_FIELDS: tuple[str, ...] = ("username", "password", "password_ref")

#: `role` on every existing entry in this estate. Kept as the default rather than invented per
#: call, because `secret_check` and the credential listings group on it.
DEFAULT_ROLE = "REMOTE"


USAGE = r"""usage: python -m dbabrain.common.cli remote-credential-add <json>|@<file>|- [--key-base64 ...]

Registers the OS login of ONE host: the users.json remote_credentials entry, the secret behind
it, and - when you name a method - the cmd_access block on the instance that points at it.
The password never reaches the disk in the clear.

  server_id      required. The machine's id in db_instances.json; the only join key
  username       required. DOMAIN\user and .\user are both fine
  host           optional. Defaults to that server_id's ip in db_instances.json
  password         stored straight into the ENCRYPTED store; never written in clear
  password_ref     the name of a secret that already exists
  auth_type      ssh: password | key. REQUIRED with a password - it defaults to `key`,
                 and a key-auth block resolves to NO credential, so a password given
                 without this is encrypted, stored, and never read
  credential_name  optional; derived as remote_<last two octets>_<user>
  role           optional; default REMOTE
  replace        change an existing credential_name instead of refusing. What the request
                 does not name stays as it was, in the login and in the host's
                 cmd_access; replaced_fields in the answer says each value that went

Give a method to wire the instance up in the same call:

  method         ssh | winrm | wmi. Without it, only the credential is written and
                 nothing points at it yet. wmi: a Windows host with neither SSH nor
                 WinRM (Windows Server 2003) - DCOM on 135, cmd.exe, and a local
                 account named MACHINE\user
  platform       windows | linux. Goes on the INSTANCE record, never inside cmd_access
  port           optional; 22 for ssh, 5985 for winrm, 135 for wmi
  shell          optional; powershell on windows, bash on linux, cmd over wmi
  ssl            winrm only; default false
  key_file       ssh key auth only
  enabled        optional; default true
  run_as         optional; as whom the host's METRICS are read: login (default) - the
                 account that signs in; root - linux over ssh, through sudo with this
                 login's password; administrator - windows, the login is one there

  method "local" is refused for anything but this machine: it runs inside the dbabrain
  container and would report the container's own CPU under the host's name.

Neither half is guessed at. Registering the credential and not the block leaves a login
nothing reads; the response says which of the two happened.
"""


def _slug(text: str, *, upper: bool) -> str:
    """One naming rule for both derived names, taken from what the estate already writes.

    `remote_100.104_admin` beside `REMOTE_172_17_100_104_ADMIN` is not two conventions but one
    seen twice: the credential name keeps dots and hyphens and lowercases, the secret ref
    flattens everything to underscores and shouts. Derived rather than typed because the pair
    appears in three files and nothing checks that a hand-typed one agrees with the others.
    """
    if upper:
        out = "".join(char if char.isalnum() else "_" for char in str(text)).upper()
    else:
        out = "".join(char if (char.isalnum() or char in ".-") else "_" for char in str(text)).lower()
    while "__" in out:
        out = out.replace("__", "_")
    return out.strip("_")


def _default_credential_name(host: str, username: str) -> str:
    """``remote_100.104_admin`` — the last two octets, because that is how this estate reads."""
    parts = str(host).split(".")
    short = ".".join(parts[-2:]) if len(parts) == 4 and all(p.isdigit() for p in parts) else host
    return f"remote_{_slug(short, upper=False)}_{_slug(username, upper=False)}"


def _default_password_ref(host: str, username: str) -> str:
    """``REMOTE_172_17_100_104_ADMIN`` — the whole host, flattened."""
    return f"REMOTE_{_slug(host, upper=True)}_{_slug(username, upper=True)}"


def _shown(field: str, value: Any) -> str | None:
    """A field's value as the answer says it: its text, ``None`` for one that is not stated, never a secret."""
    if value is None:
        return None
    if field in SECRET_FIELDS:
        return "***"
    return str(value).lower() if isinstance(value, bool) else str(value)


def _replaced(record: str, was: dict[str, Any], now: dict[str, Any]) -> list[dict[str, Any]]:
    """Each value ``was`` stated that ``now`` states otherwise, or no more."""
    return [{"record": record, "field": field, "was": _shown(field, value), "now": _shown(field, now.get(field))}
            for field, value in was.items() if value not in (None, "") and now.get(field) != value]


def _access_block(existing: dict[str, Any], named: dict[str, Any], *, method: str, platform: str, host: str,
                  credential_name: str) -> dict[str, Any]:
    """The host's ``cmd_access`` once the request is applied to the one it has (``{}`` for none).

    ``named`` is what the request states of the block. A field it does not name stays: it was written anew from what a first
    registration needs, and a host whose certificate was to be checked was reached without that after a change of password.
    """
    same = str(existing.get("method") or "").strip().lower() == method
    other = {field for name, fields in METHOD_FIELDS.items() if name != method for field in fields} \
        - set(METHOD_FIELDS.get(method, ()))
    kept = {field: value for field, value in existing.items()
            if field not in INLINE_LOGIN_FIELDS and (same or field not in {*other, "port", "shell", "auth_type"})}
    block = {
        "enabled": True,
        **kept,
        "method": method,
        "host": host,
        "shell": named.get("shell") or kept.get("shell") or METHOD_SHELL.get(method) or DEFAULT_SHELL.get(platform, ""),
        "port": int(named.get("port") or kept.get("port") or DEFAULT_CMD_PORTS[method]),
        "credential_name": credential_name,
    }
    if method == "ssh":
        # Written even when it is the default, because the default is the one that silently
        # means "no password". A block that states it can be read; one that omits it cannot.
        block["auth_type"] = named.get("auth_type") or kept.get("auth_type") or "key"
        if named.get("key_file"):
            block["key_file"] = str(named["key_file"])
    elif method == "wmi":
        # NTLM with the stated login: there is no key to fall back to, so it is stated as ssh's is.
        block["auth_type"] = "password"
    else:
        block["ssl"] = bool(named.get("ssl", kept.get("ssl", False)))
    if "enabled" in named:
        block["enabled"] = bool(named["enabled"])
    if named.get("run_as"):
        block["run_as"] = str(named["run_as"])
    elif not existing or (not same and "run_as" in existing):
        # Another method's word goes with the method: root is ssh's, administrator Windows'.
        block["run_as"] = RUN_AS_LOGIN
    if block["shell"] != str(existing.get("shell") or "") and "shell_version" in block:
        # The version of the shell that was there. A script is refused by it, so another shell's is worse than none.
        del block["shell_version"]
    return block


def _instance_for(instances: dict[str, Any], server_id: str) -> dict[str, Any] | None:
    for item in instances.get("db_instances") or []:
        if isinstance(item, dict) and str(item.get("server_id")) == server_id:
            return item
    return None


def add_remote_credential(request: dict[str, Any] | None = None, *,
                          data_dir: str | Path | None = None,
                          key: str | None = None) -> dict[str, Any]:
    """Register one OS login, and optionally the ``cmd_access`` block that names it."""
    payload = dict(request or {})
    root = Path(data_dir) if data_dir else data_sources.DEFAULT_DATA_DIR

    server_id = str(payload.get("server_id") or "").strip()
    username = str(payload.get("username") or "").strip()
    missing = [name for name, value in (("server_id", server_id), ("username", username))
               if not value]
    if missing:
        raise InstanceAdminError(
            f"missing required field(s): {', '.join(missing)}. An OS login needs at least a "
            "server_id (the machine it belongs to) and a username.")

    served = _served(root)
    instances_path = data_sources.db_instances_path(root)
    instances = _read(instances_path, "db_instances")
    instance = _instance_for(instances, server_id)

    users_path = data_sources.users_path(root)
    users = _read(users_path, "remote_credentials")
    users.setdefault("remote_credentials", [])
    group = next((item for item in users["remote_credentials"]
                  if isinstance(item, dict) and str(item.get("server_id")) == server_id), None)

    existing_block = (instance or {}).get("cmd_access")
    existing_block = dict(existing_block) if isinstance(existing_block, dict) else {}
    # The names of a login and its secret are made from the address the request or the inventory gives; the address the host
    # is reached at is the one its block has, where the request names none - a certificate may be for that name alone.
    named_host = str(payload.get("host") or "").strip()
    known_as = named_host or str((instance or {}).get("ip") or "").strip()
    block_host = str(existing_block.get("host") or "").strip()
    host = named_host or block_host or str((group or {}).get("host") or "").strip() or known_as
    if not host:
        raise InstanceAdminError(
            f"no host given and {server_id} is not in {instances_path.name}, so there is nothing "
            "to take an ip from. Pass host, or register the machine with instance-add first.")

    password = payload.get("password")
    password_ref = str(payload.get("password_ref") or "").strip()
    if password is not None and password_ref:
        raise InstanceAdminError(
            "give either password (stored encrypted here) or password_ref (a secret that already "
            "exists), not both - two answers to 'which secret' is how the wrong one gets used.")
    if password is not None and not key:
        raise InstanceAdminError(
            "a password was given but no passphrase is available to encrypt it. Export "
            "DBABRAIN_SECRET_KEY, or pass --key-base64. Nothing was written.")

    method = str(payload.get("method") or "").strip().lower()
    auth_type = str(payload.get("auth_type") or "").strip().lower()
    signs_in_by = auth_type or (str(existing_block.get("auth_type") or "").strip().lower()
                                if str(existing_block.get("method") or "").strip().lower() == method else "")
    has_secret = password is not None or bool(password_ref)

    if named_host and block_host not in ("", named_host) and not method:
        # A login is looked up under the group whose host is the block's: moving one of the two alone loses every login of
        # the host, and the block is written only with a method.
        raise InstanceAdminError(
            f"{server_id} is reached at {block_host} (its cmd_access), and the request names {named_host} without a method, "
            "so its logins would no longer be found. Give the method too, or leave the host out. Nothing was written.")
    if method:
        if method not in SUPPORTED_CMD_ACCESS_METHODS:
            raise InstanceAdminError(
                f"method must be one of {sorted(SUPPORTED_CMD_ACCESS_METHODS)}, got {method!r}.")
        if method == "local":
            raise InstanceAdminError(
                "method 'local' runs the command inside the dbabrain container, so it would report "
                f"the container's own CPU, disk and uptime under {host}'s name - a wrong answer "
                "rather than a failure. Use ssh, winrm or wmi with this credential.")
        if instance is None:
            # Until 2.9 this was found once the secret and the login were stored.
            raise InstanceAdminError(
                f"a method was given but {server_id} is not in {instances_path.name}, so there is "
                "no record to put a cmd_access block on. Register the machine with instance-add first, or leave "
                "the method out to register the login alone. Nothing was written.")
        if method == "ssh" and has_secret and signs_in_by != "password":
            raise InstanceAdminError(
                "a password was given for an ssh host and auth_type is not 'password'. auth_type "
                "defaults to 'key', and a key-auth block resolves to NO credential at all - the "
                "password would be encrypted, stored, and never read. Pass "
                "auth_type: \"password\", or drop the password and use key auth.")
    if auth_type and auth_type not in {"password", "key"}:
        raise InstanceAdminError(f"auth_type must be 'password' or 'key', got {auth_type!r}.")

    platform = str(payload.get("platform") or (instance or {}).get("platform") or "").strip().lower()
    if platform and platform not in SUPPORTED_PLATFORMS:
        raise InstanceAdminError(
            f"platform must be one of {sorted(SUPPORTED_PLATFORMS)}, got {platform!r}.")
    if method == "wmi" and platform and platform != "windows":
        raise InstanceAdminError(
            f"method 'wmi' reaches a Windows host, and {server_id} states platform {platform!r}. "
            "Nothing was written.")
    if method and not platform:
        # Before anything is written (rules R50): a cmd_access block on a record that states no
        # platform has it guessed from `os` or the transport, and is refused where it is used.
        raise InstanceAdminError(
            f"{server_id} states no platform, and a cmd_access block needs one - give platform "
            f"(windows | linux): it is not guessed from os or the transport (rules R50). Nothing "
            "was written.")

    credential_name = str(payload.get("credential_name") or "").strip() or \
        _default_credential_name(known_as or host, username)

    existing_credential = next(
        (item for item in ((group or {}).get("credentials") or [])
         if str(item.get("credential_name") or "") == credential_name), None)
    if existing_credential and not payload.get("replace"):
        raise InstanceAdminError(
            f"{credential_name} already exists under {server_id} in {users_path.name}. Pass "
            "replace to overwrite it - a silent overwrite of a login somebody else added is not "
            "something to guess at.")

    was_login = dict(existing_credential or {})
    ref = password_ref or (_default_password_ref(known_as or host, username) if password is not None
                           else str(was_login.get("password_ref") or ""))

    credential = {
        **was_login,
        "credential_name": credential_name,
        "username": username,
        "password_ref": ref,
        "role": str(payload.get("role") or was_login.get("role") or DEFAULT_ROLE),
        "account_owner": str(payload.get("account_owner") or was_login.get("account_owner") or ""),
        "note": str(payload.get("note") or payload.get("notes") or was_login.get("note") or ""),
    }
    replaced_fields = _replaced("credential", was_login, credential)
    if group is None:
        group = {"server_id": server_id, "host": host,
                 "server_description": str(payload.get("server_description") or ""),
                 "credentials": []}
        users["remote_credentials"].append(group)
    else:
        was_group = {name: group.get(name) for name in ("host", "server_description")}
        group["host"] = host
        if payload.get("server_description"):
            group["server_description"] = str(payload["server_description"])
        replaced_fields += _replaced("remote_credentials", was_group, group)
    # The credential is replaced inside the group, never the group itself. A machine legitimately
    # carries several OS logins - an admin account and a service account - and replacing the group
    # would delete the others to add one.
    group["credentials"] = [item for item in (group.get("credentials") or [])
                            if str(item.get("credential_name") or "") != credential_name]
    group["credentials"].append(credential)

    if method:
        # A block that is there and OFF stays off, as every field the request does not name stays. Turning it on is a
        # decision somebody made in the other direction - on this estate two Windows hosts carry
        # `enabled: false` because their WinRM auth fails, and re-registering the credential put
        # two failing collectors back into every scan. Measured, rebuilding a node one command at a time: those two
        # records were the only difference from the node it was reproducing. A block being written for the FIRST time
        # still defaults to on - you have just wired it up, and a new block nobody enables reaches nothing.
        named = {name: payload[name] for name in ("enabled", "shell", "port", "ssl", "key_file", "run_as")
                 if payload.get(name) not in (None, "")}
        block = _access_block(existing_block, {**named, "auth_type": auth_type}, method=method, platform=platform,
                              host=host, credential_name=credential_name)
        if refused := run_as_refusal(block, platform=platform):
            raise InstanceAdminError(f"{refused}. Nothing was written.")
        instance["cmd_access"] = block
        replaced_fields += _replaced("cmd_access", existing_block, block)
        # On the record, never inside the block - see the module docstring.
        if platform:
            replaced_fields += _replaced("db_instance", {"platform": instance.get("platform")}, {"platform": platform})
            instance["platform"] = platform

    # Everything that may refuse has, both files are ready as they will be written, and only now is the first one touched.
    users_text = _as_written(users_path, users)
    instances_text = _as_written(instances_path, instances) if method else ""
    written: list[str] = []
    # The secret first, as `instance-add` does. A wrong passphrase is the likeliest failure of this
    # whole command, and failing it after the credential entry is on disk leaves exactly the
    # half-configured state `check-credentials` exists to find - reached by the command meant to
    # prevent it.
    if password is not None:
        written.append(Path(_store_secret(root, ref, str(password), key)).name)
    atomic_write_text(users_path, users_text)
    written.append(users_path.name)
    if method:
        atomic_write_text(instances_path, instances_text)
        written.append(instances_path.name)

    return {
        "server_id": server_id,
        "host": host,
        "credential_name": credential_name,
        "username": username,
        "password_ref": ref,
        "password_stored_encrypted": bool(password is not None),
        "replaced": bool(existing_credential),
        "replaced_fields": replaced_fields,
        "logins_at_new_address": login_addresses.at_new_addresses(
            served, _served(root), typed=[ref] if password is not None else []),
        "cmd_access_written": bool(method),
        "method": method,
        "files_written": written,
        "next": [
            # 1.5.0: these said `dbabrain common.cli ...` - no such command (the module is
            # `python -m dbabrain.common.cli`; the console script is `dbabrain common`).
            # 2.10.0: both were given a server_id, which neither takes. check-secret reads the inventory by server_ids; host-facts reads
            # none, so sre fills its request (run-filled).
            f"dbabrain common check-secret '{{\"server_ids\": [\"{server_id}\"]}}'",
            f"dbabrain sre run-filled host-facts '{{\"target\": \"{server_id}\"}}'",
        ] if method else [
            "no cmd_access block was written, so nothing reaches this host yet - "
            "run again with method (ssh | winrm | wmi) to wire it up",
        ],
    }
