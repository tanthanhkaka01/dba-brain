"""Shared SSH transport (dbabrain.common).

Every place that reaches an Ubuntu host over SSH opens its paramiko connection through this one
module, so the connect rules — which auth paths are allowed, and how a failure is classified —
are defined once. It connects to no app and imports no app.

**Only the transport is here, and it reads nothing.** The credential *resolution* this module used
to own is ``dbabrain.lib.data_sources.ssh_auth`` (finding the key under ``data/ssh_keys/``, resolving a
password from a value, an env var or the encrypted store), where an app asks for it; the exception
vocabulary is ``dbabrain.lib.ssh_errors``, re-exported below. The finders were re-exported here too
until 0.24.0, which put a reader of ``data/`` behind this name (rules R09) - the caller hands this
module a key path and a password.

Failures are classified where the paramiko exception type is still in hand: ``SshAuthError`` (the
host answered and said no) and ``SshConnectError`` / ``SshTimeoutError`` (nothing answered) are
three different next actions, and once a failure is a string nobody can tell them apart without
pattern-matching the message.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import os
import socket
import sys
from pathlib import Path
from typing import Any, Callable

from dbabrain.lib import file_lock
from dbabrain.lib.packaging import install_hint
from dbabrain.lib.paths import TOOL_ROOT
# The exception names are vocabulary an app may need without importing paramiko at all; they moved
# to `lib` on 2026-08-15 and stay reachable under this name for a caller that opens a client.
from dbabrain.lib.ssh_errors import (  # noqa: F401 - one definition, see that module
    SshAuthError,
    SshConnectError,
    SshError,
    SshHostKeyChanged,
    SshTimeoutError,
)

#: Names another file for :func:`known_hosts_file`.
KNOWN_HOSTS_ENV = "DBABRAIN_SSH_KNOWN_HOSTS"


def known_hosts_file() -> Path:
    """The file this node keeps the SSH host keys it has met in, in OpenSSH's own form: ``runtime/ssh_known_hosts`` under the tool
    root, or the one ``DBABRAIN_SSH_KNOWN_HOSTS`` names. There is no way to run without one: until 2.11 no file was kept unless the
    variable named one, so any machine that took a host's address was handed its password."""
    named = os.environ.get(KNOWN_HOSTS_ENV, "").strip()
    return Path(named) if named else TOOL_ROOT / "runtime" / "ssh_known_hosts"


def _keep_first_key(paramiko: Any, pinned: Path) -> Any:
    """What a client does with a host it has no key of: the key is said and kept, one line at the end of the file, and held from then on.

    Not paramiko's own ``AutoAddPolicy``: that one writes the whole file again from what the process had read, so of two processes that
    met two hosts at once one lost its host, and a third that read the half-written file took every host for a new one. The file is
    read again under its lock: a key another process has just kept is compared, not taken over."""
    class FirstKey(paramiko.MissingHostKeyPolicy):
        def missing_host_key(self, _client: Any, hostname: str, key: Any) -> None:
            with file_lock.FileLock(pinned):
                known = paramiko.HostKeys(str(pinned)).lookup(hostname)
                if known is not None:
                    held = known.get(key.get_name())
                    if held == key:
                        return
                    raise paramiko.BadHostKeyException(hostname, key, held or next(iter(known.values())))
                with pinned.open("a", encoding="ascii", newline="\n") as handle:
                    handle.write(paramiko.hostkeys.HostKeyEntry([hostname], key).to_line())
            digest = base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode("ascii").rstrip("=")
            print(f"SSH: {hostname} is met for the first time; its key ({key.get_name()} SHA256:{digest}) is kept in {pinned}, and another "
                  "one is refused from now on.", file=sys.stderr, flush=True)
    return FirstKey()


def open_ssh_client(
    host: str,
    user: str,
    *,
    port: int = 22,
    password: str | None = None,
    key_filename: str | None = None,
    timeout: int = 30,
    allow_agent_fallback: bool = False,
    announce: bool = True,
    passphrase: str | None = None,
    close: Callable[[Any], None] = lambda client: client.close(),
):
    """Open a paramiko SSH client to ``user@host`` using a key file or a password.

    An auth path is required unless ``allow_agent_fallback`` is set, which lets paramiko
    fall back to the SSH agent and the user's default keys — for hosts configured with
    key auth outside dbabrain. For explicit key auth, agent/interactive fallbacks stay
    disabled so a wrong key fails loudly instead of silently trying something else.

    ``passphrase`` opens a sealed key (1.0.0: private keys are kept encrypted in OpenSSH's
    format, each with its own passphrase in the secret store). Without it paramiko falls back to
    ``password`` for that - the older spelling, where a key login's password was its passphrase.

    ``close`` closes the client whose connect failed: a refused login leaves the connection open, and paramiko's thread on
    it, until the server gives up. The executor hands in its own close, which waits for that thread.

    Connect failures are raised as the specific subclass (:class:`SshAuthError`,
    :class:`SshTimeoutError`, :class:`SshConnectError`) so callers can tell "wrong
    password" from "host unreachable" without pattern-matching the message."""
    if not password and not key_filename and not allow_agent_fallback:
        raise SshError("open_ssh_client needs either a password or a key_filename.")
    try:
        import paramiko  # type: ignore[import]
    except ImportError as exc:
        raise SshError(
            "paramiko is required for SSH. Install it with: " + install_hint("ssh")
        ) from exc
    client = paramiko.SSHClient()
    pinned = known_hosts_file()
    try:
        pinned.parent.mkdir(parents=True, exist_ok=True)
        pinned.touch(exist_ok=True)
        # A key that differs from a loaded one is BadHostKeyException at connect, before any auth.
        client.load_host_keys(str(pinned))
    except OSError as exc:
        raise SshError(f"the file of known SSH hosts cannot be read and written ({exc}): nothing was sent. dbabrain keeps each host's key "
                       f"there; name another file in ${KNOWN_HOSTS_ENV}, or give this account the right to {pinned}.") from exc
    client.set_missing_host_key_policy(_keep_first_key(paramiko, pinned))
    if announce:
        print(f"Connecting to {user}@{host}:{port} ...", flush=True)
    connect_kwargs: dict = dict(hostname=host, port=int(port), username=user,
                                timeout=timeout, banner_timeout=timeout, auth_timeout=timeout)
    if key_filename:
        connect_kwargs["key_filename"] = key_filename
        connect_kwargs["look_for_keys"] = False
        connect_kwargs["allow_agent"] = False
        if password:  # a passphrase-protected key may still want the passphrase
            connect_kwargs["password"] = password
        if passphrase:
            connect_kwargs["passphrase"] = passphrase
    elif password:
        connect_kwargs["password"] = password
        connect_kwargs["look_for_keys"] = False
        connect_kwargs["allow_agent"] = False
    try:
        client.connect(**connect_kwargs)
    except Exception as exc:  # noqa: BLE001 - auth/network; classify, then surface cleanly.
        with contextlib.suppress(Exception):  # What failed is said below, not that closing after it failed too.
            close(client)
        sealed = getattr(paramiko, "PasswordRequiredException", None)
        if sealed is not None and isinstance(exc, sealed):
            raise SshAuthError(
                f"SSH key {key_filename} is sealed (encrypted) and no passphrase opened it: name its "
                "passphrase's ref for this key in data/ssh_keys/passphrases.json (seal-ssh-key writes "
                "it), or pass key_passphrase.") from exc
        raise _connect_error(
            paramiko, exc, user=user, host=host, port=port, timeout=timeout,
            offered_password=bool(password), offered_key=bool(key_filename),
        ) from exc
    return client


def open_key_file(path: str, passphrase: str | None):
    """The private key at *path*, opened the way ``SSHClient.connect(key_filename=, passphrase=)`` opens
    it - each key class's ``from_private_key_file`` in turn (``seal-ssh-key`` proves a sealed key with
    it). Raises ``PasswordRequiredException`` for a sealed key given no passphrase."""
    import paramiko  # type: ignore[import]

    error: Exception | None = None
    for klass in (paramiko.Ed25519Key, paramiko.RSAKey, paramiko.ECDSAKey):
        try:
            return klass.from_private_key_file(path, passphrase)
        except paramiko.PasswordRequiredException:
            raise
        except paramiko.SSHException as exc:
            error = exc
    raise error or SshError(f"{path}: no key class opened it")


def _connect_error(
    paramiko,
    exc: Exception,
    *,
    user: str,
    host: str,
    port: int,
    timeout: int,
    offered_password: bool = True,
    offered_key: bool = True,
) -> SshError:
    """Map a paramiko connect exception to the SshError subclass that says what to fix.

    Auth vs unreachable is the distinction that decides an operator's next step (fix the
    credential, or open the port), so it is made here where the exception type is still
    available rather than by string-matching downstream.

    `offered_password` / `offered_key` are what we actually sent, and they separate *the
    credential is wrong* from **we had no credential to send**. The second case reaches paramiko
    as `No authentication methods available`, which reads like a server-side refusal and is
    really a configuration gap: `auth_type` defaults to `key` for SSH, so a `cmd_access` block
    written with a password and no `auth_type` sends nothing at all. That cost an afternoon here
    on 2026-08-23 against a container whose password was correct the whole time.
    """
    where = f"{user}@{host}:{port}"
    bad_key = getattr(paramiko, "BadHostKeyException", None)
    if bad_key is not None and isinstance(exc, bad_key):
        name = host if int(port) == 22 else f"[{host}]:{port}"
        return SshHostKeyChanged(
            f"SSH host key for {where} is not the one kept in {known_hosts_file()}: another machine answers at that address, or it was "
            f"rebuilt. Nothing was sent. If the change is known, take the host's line out - ssh-keygen -R \"{name}\" -f "
            f"\"{known_hosts_file()}\" - and connect again. Detail: {exc}")
    auth_exception = getattr(paramiko, "AuthenticationException", None)
    if auth_exception is not None and isinstance(exc, auth_exception):
        if not offered_password and not offered_key:
            return SshAuthError(
                f"SSH authentication failed for {where}: no credential was sent. "
                f"SSH defaults to auth_type 'key', so a cmd_access block with a password but no "
                f"auth_type offers nothing. Set \"auth_type\": \"password\" on the cmd_access "
                f"block (with credential_name naming the stored password), or set \"key_file\" "
                f"for key auth. Detail: {exc}"
            )
        return SshAuthError(f"SSH authentication failed for {where}: {exc}")
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return SshTimeoutError(f"SSH connect to {where} timed out after {timeout} seconds.")
    unreachable = (
        getattr(getattr(paramiko, "ssh_exception", None), "NoValidConnectionsError", None),
        ConnectionRefusedError,
        OSError,
    )
    if isinstance(exc, tuple(item for item in unreachable if item is not None)):
        return SshConnectError(
            f"SSH connection to {host}:{port} failed. Check that port {port} is open and the "
            f"SSH server is running. Detail: {exc}"
        )
    return SshError(f"SSH connect to {where} failed: {exc}")
