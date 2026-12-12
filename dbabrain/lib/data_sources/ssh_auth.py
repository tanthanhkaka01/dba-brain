"""Where an SSH key lives and where an SSH password comes from — both answers read ``data/``.

Split out of ``common/ssh.py`` on 2026-08-15, along the same line every other split in this
refactor followed: opening the connection is an operation and stayed in ``common``, while *finding
the key file* and *resolving the password* are reads of the data folder, and the data folder has
one reader. Four app-side imports of ``common.ssh`` existed only for these two functions.

Keys live in **``data/ssh_keys/``** — a bind-mounted, git-ignored folder that travels with the
worker's ``data`` mount. A caller passes a key by bare **name** (resolved inside that folder) or by
absolute path; a bare name is the normal form precisely so a config file does not have to know
where the folder is on this machine.
"""

from __future__ import annotations

from dbabrain.lib.secret_text import resolve_key as resolve_store_key

import os
from pathlib import Path
from typing import Any

from dbabrain.lib import data_sources
from dbabrain.lib.cmd_access import PASSPHRASES_FILENAME, is_key_name
from dbabrain.lib.ssh_errors import SshError

SSH_KEYS_DIRNAME = "ssh_keys"

__all__ = ["PASSPHRASES_FILENAME", "SSH_KEYS_DIRNAME", "key_passphrase", "resolve_ssh_key",
           "resolve_ssh_password", "ssh_keys_dir", "ssh_login", "with_key_passphrase"]


def key_passphrase(key_path: str | Path, *, data_dir: str | Path | None = None,
                   secrets: dict[str, str] | None = None) -> str:
    """What opens the key at *key_path*, or ``""`` for a key that is not sealed.

    A sealed key (1.410) is a private key kept encrypted in OpenSSH's format: the file alone opens
    nothing, its passphrase is a secret like any other. ``passphrases.json`` in the key's own
    folder names the ref; it is resolved from *secrets* when given, else from the node's store with
    the node's passphrase. A key listed there whose ref does not resolve raises :class:`SshError` -
    a sealed key without its passphrase cannot log in, and saying so here names the cause.
    """
    path = Path(str(key_path or ""))
    if not str(key_path or "").strip():
        return ""
    registry = path.parent / PASSPHRASES_FILENAME
    if not registry.is_file():
        return ""
    import json

    try:
        entries = json.loads(registry.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise SshError(f"{registry} cannot be read: {exc}") from exc
    entry = entries.get(path.name) if isinstance(entries, dict) else None
    ref = str((entry or {}).get("passphrase_ref") or "").strip() if isinstance(entry, dict) else ""
    if not ref:
        return ""
    if secrets is None:
        try:
            secrets = data_sources.load_secret_text(data_dir)
        except Exception as exc:  # noqa: BLE001 - no key, wrong key, corrupt store.
            raise SshError(f"SSH key {path.name} is sealed and the secret store holding its "
                           f"passphrase ({ref}) cannot be read: {exc}") from exc
    value = str(secrets.get(ref) or "")
    if not value:
        raise SshError(f"SSH key {path.name} is sealed and its passphrase ref {ref} is not in the "
                       "secret store.")
    return value


def with_key_passphrase(block: dict[str, Any], *, data_dir: str | Path | None = None,
                        secrets: dict[str, str] | None = None) -> dict[str, Any]:
    """*block* with ``key_passphrase`` added when its ``key_file`` (a resolved path) is sealed."""
    key_file = str(block.get("key_file") or "").strip()
    passphrase = key_passphrase(key_file, data_dir=data_dir, secrets=secrets) if key_file else ""
    if passphrase:
        block["key_passphrase"] = passphrase
    return block


def ssh_keys_dir(data_dir: str | Path | None = None) -> Path:
    """The folder holding SSH private keys: ``<data_dir>/ssh_keys``."""
    return data_sources._resolve_data_dir(data_dir) / SSH_KEYS_DIRNAME


def resolve_ssh_key(name_or_path: str, data_dir: str | Path | None = None) -> str:
    """Resolve an SSH private key given a bare filename (looked up in ``data/ssh_keys/``) or an
    absolute/relative path. Raises :class:`SshError` if the file does not exist."""
    text = str(name_or_path or "").strip()
    if not text:
        raise SshError("SSH key name/path is empty.")
    candidate = Path(text)
    # A bare name (no directory separators) is looked up in the keys folder.
    if is_key_name(text):
        candidate = ssh_keys_dir(data_dir) / text
    candidate = candidate.expanduser()
    if not candidate.is_file():
        raise SshError(
            f"SSH key not found: {candidate}. Put the key in {ssh_keys_dir(data_dir)} "
            f"(pass its file name) or give an absolute path."
        )
    return str(candidate)


def resolve_ssh_password(
    *,
    password: str | None,
    password_ref: str | None = None,
    password_env: str | None = None,
    key: str | None = None,
    key_base64: str | None = None,
    data_dir: str | Path | None = None,
) -> str:
    """Resolve an SSH password: the explicit value, or a ref in the encrypted secret store.

    ``password_env`` is the old spelling of ``password_ref`` and is read as one - not as an
    environment variable (owner decision G3.5): ``sre``'s ``--password-ref`` was an alias of it, so
    a ref given there was only ever looked up in the environment. The ref is decrypted with
    ``key``/``key_base64`` or the ``DBABRAIN_SECRET_KEY`` env. Raises :class:`SshError` when neither
    yields a value."""
    if password:
        return password
    if password_ref and password_env and password_ref != password_env:
        raise SshError(f"password_ref {password_ref!r} and password_env {password_env!r} name two "
                       "different secrets; state one.")
    password_ref = password_ref or password_env
    if not password_ref:
        raise SshError(
            "SSH needs a password or password_ref (a ref in the encrypted secret store), or use "
            "key-based auth instead."
        )
    from dbabrain.lib.secret_text import resolve_cli_key

    secret_key: str | None = None
    try:
        secret_key = resolve_cli_key(key, key_base64)
    except Exception:  # noqa: BLE001 - invalid/missing key; try the env below.
        secret_key = None
    if not secret_key:
        secret_key = resolve_store_key() or None
    if not secret_key:
        raise SshError(
            f"password_ref {password_ref} needs the secret-store passphrase "
            "(--key/--key-base64 or DBABRAIN_SECRET_KEY)."
        )
    try:
        secrets = data_sources.load_secret_text(data_dir, key=secret_key)
    except Exception as exc:  # noqa: BLE001 - wrong key, corrupt store.
        raise SshError(f"Could not decrypt the secret store: {exc}") from exc
    value = (secrets.get(password_ref) or "").strip()
    if not value:
        raise SshError(f"Secret ref not found or empty in the secret store: {password_ref}")
    return value


def ssh_login(
    block: dict[str, Any],
    credential: dict[str, Any] | None = None,
    *,
    data_dir: str | Path | None = None,
    default_host: str = "",
) -> dict[str, Any]:
    """``{host, port, username, password, key_file}`` for an SSH ``cmd_access`` block - resolved.

    The same resolution a session makes (``common.remote_exec.RemoteAccess.from_json``): the block's
    own keys win over the credential's; ``auth_type`` defaults to ``key``; a key named by its bare
    file name is found in ``data/ssh_keys/``; a password login resolves its password, and a key login
    resolves one only as the key's passphrase, never failing for want of it. Here so an app can turn
    a block into the login a ``common.cli`` request carries without importing ``common`` (rules R03);
    ``tests/lib/test_an_ssh_login_resolves_as_a_session_would.py`` holds the two to each other.

    Raises :class:`SshError` for a key that is not there and
    :class:`dbabrain.lib.secret_value.SecretValueError` for a password that does not resolve.
    """
    from dbabrain.lib.data_sources import resolve_secret_value
    from dbabrain.lib.secret_value import SecretValueError

    values = dict(block or {})
    merged = {**(credential or {}), **values}
    auth_type = str(values.get("auth_type") or "key").strip().lower()
    key_file = str(values.get("key_file") or "").strip()
    if key_file and auth_type != "password":
        key_file = resolve_ssh_key(key_file, data_dir)
    password = ""
    if auth_type == "password":
        password = resolve_secret_value(merged, data_dir=data_dir)
    elif key_file:
        try:
            password = resolve_secret_value(merged, data_dir=data_dir)
        except SecretValueError:
            password = ""
    try:
        port = int(values.get("port") or 22)
    except (TypeError, ValueError):
        port = 22
    return with_key_passphrase(
        {"host": str(values.get("host") or default_host or "").strip(), "port": port,
         "username": str(merged.get("username") or "").strip(), "password": password,
         "key_file": key_file}, data_dir=data_dir)
