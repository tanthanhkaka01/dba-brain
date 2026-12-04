"""The daemon's half of the secret broker: it holds the passphrase, its children ask it (2.0.0).

The protocol and the client are :mod:`dbabrain.lib.secret_broker`; this module listens. It runs
in a thread of the worker's daemon from the moment the daemon is unlocked to the moment it stops,
on the Unix socket ``DBABRAIN_SECRET_SOCKET`` names (the worker's compose file sets it).

Who may ask: the socket is created ``0600`` in a ``0700`` folder, and each connection's peer is
checked (``SO_PEERCRED``) to run as the daemon's own user. Root on the host can still read the
daemon's memory; that is not closable from inside the container (plan section 1.4, E9).

What it answers: ``decrypt`` an envelope, ``encrypt`` a mapping into one - the two operations the
passphrase exists for - and ``ping``. It never answers the passphrase, and it opens no file: the
child reads the store or the row itself and hands over what it read.
"""

from __future__ import annotations

import os
import socket
import stat
import struct
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from dbabrain.lib import errors, secret_broker, secret_text


@lru_cache(maxsize=32)
def _derived(passphrase: str, salt_b64: str, iterations: int) -> bytes:
    """The Fernet key for one envelope's salt. Cached: the scheduler opens the same store every
    second, and each derivation is 200 000 rounds of PBKDF2."""
    import base64

    return secret_text._derive_fernet_key(passphrase, base64.b64decode(salt_b64), iterations)


def answer(request: dict[str, Any], passphrase: str) -> dict[str, Any]:
    """What the broker says to one request - pure, so a test asks it without a socket."""
    op = str(request.get("op") or "")
    try:
        if op == "ping":
            return {"ok": True}
        if op == "decrypt":
            envelope = request.get("envelope")
            if not secret_text.is_encrypted_blob(envelope):
                raise errors.InvalidRequest("decrypt takes a secret-text envelope")
            Fernet, InvalidToken, _, _ = secret_text._crypto()
            key = _derived(passphrase, str(envelope["salt"]),
                           int(envelope.get("iterations") or secret_text._PBKDF2_ITERATIONS))
            try:
                plain = Fernet(key).decrypt(str(envelope["ciphertext"]).encode("ascii"))
            except InvalidToken as exc:
                raise errors.InvalidConfig(
                    "Failed to decrypt secret text: wrong key or corrupted file.") from exc
            import json

            data = json.loads(plain.decode("utf-8"))
            if not isinstance(data, dict):
                raise errors.InvalidConfig("Decrypted secret text is not a JSON object.")
            return {"ok": True, "secrets": {str(k): str(v) for k, v in data.items()}}
        if op == "encrypt":
            secrets = request.get("secrets")
            if not isinstance(secrets, dict):
                raise errors.InvalidRequest("encrypt takes a JSON object of secrets")
            iterations = int(request.get("iterations") or secret_text._PBKDF2_ITERATIONS)
            return {"ok": True,
                    "envelope": secret_text.encrypt_secret_text(secrets, passphrase, iterations=iterations)}
        raise errors.InvalidRequest(f"the secret broker answers ping, decrypt and encrypt; not {op!r}")
    except Exception as exc:  # noqa: BLE001 - every failure is an answer; the daemon keeps serving.
        kind = getattr(exc, "kind", "") or errors.KIND_INTERNAL
        return {"ok": False, "error": str(exc), "kind": kind}


def _peer_uid(conn: socket.socket) -> int | None:
    option = getattr(socket, "SO_PEERCRED", None)
    if option is None:
        return None
    raw = conn.getsockopt(socket.SOL_SOCKET, option, struct.calcsize("3i"))
    _pid, uid, _gid = struct.unpack("3i", raw)
    return uid


def remove_stale(path: str | Path) -> None:
    """Remove a socket a previous daemon left (a container killed, not stopped). Only a socket:
    anything else at that path is someone's file, and is reported instead."""
    where = Path(path)
    try:
        mode = where.lstat().st_mode
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(mode):
        raise errors.InvalidConfig(f"{where} is not a socket; the secret broker will not replace it")
    where.unlink()


class SecretBroker:
    """The listening socket and its thread. ``start`` after unlock, ``stop`` on the way out."""

    def __init__(self, path: str | Path, passphrase: str, *,
                 on_event: Callable[[str, dict], None] | None = None) -> None:
        if not passphrase:
            raise errors.NotConfigured("the secret broker starts with the passphrase, after unlock")
        self.path = str(path)
        self._passphrase = passphrase
        self._on_event = on_event or (lambda _name, _fields: None)
        self._server: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._uid = os.getuid() if hasattr(os, "getuid") else None
        self._stopping = threading.Event()

    def start(self) -> "SecretBroker":
        family = getattr(socket, "AF_UNIX", None)
        if family is None:
            raise errors.NotConfigured("the secret broker needs Unix sockets (a Linux worker)")
        folder = Path(self.path).parent
        folder.mkdir(parents=True, exist_ok=True)
        remove_stale(self.path)
        server = socket.socket(family, socket.SOCK_STREAM)
        old_umask = os.umask(0o177)
        try:
            server.bind(self.path)
        finally:
            os.umask(old_umask)
        os.chmod(self.path, 0o600)
        # Every child of a busy pass asks at once (metrics, SQL tasks, reports): a short queue turned one away.
        server.listen(128)
        server.settimeout(1.0)
        self._server = server
        self._thread = threading.Thread(target=self._serve, name="secret-broker", daemon=True)
        self._thread.start()
        self._on_event("app.daemon.secret_broker.started", {"socket": self.path})
        return self

    def _serve(self) -> None:
        assert self._server is not None
        while not self._stopping.is_set():
            try:
                conn, _ = self._server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        with conn:
            try:
                conn.settimeout(secret_broker.TIMEOUT_SECONDS)
                peer = _peer_uid(conn)
                if self._uid is not None and peer is not None and peer != self._uid:
                    self._on_event("app.daemon.secret_broker.refused", {"peer_uid": peer})
                    secret_broker.write_message(conn, {"ok": False, "kind": errors.KIND_REFUSED,
                                                       "error": "the secret broker answers its own user only"})
                    return
                request = secret_broker.read_message(conn)
                secret_broker.write_message(conn, answer(request, self._passphrase))
            except Exception as exc:  # noqa: BLE001 - one bad client never stops the broker.
                try:
                    secret_broker.write_message(conn, {"ok": False, "kind": errors.KIND_REQUEST, "error": str(exc)})
                except OSError:
                    pass

    def stop(self) -> None:
        self._stopping.set()
        if self._server is not None:
            try:
                self._server.close()
            except OSError:
                pass
        try:
            remove_stale(self.path)
        except (OSError, errors.DbaBrainError):
            pass
        if self._thread is not None:
            self._thread.join(timeout=5)
        _derived.cache_clear()
