"""``dbabrain mcp signer-init | signer-login | signer-rotate | signer-show | signer-serve`` - the person's own machine
(2.7.0.31).

The operator, 2026-12-14 (translated): *when a key is issued a private + public pair is made; the node keeps the public
key, the AI's side keeps the private one; Cloudflare never knows the key.* This is the AI's side. It runs on a PC that
may hold no dbabrain node at all - no tool root, no store - so nothing here reads one: a signer is **one folder**, named
by ``--signer DIR`` or ``DBABRAIN_SIGNER_HOME`` and by nothing else (neither is refused, never a default folder: a
person who does not know where their key lies cannot look after it).

What lies in the folder:

* ``signer.json`` - who signs, for which node, through which service, and its keys: each public key with its status and
  its times. Nothing secret.
* ``signer_sealed.json`` - the private keys, the app's registration and the sign-in's token, sealed with this machine's
  ``DBABRAIN_SECRET_KEY`` (``lib.secret_text``: the envelope of every dbabrain secret). Nothing plain is ever on disk.
* ``signer_nonce.json`` - the last nonce each key signed, and the folder's one lock beside it.

A folder inside a dbabrain tool root or a git work tree is refused, at every command and not only at the first: a
``deploy`` copies a master's files to its worker and a commit copies them to everyone, and the node must never hold a
private key.

**The nonce** is strictly above every one before it, across every process that uses the folder: ``max(last + 1, the time
in milliseconds x 1000)`` - NEAR's rule for a new access key - so a clock set back cannot repeat one. It is on disk
before the call it signs is sent (:meth:`Signer.take_nonce`), and the folder's lock is held from choosing it to the
call's answer (``mcp.signer_serve``), so the node meets one key's calls in order. The lock is the operating system's, on
an open file: a process that dies gives it back.

**A key is never deleted** (the operator, 2026-12-22: *a key expired or rotated: update its status and insert the new
key*). ``signer-rotate`` adds a pair as ``pending``, and the old one goes on signing while the node's admin puts the new
public key in; ``signer-rotate --activate`` then makes the new one ``signing`` and the old one ``rotated``, with the time.
Which key signs is said in ``signer.json`` and nowhere else, so that step is one file replaced whole: a machine that dies
in it is left with the one key or with the other, never with two or none. Both steps hold the folder's lock, so no call
is signed half way through, and a ``signer-serve`` that is running reads the key again for each call it signs.

**Signing in** (``signer-login``) is the MCP SDK's OAuth client: registration, PKCE and the token exchange are its own.
What is here is where the browser comes back to - one page on 127.0.0.1 that takes one answer - and where the token is
kept. Every address the service names on the way - its issuer, the sign-in page, where the code and the registration
go - is refused unless it is of the configured server itself, before a page opens. dbabrain.dev issues no refresh token
(its key ends and the person signs in again), so none is asked for.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import secrets
import sys
import threading
import time
import uuid
from collections.abc import Callable
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dbabrain.lib import dbabrain_key, errors, secret_text, signed_intent
from dbabrain.lib.file_lock import FileLock, LockHeld
from dbabrain.lib.json_io import read_json_request
from dbabrain.lib.packaging import install_hint

#: Names the signer's folder when ``--signer`` does not.
SIGNER_HOME_ENV_VAR = "DBABRAIN_SIGNER_HOME"
SETTINGS_FILE = "signer.json"
SEALED_FILE = "signer_sealed.json"
NONCE_FILE = "signer_nonce.json"
#: What ``signer-init`` is told - every one of them, none defaulted.
INIT_FIELDS = ("user_id", "node_id", "server", "label", "expires_at", "deadline_seconds", "lock_wait_seconds",
               "timeout_seconds")
#: What ``signer.json`` keeps of it: ``expires_at`` is the key's, not the signer's.
SETTINGS_FIELDS = tuple(name for name in INIT_FIELDS if name != "expires_at")
#: One key of ``signer.json``'s ``keys``.
KEY_FIELDS = ("public_key", "status", "expires_at", "made_at", "rotated_at")
#: The one key that signs; the one made by ``signer-rotate`` and not yet taken into use; one that never signs again.
SIGNING, PENDING, ROTATED = "signing", "pending", "rotated"
SECONDS_FIELDS = ("deadline_seconds", "lock_wait_seconds", "timeout_seconds")
#: The longest any of them may be: a node takes no ``signed_call_seconds`` above it.
MOST_SECONDS = 3600
#: The name this program registers with at the MCP service - what a user's ``allowed_apps`` lists.
APP_NAME = "dbabrain signer"
#: Where the sign-in comes back to. The node reads it as the key's ``redirect_host`` (``mcp_tools.json`` redirect_hosts).
LOOPBACK = "127.0.0.1"
CALLBACK_PATH = "/callback"
#: How long the sign-in waits for the person: dbabrain.dev forgets a sign-in it was asked to begin after this long
#: (``createOAuthState``'s stateTTL, connector/worker/src/workers-oauth-utils.ts), so waiting longer waits for nothing.
LOGIN_WAIT_SECONDS = 600
COMMANDS = ("signer-init", "signer-login", "signer-rotate", "signer-show", "signer-serve")
#: How often a waiting call or rotation looks whether the folder's lock is free.
LOCK_EVERY_SECONDS = 0.05
_MOMENT_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


class SignerError(errors.Refused):
    """A sentence the person reads: nothing was signed or sent because of it. It never holds a key or a token."""


# --------------------------------------------------------------------------- #
# The folder
# --------------------------------------------------------------------------- #
def signer_folder(stated: str | None) -> Path:
    """The folder ``--signer`` or ``DBABRAIN_SIGNER_HOME`` names, resolved (a link into a repository is the repository) -
    or :class:`SignerError`."""
    named = (stated or "").strip() or os.environ.get(SIGNER_HOME_ENV_VAR, "").strip()
    if not named:
        raise SignerError(f"which signer? Name its folder with --signer DIR, or in {SIGNER_HOME_ENV_VAR}.")
    folder = Path(named).expanduser().resolve()
    _refuse_a_copied_folder(folder)
    return folder


def _refuse_a_copied_folder(folder: Path) -> None:
    from dbabrain.lib import paths

    stated_roots = [Path(value).expanduser().resolve() for value in
                    (os.environ.get(paths.HOME_ENV_VAR, "").strip(), os.environ.get(paths.DATA_DIR_ENV_VAR, "").strip())
                    if value]
    for place in (folder, *folder.parents):
        if (place / ".git").exists():
            raise SignerError(f"{folder} is inside the git work tree {place}: a commit would carry the private key away. "
                              "Name a folder of its own, outside any repository.")
        # Not paths.looks_like_tool_root: one folder called data is enough for it, and many a home folder has one.
        root = (place / "data").is_dir() and ((place / "config.json").is_file()
                                              or (place / "data" / paths.CONFIG_CATALOG_FILENAME).is_file())
        if root or place in stated_roots or (place / paths.CONFIG_CATALOG_FILENAME).is_file():
            raise SignerError(f"{folder} is inside the dbabrain tool root {place}: a deploy would copy the private key "
                              "to another machine, and a node never holds one. Name a folder of its own.")


def _passphrase() -> str:
    from dbabrain.lib import secret_broker

    key = secret_text.resolve_key()
    if not key:
        raise SignerError(f"{secret_text.SECRET_KEY_ENV_VAR} is not set: it is the passphrase this machine seals the "
                          "private key with. Set it in your own user environment - never on a command line and never "
                          "in Claude's configuration.")
    if key == secret_broker.BROKER_KEY:
        raise SignerError("this machine is a dbabrain worker (its passphrase is held by the daemon): a node never holds "
                          "a private key. Make the signer on the person's own machine.")
    return key


@dataclass(frozen=True)
class Settings:
    """``signer.json`` - nothing in it is secret."""

    user_id: str
    node_id: str
    server: str
    label: str
    deadline_seconds: int
    lock_wait_seconds: int
    timeout_seconds: int

    @property
    def endpoint(self) -> str:
        return f"{self.server}/mcp"


@dataclass(frozen=True)
class Key:
    """One key of ``signer.json`` - its public half and what became of it."""

    public_key: str
    status: str
    #: When it stops signing, or None: it does not expire.
    expires_at: str | None
    made_at: str
    rotated_at: str | None

    def expired(self) -> bool:
        return self.expires_at is not None and time.time() >= _seconds(self.expires_at)

    def shown(self) -> dict[str, Any]:
        return {"public_key": self.public_key, "fingerprint": signed_intent.fingerprint(self.public_key),
                "status": self.status, "expires_at": self.expires_at, "expired": self.expired(),
                "made_at": self.made_at, "rotated_at": self.rotated_at}


def _seconds(moment: str) -> float:
    return datetime.strptime(moment, _MOMENT_FORMAT).replace(tzinfo=timezone.utc).timestamp()


def _expiry(value: Any, what: str) -> str | None:
    """A new key's ``expires_at``: null, or a moment still to come."""
    if value is None:
        return None
    try:
        # Written again: strptime takes 2027-1-1 too, and the node is given one writing.
        ahead = _seconds(value) > time.time() and _moment(_seconds(value)) == value
    except (TypeError, ValueError):
        ahead = False
    if not ahead:
        raise SignerError(f"{what}: expires_at is null (the key does not expire) or a UTC time to come, written "
                          "2027-06-30T00:00:00Z.")
    return str(value)


def _exact(stated: Any, fields: tuple[str, ...], what: str) -> None:
    if not isinstance(stated, dict):
        raise SignerError(f"{what} is not one JSON object.")
    missing = [name for name in fields if name not in stated]
    unknown = sorted(set(stated) - set(fields))
    if missing or unknown:
        raise SignerError(f"{what} states exactly {', '.join(fields)}"
                          + (f" - missing {', '.join(missing)}" if missing else "")
                          + (f" - not {', '.join(unknown)}" if unknown else "") + ".")


def _checked(stated: dict[str, Any], what: str) -> dict[str, Any]:
    """The :data:`SETTINGS_FIELDS` of ``stated``, each of its kind."""
    held = {name: stated[name] for name in SETTINGS_FIELDS}
    for name in ("user_id", "node_id", "label"):
        value = held[name]
        if not isinstance(value, str) or not value or value != value.strip():
            raise SignerError(f"{what}: {name} is a text, with no space around it.")
    try:
        same = str(uuid.UUID(held["node_id"])) == held["node_id"]
    except ValueError:
        same = False
    if not same:
        raise SignerError(f"{what}: node_id is the node's own id, a lower-case uuid - `dbabrain mcp register` answers it "
                          "on the node.")
    try:
        held["server"] = dbabrain_key.https_origin(held["server"])
    except ValueError as exc:
        raise SignerError(f"{what}: server is the https origin of the MCP service, e.g. https://mcp.dbabrain.dev - "
                          f"{exc}.") from None
    for name in SECONDS_FIELDS:
        value = held[name]
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MOST_SECONDS:
            raise SignerError(f"{what}: {name} is a whole number of seconds from 1 to {MOST_SECONDS}.")
    return held


@dataclass(frozen=True)
class Held:
    """What the sealed file holds, opened. ``repr`` shows none of it."""

    #: Each private key by its public one - every key the folder ever held.
    private_keys: dict[str, str] = field(repr=False)
    #: The app's registration at the service (RFC 7591), as JSON; "" before the first sign-in.
    client_info: str = field(repr=False)
    access_token: str = field(repr=False)
    #: When the token ends, in seconds since 1970; None when the service did not say.
    expires_at: float | None

    @property
    def client_id(self) -> str:
        return str(json.loads(self.client_info)["client_id"]) if self.client_info else ""

    def signed_in(self) -> bool:
        return bool(self.access_token) and (self.expires_at is None or time.time() < self.expires_at)


class Signer:
    """One signer: its folder, its settings, and what the passphrase opens."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.sealed_path, self.nonce_path = folder / SEALED_FILE, folder / NONCE_FILE
        self.settings, _keys = self._read()
        self._passphrase = _passphrase()
        self._opened: tuple[tuple[int, int], Held] | None = None

    def _read(self) -> tuple[Settings, tuple[Key, ...]]:
        path = self.folder / SETTINGS_FILE
        try:
            stated = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise SignerError(f"{self.folder} holds no signer - make one with `dbabrain mcp signer-init`.") from None
        except (OSError, ValueError) as exc:
            raise SignerError(f"{path} cannot be read ({type(exc).__name__}).") from None
        _exact(stated, (*SETTINGS_FIELDS, "keys"), str(path))
        settings = Settings(**_checked(stated, str(path)))
        try:
            keys = []
            for one in stated["keys"]:
                _exact(one, KEY_FIELDS, f"a key of {path}")
                for name in ("expires_at", "made_at", "rotated_at"):
                    if one[name] is not None or name == "made_at":
                        _seconds(one[name])
                keys.append(Key(**{**one, "public_key": signed_intent.held_public_key(one["public_key"])}))
        except (TypeError, ValueError) as exc:
            raise SignerError(f"{path}: its keys cannot be read ({type(exc).__name__}).") from None
        statuses = [key.status for key in keys]
        if statuses.count(SIGNING) != 1 or statuses.count(PENDING) > 1 or set(statuses) - {SIGNING, PENDING, ROTATED} \
                or len({key.public_key for key in keys}) != len(keys):
            raise SignerError(f"{path} does not name exactly one key that signs. Nothing was signed.")
        return settings, tuple(keys)

    def keys(self) -> tuple[Key, ...]:
        """Every key the folder ever held, read from the disk each time: a rotation in another window counts from the
        next call on."""
        return self._read()[1]

    def signing_key(self) -> Key:
        return next(key for key in self.keys() if key.status == SIGNING)

    def pending_key(self) -> Key | None:
        return next((key for key in self.keys() if key.status == PENDING), None)

    def expired_sentence(self, key: Key) -> str:
        return (f"the signing key {signed_intent.fingerprint(key.public_key)} expired at {key.expires_at}. Make the next "
                f"one with `dbabrain mcp signer-rotate --signer \"{self.folder}\"`.")

    def held(self) -> Held:
        """The sealed file, opened - again only when it changed: a ``signer-login`` in another window is seen by the
        ``signer-serve`` Claude started this morning, and a call does not pay for a key derivation."""
        try:
            stat = self.sealed_path.stat()
            mark = (stat.st_mtime_ns, stat.st_size)
            if self._opened is None or self._opened[0] != mark:
                blob = json.loads(self.sealed_path.read_text(encoding="utf-8"))
                values = secret_text.decrypt_secret_text(blob, self._passphrase)
                held = Held(private_keys=json.loads(values["private_keys"]), client_info=values["client_info"],
                            access_token=values["access_token"],
                            expires_at=float(values["expires_at"]) if values["expires_at"] else None)
                if any(signed_intent.public_key_of(private) != public for public, private in held.private_keys.items()):
                    raise SignerError(f"{self.sealed_path} is damaged: a private key in it is not the one it is kept as.")
                self._opened = (mark, held)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, errors.InvalidConfig) as exc:
            # The text of these may quote what was read; only which kind it was is said.
            raise SignerError(f"{self.sealed_path} does not open ({type(exc).__name__}): "
                              f"{secret_text.SECRET_KEY_ENV_VAR} is not the passphrase it was sealed with, or the file "
                              "is damaged.") from None
        return self._opened[1]

    def private_key_of(self, key: Key) -> str:
        private = self.held().private_keys.get(key.public_key)
        if private is None:
            raise SignerError(f"{SEALED_FILE} does not hold the key {SETTINGS_FILE} names - these are the files of two "
                              "signers. Nothing was signed.")
        return private

    def keep(self, **changed: str) -> None:
        """The sealed file with these values in place of the ones it holds, written whole."""
        with FileLock(self.sealed_path):
            # Read again under the lock: a sign-in and a rotation in two windows each keep what the other wrote.
            self._opened = None
            held = self.held()
            values = {"private_keys": json.dumps(held.private_keys), "client_info": held.client_info,
                      "access_token": held.access_token,
                      "expires_at": "" if held.expires_at is None else repr(held.expires_at)}
            _write_sealed(self.sealed_path, {**values, **changed}, self._passphrase)
            self._opened = None

    @asynccontextmanager
    async def one_at_a_time(self) -> Any:
        """The folder's one lock, waited for ``lock_wait_seconds``: held by a signed call from choosing its nonce to its
        answer, and by each step of a rotation."""
        import anyio

        until = time.monotonic() + self.settings.lock_wait_seconds
        lock = FileLock(self.nonce_path, wait=False)
        while True:
            try:
                lock.__enter__()
                break
            except LockHeld:
                if time.monotonic() >= until:
                    raise SignerError(
                        f"another call signed with this key is still running after {self.settings.lock_wait_seconds} s. "
                        "Nothing was signed or sent: one key's calls go one at a time. Ask again when it has answered; "
                        "to run changing calls in parallel, make a second key (signer-init in another folder).") from None
            except OSError as exc:
                raise SignerError(f"the signer's folder cannot be locked ({type(exc).__name__}). Nothing was signed or "
                                  "sent.") from None
            await anyio.sleep(LOCK_EVERY_SECONDS)
        try:
            yield
        finally:
            lock.__exit__(None, None, None)

    def last_nonces(self) -> dict[str, int]:
        """The last nonce each key signed. A file that is gone or damaged is refused, never read as 0: starting again
        below the node's own count would have every call refused, and nobody would know why."""
        try:
            last = json.loads(self.nonce_path.read_text(encoding="utf-8"))["last_nonce"]
            whole = isinstance(last, dict) and all(
                type(nonce) is int and 0 <= nonce < signed_intent.MAX_NONCE for nonce in last.values())
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise SignerError(f"{self.nonce_path} cannot be read ({type(exc).__name__}), so the next nonce is not known. "
                              "Nothing was signed; make a new signer in a new folder.") from None
        if not whole:
            raise SignerError(f"{self.nonce_path} holds no nonces. Nothing was signed; make a new signer in a new folder.")
        return last

    def last_nonce(self, key: Key) -> int:
        last = self.last_nonces()
        if key.public_key not in last:
            raise SignerError(f"{self.nonce_path} holds no nonce of the key {signed_intent.fingerprint(key.public_key)}. "
                              "Nothing was signed; make a new signer in a new folder.")
        return last[key.public_key]

    def take_nonce(self, key: Key) -> int:
        """``key``'s next nonce, on disk before it is answered. The caller holds :meth:`one_at_a_time`."""
        nonce = max(self.last_nonce(key) + 1, int(time.time() * 1000) * 1000)
        try:
            _write_nonces(self.nonce_path, {**self.last_nonces(), key.public_key: nonce})
        except OSError as exc:
            raise SignerError(f"{self.nonce_path} cannot be written ({type(exc).__name__}). Nothing was signed or "
                              "sent.") from None
        return nonce

    def write_keys(self, keys: tuple[Key, ...]) -> None:
        """``signer.json`` with these keys, replaced whole. The caller holds :meth:`one_at_a_time`."""
        _write_settings(self.folder / SETTINGS_FILE, self.settings, keys)


def _write_settings(path: Path, settings: Settings, keys: tuple[Key, ...]) -> None:
    secret_text.write_secret_file(path, json.dumps({**asdict(settings), "keys": [asdict(key) for key in keys]},
                                                   ensure_ascii=False, indent=2) + "\n")


def _write_nonces(path: Path, last: dict[str, int]) -> None:
    secret_text.write_secret_file(path, json.dumps({"last_nonce": last}, indent=2) + "\n")


def _write_sealed(path: Path, values: dict[str, str], passphrase: str) -> None:
    blob = secret_text.encrypt_secret_text(values, passphrase)
    secret_text.write_secret_file(path, json.dumps(blob, indent=2) + "\n")


def _moment(seconds: float | None) -> str | None:
    return None if seconds is None else datetime.fromtimestamp(seconds, timezone.utc).strftime(_MOMENT_FORMAT)


# --------------------------------------------------------------------------- #
# signer-init, signer-rotate, signer-show
# --------------------------------------------------------------------------- #
def init(folder: Path, request: dict[str, Any]) -> dict[str, Any]:
    """A new pair in ``folder``. A key is never overwritten: a folder that holds any part of a signer is refused."""
    _exact(request, INIT_FIELDS, "signer-init's request")
    settings = Settings(**_checked(request, "signer-init"))
    expires_at = _expiry(request["expires_at"], "signer-init")
    passphrase = _passphrase()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with FileLock(folder / NONCE_FILE):
        there = [name for name in (SETTINGS_FILE, SEALED_FILE, NONCE_FILE) if (folder / name).exists()]
        if there:
            raise SignerError(f"{folder} already holds a signer ({', '.join(there)}), and a key is never overwritten. "
                              "Name another folder; a person may have several keys, each in its own.")
        private_key, public_key = signed_intent.new_key_pair()
        _write_sealed(folder / SEALED_FILE, {"private_keys": json.dumps({public_key: private_key}), "client_info": "",
                                             "access_token": "", "expires_at": ""}, passphrase)
        _write_nonces(folder / NONCE_FILE, {public_key: 0})
        # Last: a folder with settings is a whole signer.
        _write_settings(folder / SETTINGS_FILE, settings, (Key(public_key, SIGNING, expires_at, _now(), None),))
    signer = Signer(folder)
    key = signer.signing_key()
    signer.private_key_of(key)
    return {"success": True, "command": "signer-init", "signer": str(folder), "public_key": public_key,
            "fingerprint": signed_intent.fingerprint(public_key), "expires_at": expires_at,
            "signing_key_add": _add_request(settings, key),
            "next_steps": [
                "The node's admin, on the node: save signing_key_add as key.json and run "
                "`dbabrain mcp signing-key-add @key.json`; the fingerprint it answers must be the one above.",
                f"Here: `dbabrain mcp signer-login --signer \"{folder}\"`."]}


def _add_request(settings: Settings, key: Key) -> dict[str, Any]:
    """The request the node's ``signing-key-add`` takes."""
    return {"user_id": settings.user_id, "public_key": key.public_key, "label": settings.label,
            "permission": "full_access", "expires_at": key.expires_at}


def _now() -> str:
    return str(_moment(time.time()))


async def rotate(signer: Signer, request: dict[str, Any]) -> dict[str, Any]:
    """A new pair, kept as ``pending``: the signing key goes on signing until :func:`activate`."""
    _exact(request, ("expires_at",), "signer-rotate's request")
    expires_at = _expiry(request["expires_at"], "signer-rotate")
    async with signer.one_at_a_time():
        keys, waiting = signer.keys(), signer.pending_key()
        if waiting is not None:
            raise SignerError(f"the key {signed_intent.fingerprint(waiting.public_key)} is waiting already, and the node "
                              "may hold it by now. signer-show shows its request again; once the node's admin has run it: "
                              "`dbabrain mcp signer-rotate --activate`.")
        private_key, public_key = signed_intent.new_key_pair()
        # The settings last: until they name it, the new key is in no list and signs nothing.
        signer.keep(private_keys=json.dumps({**signer.held().private_keys, public_key: private_key}))
        _write_nonces(signer.nonce_path, {**signer.last_nonces(), public_key: 0})
        pending = Key(public_key, PENDING, expires_at, _now(), None)
        signer.write_keys((*keys, pending))
        signer.private_key_of(pending)
    return {"success": True, "command": "signer-rotate", "signer": str(signer.folder), **pending.shown(),
            **_pending_request(signer, pending)}


def _pending_request(signer: Signer, pending: Key) -> dict[str, Any]:
    """The request the node's ``signing-key-rotate`` takes. The node gave the old key its id and only the node knows it,
    so that one value says what goes there. A node rotates a live key only: in an expired one's place the new key is
    added, with the request of ``signing-key-add``."""
    signing, user = signer.signing_key(), signer.settings.user_id
    old = signed_intent.fingerprint(signing.public_key)
    take = f"`dbabrain mcp signer-rotate --activate --signer \"{signer.folder}\"`"
    if signing.expired():
        return {"signing_key_add": _add_request(signer.settings, pending),
                "next_steps": [
                    f"The old key {old} has expired, and a node rotates only a live one: its admin adds the new key. On the "
                    "node: save signing_key_add as key.json and run `dbabrain mcp signing-key-add @key.json`; the "
                    f"fingerprint it answers must be {signed_intent.fingerprint(pending.public_key)}.",
                    f"Then here: {take}."]}
    return {"signing_key_rotate": {
                "signing_key_id": f"<the id `dbabrain mcp signing-key-list --user {user}` shows for the key {old}>",
                "public_key": pending.public_key, "expires_at": pending.expires_at},
            "next_steps": [
                "The node's admin, on the node: save signing_key_rotate as key.json, put the old key's signing_key_id in "
                "(it is the one value to fill in) and run `dbabrain mcp signing-key-rotate @key.json`; the fingerprint it "
                f"answers must be {signed_intent.fingerprint(pending.public_key)}.",
                f"Then here: {take}. Until then the old key signs, and from the admin's step to this one the node refuses "
                "it."]}


async def activate(signer: Signer) -> dict[str, Any]:
    """The pending key signs from here on, and the one before it never again: one file, replaced whole."""
    async with signer.one_at_a_time():
        keys, pending = signer.keys(), signer.pending_key()
        if pending is None:
            raise SignerError("no key is waiting to be taken into use - `dbabrain mcp signer-rotate REQUEST` makes one.")
        # Asked before the old key is given up: what cannot sign must not become the key that does.
        signer.private_key_of(pending)
        signer.last_nonce(pending)
        at = _now()
        signer.write_keys(tuple(replace(key, status=SIGNING) if key.status == PENDING
                                else replace(key, status=ROTATED, rotated_at=at) if key.status == SIGNING else key
                                for key in keys))
        after = signer.keys()
    old = next(key for key in keys if key.status == SIGNING)
    return {"success": True, "command": "signer-rotate", "signer": str(signer.folder),
            **signer.signing_key().shown(),
            "rotated": next(key.shown() for key in after if key.public_key == old.public_key)}


def show(folder: Path) -> dict[str, Any]:
    signer = Signer(folder)
    held, settings, keys, last = signer.held(), signer.settings, signer.keys(), signer.last_nonces()
    key, pending = signer.signing_key(), signer.pending_key()
    return {"success": True, "command": "signer-show", "signer": str(folder), **asdict(settings),
            "public_key": key.public_key, "fingerprint": signed_intent.fingerprint(key.public_key),
            "expires_at": key.expires_at, "expired": key.expired(),
            **({"note": signer.expired_sentence(key)} if key.expired() else {}),
            "last_nonce": signer.last_nonce(key), "app": APP_NAME, "client_id": held.client_id or None,
            "signed_in": held.signed_in(), "signed_in_until": _moment(held.expires_at) if held.access_token else None,
            "keys": [{**one.shown(), "last_nonce": last.get(one.public_key)} for one in keys],
            **(_pending_request(signer, pending) if pending is not None else {})}


# --------------------------------------------------------------------------- #
# signer-login
# --------------------------------------------------------------------------- #
def http_client(settings: Settings, auth: Any = None, before: Callable[[], None] | None = None) -> Any:
    """The one way this program reaches the MCP service, and the only place it reaches: each request is held to the
    configured server's own origin - so to https - whatever an answer names as the next address, and no redirect is
    followed. ``before`` is asked ahead of each request too."""
    import httpx2

    async def of_the_server(request: Any) -> None:
        _refuse_elsewhere(settings.server, "an address", str(request.url))
        if before is not None:
            before()

    return httpx2.AsyncClient(timeout=httpx2.Timeout(settings.timeout_seconds), auth=auth, follow_redirects=False,
                              event_hooks={"request": [of_the_server]})


def _refuse_elsewhere(server: str, what: str, address: str) -> None:
    """Refuse an ``address`` that is not of ``server``'s own origin - scheme, host and port. A service that sent the
    person to another company's sign-in would be handed the code that company gives them, and the verifier with it."""
    from urllib.parse import urlsplit

    def origin(text: str) -> tuple[Any, ...]:
        parts = urlsplit(text)
        return parts.scheme, parts.hostname, parts.port or 443, parts.username, parts.password

    try:
        own = origin(address) == origin(server)
    except ValueError:
        own = False
    if not own:
        raise SignerError(f"the MCP service named {what} that is not of {server}: {printable(address)[:200]}. Nothing was "
                          "opened or sent there, and nobody is signed in.")


def printable(text: str) -> str:
    """A text the service chose, fit for a terminal: one line, and no character that moves the cursor."""
    return "".join(one if one.isprintable() else "?" for one in text)


class _ComesBack:
    """The page on 127.0.0.1 the browser is sent back to: it takes one answer, on one path, and no other.

    ``state`` is compared here as well as in the SDK, so an answer to a sign-in this program did not begin is told from
    the service refusing. The page says the same whatever came: how it ended is said in the terminal."""

    def __init__(self, server: str) -> None:
        import http.server
        from urllib.parse import parse_qs, urlsplit

        self.server, self.expected_state = server, ""
        self.answer: dict[str, str] | None = None
        came_back, taking = self, threading.Lock()

        class Page(http.server.BaseHTTPRequestHandler):
            timeout = 10

            def do_GET(self) -> None:  # noqa: N802 - the library's name
                asked = urlsplit(self.path)
                if asked.path != CALLBACK_PATH:
                    return self._say(404, "Nothing here.")
                with taking:
                    if came_back.answer is not None:
                        return self._say(410, "This sign-in was already answered.")
                    came_back.answer = {name: values[0] for name, values in parse_qs(asked.query).items()}
                return self._say(200, "The sign-in came back to dbabrain signer. The terminal says how it ended; "
                                      "this page can be closed.")

            def _say(self, status: int, text: str) -> None:
                body = text.encode("utf-8")
                self.send_response(status)
                self.send_header("content-type", "text/plain; charset=utf-8")
                self.send_header("content-length", str(len(body)))
                self.send_header("cache-control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: Any) -> None:
                """Not said: the library's line carries the address, and the address carries the sign-in's code."""

        self._server = http.server.ThreadingHTTPServer((LOOPBACK, 0), Page)
        self._server.daemon_threads = True
        self.address = f"http://{LOOPBACK}:{self._server.server_address[1]}{CALLBACK_PATH}"

    def __enter__(self) -> _ComesBack:
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self._server.shutdown()
        self._server.server_close()

    async def begin(self, page: str) -> None:
        """The SDK's redirect handler: the page is printed and opened."""
        import webbrowser
        from urllib.parse import parse_qs, urlsplit

        import anyio.to_thread

        _refuse_elsewhere(self.server, "a sign-in page", page)
        self.expected_state = parse_qs(urlsplit(page).query).get("state", [""])[0]
        print(f"Sign in on this page (your browser opens it by itself):\n\n  {page}\n", file=sys.stderr, flush=True)
        await anyio.to_thread.run_sync(webbrowser.open, page)

    async def answered(self) -> Any:
        """The SDK's callback handler: the one answer, or a sentence."""
        import anyio
        from mcp.shared.auth import AuthorizationCodeResult

        with anyio.move_on_after(LOGIN_WAIT_SECONDS):
            while self.answer is None:
                await anyio.sleep(0.1)
        if self.answer is None:
            raise SignerError(f"the browser did not come back within {LOGIN_WAIT_SECONDS} s. Run signer-login again; if "
                              "the page said it does not know this client, the service has forgotten the app: run it "
                              "with --new-app.")
        state = self.answer.get("state", "")
        if not self.expected_state or not secrets.compare_digest(state.encode(), self.expected_state.encode()):
            raise SignerError("an answer came back that is not to this sign-in (its state is another one). It was not "
                              "used, and nobody is signed in; run signer-login again.")
        if "code" not in self.answer:
            why = re.sub(r"[^a-z_]", "", self.answer.get("error", ""))[:60]
            raise SignerError(f"the sign-in was not given ({why or 'no code came back'}).")
        return AuthorizationCodeResult(code=self.answer["code"], state=state, iss=self.answer.get("iss"))


class _Kept:
    """The SDK's token storage over the sealed file. It starts with no token, so the SDK signs in rather than trying the
    old one; the registration is the stored one, so the node's admin allows one client_id once - unless a new one is
    asked for."""

    def __init__(self, signer: Signer, *, new_app: bool) -> None:
        self.signer, self.new_app = signer, new_app
        self.registered_now = self.signed_in = False

    async def get_tokens(self) -> None:
        return None

    async def set_tokens(self, tokens: Any) -> None:
        ends = "" if tokens.expires_in is None else repr(time.time() + tokens.expires_in)
        self.signer.keep(access_token=tokens.access_token, expires_at=ends)
        self.signed_in = True

    async def get_client_info(self) -> Any:
        from mcp.shared.auth import OAuthClientInformationFull

        stored = "" if self.new_app else self.signer.held().client_info
        return OAuthClientInformationFull.model_validate_json(stored) if stored else None

    async def set_client_info(self, client_info: Any) -> None:
        # The service chose it, and the node's admin is given it inside a command to run.
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._~-]{0,199}", str(client_info.client_id or "")):
            raise SignerError("the MCP service registered this app under an id that is not one word of letters, digits "
                              "and . _ ~ -; it was not kept, and nobody is signed in.")
        self.signer.keep(client_info=client_info.model_dump_json(exclude_none=True))
        self.registered_now = True


def initialize_message(message_id: int) -> dict[str, Any]:
    """MCP's opening request, as this program: the handshake every version of a node's server answers."""
    from mcp_types.version import LATEST_HANDSHAKE_VERSION

    from dbabrain.lib.version import __version__

    return {"jsonrpc": "2.0", "id": message_id, "method": "initialize",
            "params": {"protocolVersion": LATEST_HANDSHAKE_VERSION, "capabilities": {},
                       "clientInfo": {"name": APP_NAME, "version": __version__}}}


@contextmanager
def _sdk_unsaid() -> Any:
    """The SDK logs a failed sign-in with its traceback, and the answer it could not read is quoted there - a token too.
    What went wrong is this program's to say."""
    logger, nowhere = logging.getLogger("mcp.client.auth"), logging.NullHandler()
    before = logger.propagate
    logger.addHandler(nowhere)
    logger.propagate = False
    try:
        yield
    finally:
        logger.propagate = before
        logger.removeHandler(nowhere)


async def _login(signer: Signer, new_app: bool) -> dict[str, Any]:
    import httpx2
    from mcp.client.auth import OAuthClientProvider, OAuthFlowError
    from mcp.shared.auth import OAuthClientMetadata

    settings, kept = signer.settings, _Kept(signer, new_app=new_app)

    def of_the_server() -> None:
        # Asked ahead of every request and of the page: the metadata names where each later step goes, and it is refused
        # whole, before the first of them.
        found = provider.context
        named = {} if found.oauth_metadata is None else {
            name: getattr(found.oauth_metadata, name) for name in
            ("issuer", "authorization_endpoint", "token_endpoint", "registration_endpoint")}
        for name, address in (("authorization server", found.auth_server_url), *named.items()):
            if address is not None:
                _refuse_elsewhere(settings.server, f"its {name.replace('_', ' ')}", str(address))

    async def begin(page_address: str) -> None:
        of_the_server()
        await page.begin(page_address)

    with _sdk_unsaid(), _ComesBack(settings.server) as page:
        provider = OAuthClientProvider(
            settings.endpoint,
            OAuthClientMetadata(client_name=APP_NAME, redirect_uris=[page.address], response_types=["code"],
                                grant_types=["authorization_code"], token_endpoint_auth_method="none"),
            kept, redirect_handler=begin, callback_handler=page.answered)
        try:
            async with http_client(settings, auth=provider, before=of_the_server) as http:
                answer = await http.post(settings.endpoint, json=initialize_message(1),
                                         headers={"accept": "application/json"})
        except OAuthFlowError as exc:
            # Its two kinds for a registration and a token exchange quote the service's answer; the plain one does not.
            status = re.search(r"\b[1-5]\d\d\b", str(exc))
            why = str(exc)[:300] if type(exc) is OAuthFlowError else \
                type(exc).__name__ + (f", HTTP {status.group()}" if status else "")
            raise SignerError(f"the sign-in at {settings.server} did not finish ({why}).") from None
        except (httpx2.HTTPError, httpx2.InvalidURL, ValueError) as exc:
            # A ValueError here is an answer the SDK could not read, and its text quotes that answer.
            if not kept.signed_in:
                raise SignerError(f"{settings.server} could not be asked ({type(exc).__name__}); nobody is signed "
                                  "in.") from None
            answer = None
    if not kept.signed_in:
        raise SignerError(f"{settings.server} asked for no sign-in (HTTP {answer.status_code}), so there is no token to "
                          "keep: is that the MCP service?")
    if answer is not None and answer.status_code in (401, 403):
        raise SignerError(f"{settings.server} signed you in and then refused the account (HTTP {answer.status_code}): "
                          "it is no account this service lets through. Sign in with the email the node ties to "
                          f"{settings.user_id}.")
    held = signer.held()
    return {"success": True, "command": "signer-login", "signer": str(signer.folder), "app": APP_NAME,
            "client_id": held.client_id, "registered_now": kept.registered_now,
            "signed_in_until": _moment(held.expires_at), "next_steps": _allow_steps(signer, held.client_id)}


def _allow_steps(signer: Signer, client_id: str) -> list[str]:
    """What the node asks of a call's app before anything else (``mcp.server._relayed_call``, in its order): where the
    sign-in's code went, the client_id the user's tie lists, the app's name in the user's ``allowed_apps`` - then the
    key. Once per client_id, not per sign-in."""
    settings = signer.settings
    return [
        f"The node's admin does these once, on the node, for user {settings.user_id} (the email you signed in with must "
        "be the one tied to that user):",
        f"redirect_hosts in data/mcp_tools.json lists \"{LOOPBACK}\" - this app signs in through its own machine.",
        f"`dbabrain mcp client-allow --user {settings.user_id} --client {client_id}` (a tie no app has called from yet "
        "lists the first one by itself).",
        f"`dbabrain mcp user-set` with \"{APP_NAME}\" among the user's allowed_apps.",
        f"`dbabrain mcp signing-key-add` with the key {signed_intent.fingerprint(signer.signing_key().public_key)} "
        "(`dbabrain mcp signer-show` here), if it is not there yet.",
    ]


# --------------------------------------------------------------------------- #
# The command line
# --------------------------------------------------------------------------- #
def add_arguments(subparsers: Any) -> None:
    """The signer's commands, added to ``dbabrain mcp``'s parser (for its --help) and to :func:`main`'s own."""
    helps = {
        "signer-init": "on a person's own machine: make their signing key (a JSON request, every field stated)",
        "signer-login": "sign that machine in at the MCP service (a browser opens)",
        "signer-rotate": "make the next signing key (a JSON request); --activate takes it into use once the node has it",
        "signer-show": "the signer's user, node, keys and fingerprints, and whether it is signed in",
        "signer-serve": "speak MCP over stdio and sign each call that changes something - what Claude starts",
    }
    for name in COMMANDS:
        command = subparsers.add_parser(name, help=helps[name])
        command.add_argument("--signer", help=f"the signer's folder; required unless {SIGNER_HOME_ENV_VAR} names it")
        if name == "signer-init":
            command.add_argument("request", help="one JSON object: inline, @file or - (stdin) - "
                                                 + ", ".join(INIT_FIELDS))
        if name == "signer-rotate":
            step = command.add_mutually_exclusive_group(required=True)
            step.add_argument("request", nargs="?", help='one JSON object: inline, @file or - (stdin) - {"expires_at": '
                                                         'null or "2027-06-30T00:00:00Z"}')
            step.add_argument("--activate", action="store_true",
                              help="the new key signs from now on and the old one never again - after the node's admin "
                                   "ran signing-key-rotate")
        if name == "signer-login":
            command.add_argument("--new-app", action="store_true",
                                 help="register again under a new client_id (the service forgot this one); the node's "
                                      "admin allows it again")


def main(argv: list[str]) -> int:
    """One of :data:`COMMANDS`. Exit 0 done, 1 refused, 2 a request that cannot be read or an SDK that is missing.
    ``signer-serve`` writes nothing but the protocol on stdout; the others answer one JSON object there."""
    parser = argparse.ArgumentParser(prog="dbabrain mcp", description=__doc__.split("\n\n", 1)[0])
    add_arguments(parser.add_subparsers(dest="command", required=True))
    args = parser.parse_args(argv)
    serving = args.command == "signer-serve"
    request: dict[str, Any] = {}
    if args.command in ("signer-init", "signer-rotate") and args.request is not None:
        try:
            request = read_json_request(args.request)
        except (OSError, ValueError) as exc:
            return _refused(args.command, str(exc), 2)
    try:
        folder = signer_folder(args.signer)
        if args.command == "signer-init":
            answer = init(folder, request)
        elif args.command == "signer-show":
            answer = show(folder)
        else:
            import anyio

            signer = Signer(folder)
            signer.held()
            if args.command == "signer-rotate":
                answer = anyio.run(activate, signer) if args.activate else anyio.run(rotate, signer, request)
            elif serving:
                from dbabrain.mcp import signer_serve

                anyio.run(signer_serve.serve, signer)
                return 0
            else:
                answer = anyio.run(_login, signer, args.new_app)
    except KeyboardInterrupt:
        return 0 if serving else 1
    except ImportError as exc:
        return _refused(args.command, f"it needs the MCP SDK: {install_hint('mcp')} ({exc})", 2)
    except SignerError as exc:
        return _refused(args.command, str(exc), 1)
    except OSError as exc:
        return _refused(args.command, str(exc), 1)
    print(json.dumps(answer, ensure_ascii=False, indent=1))
    return 0


def _refused(command: str, why: str, code: int) -> int:
    if command == "signer-serve":
        print(f"dbabrain mcp signer-serve: {printable(why)}", file=sys.stderr)
    else:
        print(json.dumps({"success": False, "command": command, "error": why}, ensure_ascii=False))
    return code
