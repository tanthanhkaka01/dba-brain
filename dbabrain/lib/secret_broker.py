"""The secret broker's protocol and its client: a child asks the daemon to seal or open, and never
holds the passphrase (2.0.0, item 1.501; plan ``audits/20261202_plan_worker_sealed_at_rest.md``).

On a worker the daemon used to put the passphrase into its own environment and into every child's
- the scheduled apps, the web console, the MCP connector, every ``common.cli`` call they start - so
``/proc/<pid>/environ`` of any of them, readable by root and by the ``docker`` group through
``docker exec``, gave it away for as long as the node ran (plan section 1.4, E1-E5, E10).

Now the daemon keeps the passphrase in its own memory and listens on a Unix socket named by
``DBABRAIN_SECRET_SOCKET`` (a path, never a value). A child that needs a secret gets, from
:func:`dbabrain.lib.secret_text.resolve_key`, the stand-in :data:`BROKER_KEY` instead of a
passphrase; :func:`~dbabrain.lib.secret_text.encrypt_secret_text` and
:func:`~dbabrain.lib.secret_text.decrypt_secret_text` hand an envelope to the broker on seeing it.
Every reader of the store and of a store envelope (the certificate vault, the repository's age
identity) goes through those two, so nothing else changes.

What a child still sees is what it reads - the values it asked to open, as before. What it can no
longer see is the passphrase: the one value that opens every copy of the store, every backup's
certificate, and the sealed tree.

The protocol: one connection, one JSON line each way.

    {"op": "ping"}                                   -> {"ok": true}
    {"op": "decrypt", "envelope": {...}}             -> {"ok": true, "secrets": {...}}
    {"op": "encrypt", "secrets": {...}, "iterations": N}
                                                     -> {"ok": true, "envelope": {...}}
    any failure                                      -> {"ok": false, "error": "...", "kind": "..."}
"""

from __future__ import annotations

import json
import os
import socket
from typing import Any

from dbabrain.lib import errors

#: Where the daemon listens, as a path. Set in the worker's compose file; a node without it has no
#: broker and its children take the passphrase as before (a master, which may run clear).
SECRET_SOCKET_ENV_VAR = "DBABRAIN_SECRET_SOCKET"

#: What :func:`dbabrain.lib.secret_text.resolve_key` answers on a node with a broker: a marker, not
#: a secret. ``encrypt_secret_text`` / ``decrypt_secret_text`` route it here, and the key
#: derivation refuses it - a store sealed with this text would open nowhere.
BROKER_KEY = "<dbabrain secret broker>"

#: One request is at most this big: a whole secret store is a few KB.
MAX_MESSAGE_BYTES = 4 * 1024 * 1024

#: How long a child waits for an answer. Opening derives the key (PBKDF2, ~0.3 s); a store write
#: derives it twice.
TIMEOUT_SECONDS = 30.0


class BrokerUnavailable(errors.NotConfigured):
    """The socket is named but nothing answers on it: the daemon is locked or not running."""


def socket_path(environ: dict[str, str] | None = None) -> str:
    """The broker's socket from the environment, or ``""`` on a node that has none."""
    return str((os.environ if environ is None else environ).get(SECRET_SOCKET_ENV_VAR, "") or "").strip()


def read_message(conn: socket.socket) -> dict[str, Any]:
    """One JSON line off ``conn``."""
    buffer = bytearray()
    while not buffer.endswith(b"\n"):
        chunk = conn.recv(65536)
        if not chunk:
            break
        buffer.extend(chunk)
        if len(buffer) > MAX_MESSAGE_BYTES:
            raise errors.InvalidRequest("a broker message is larger than it may be")
    if not buffer.strip():
        raise errors.InvalidRequest("an empty broker message")
    message = json.loads(bytes(buffer).decode("utf-8"))
    if not isinstance(message, dict):
        raise errors.InvalidRequest("a broker message is a JSON object")
    return message


def write_message(conn: socket.socket, message: dict[str, Any]) -> None:
    conn.sendall(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")


#: Waits before each new try of a connect the broker's queue turned away (``EAGAIN``): a Unix socket whose
#: backlog is full answers that at once instead of queueing. 2026-12-02 08:04:56Z, while the host swapped 4 GB
#: back in, one metrics run failed on it - a second later the broker answered every request.
BUSY_RETRY_SECONDS = (0.05, 0.2, 0.5, 1.0, 2.0)


def _connect(conn: socket.socket, where: str, *, sleep=None) -> None:
    import errno
    import time

    sleep = sleep or time.sleep
    for wait in (*BUSY_RETRY_SECONDS, None):
        try:
            conn.connect(where)
            return
        except BlockingIOError as exc:
            if wait is None or exc.errno not in (errno.EAGAIN, errno.EWOULDBLOCK):
                raise
            sleep(wait)


def ask(request: dict[str, Any], *, path: str | None = None, timeout: float = TIMEOUT_SECONDS) -> dict[str, Any]:
    """Send one request to the broker and return its answer; a refusal raises with its kind."""
    where = path if path is not None else socket_path()
    if not where:
        raise BrokerUnavailable(f"no secret broker on this node ({SECRET_SOCKET_ENV_VAR} is not set)")
    family = getattr(socket, "AF_UNIX", None)
    if family is None:
        raise BrokerUnavailable("this platform has no Unix sockets; the secret broker runs on a Linux worker")
    try:
        with socket.socket(family, socket.SOCK_STREAM) as conn:
            conn.settimeout(timeout)
            _connect(conn, where)
            write_message(conn, request)
            conn.shutdown(socket.SHUT_WR)
            answer = read_message(conn)
    except (FileNotFoundError, ConnectionRefusedError) as exc:
        raise BrokerUnavailable(
            f"the secret broker at {where} does not answer: the worker's daemon is locked or not running "
            "(unlock it from the master: dbabrain control unlock-worker)") from exc
    except OSError as exc:
        raise BrokerUnavailable(f"the secret broker at {where} could not be asked: {exc}") from exc
    if answer.get("ok") is True:
        return answer
    kind = str(answer.get("kind") or "")
    message = str(answer.get("error") or "the secret broker refused the request")
    if kind == errors.KIND_NOT_CONFIGURED:
        raise errors.NotConfigured(message)
    if kind == errors.KIND_REFUSED:
        raise errors.Refused(message)
    if kind == errors.KIND_REQUEST:
        raise errors.InvalidRequest(message)
    raise errors.InvalidConfig(message)


def decrypt(envelope: dict[str, Any]) -> dict[str, str]:
    """The secrets in ``envelope``, opened by the daemon."""
    secrets = ask({"op": "decrypt", "envelope": envelope}).get("secrets")
    if not isinstance(secrets, dict):
        raise errors.InvalidConfig("the secret broker answered no secrets")
    return {str(name): str(value) for name, value in secrets.items()}


def encrypt(secrets: dict[str, Any], *, iterations: int) -> dict[str, Any]:
    """``secrets`` sealed by the daemon into the store's envelope."""
    envelope = ask({"op": "encrypt", "secrets": secrets, "iterations": int(iterations)}).get("envelope")
    if not isinstance(envelope, dict):
        raise errors.InvalidConfig("the secret broker answered no envelope")
    return envelope
