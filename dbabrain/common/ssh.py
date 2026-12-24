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

import contextlib
import os
import socket
from pathlib import Path
from typing import Any, Callable

from dbabrain.lib.packaging import install_hint
# The exception names are vocabulary an app may need without importing paramiko at all; they moved
# to `lib` on 2026-08-15 and stay reachable under this name for a caller that opens a client.
from dbabrain.lib.ssh_errors import (  # noqa: F401 - one definition, see that module
    SshAuthError,
    SshConnectError,
    SshError,
    SshHostKeyChanged,
    SshTimeoutError,
)

#: The file SSH host keys are pinned in (0.35.0; security.md, *Not yet defended*). Unset, every
#: key is accepted as before: a switch per hop, like `sqlserver_tls_verify`, so turning it on is
#: the deployment's decision and not a surprise. Set, a host's key is written there the first time
#: it is seen, and a different key refuses.
KNOWN_HOSTS_ENV = "DBABRAIN_SSH_KNOWN_HOSTS"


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
    known_hosts = os.environ.get(KNOWN_HOSTS_ENV, "").strip()
    if known_hosts:
        pinned = Path(known_hosts)
        pinned.parent.mkdir(parents=True, exist_ok=True)
        pinned.touch(exist_ok=True)
        # Loading the file also makes it the one AutoAddPolicy saves a first-seen key into; a key
        # that differs from a loaded one is BadHostKeyException at connect, before any auth.
        client.load_host_keys(str(pinned))
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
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
        return SshHostKeyChanged(
            f"SSH host key for {where} is not the one pinned in ${KNOWN_HOSTS_ENV}: another machine "
            f"answers at that address, or it was rebuilt. Nothing was sent. If the change is known, remove "
            f"the host's line from that file and connect again. Detail: {exc}")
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
