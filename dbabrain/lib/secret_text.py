"""Encrypted secret-text storage for dbabrain.

Secrets (DB passwords, the Telegram bot token, ...) are stored encrypted at
``data/encrypted_secret_text.json`` so the repo never contains plaintext
secrets. The encryption passphrase is supplied at runtime. Standalone CLIs can
receive ``--key``/``--key-base64`` directly or read ``DBABRAIN_SECRET_KEY``; the
app-command daemon forwards its CLI key argument to child app commands so they
decrypt on demand through this module without depending on daemon global state.

Encryption scheme: PBKDF2-HMAC-SHA256 derives a 32-byte key from the passphrase
and a random per-file salt; the secret JSON is then sealed with Fernet
(AES-128-CBC + HMAC). The on-disk file is a small JSON envelope:

    {
      "marker": "db_ops.secret_text.v1",
      "kdf": "pbkdf2_hmac_sha256",
      "iterations": 200000,
      "salt": "<base64>",
      "ciphertext": "<fernet-token>"
    }

The loader auto-detects encrypted vs. plaintext files, so a plaintext
``secret_text.json`` keeps working during migration.
"""

from __future__ import annotations

from dbabrain.lib import errors
import argparse
import base64
import binascii
import json
import os
import re
from contextlib import nullcontext
from functools import lru_cache
from pathlib import Path
from typing import Any

from dbabrain.lib.file_lock import FileLock

SECRET_KEY_ENV_VAR = "DBABRAIN_SECRET_KEY"
#: What every command says that needs the passphrase and was given none. It names the variable, which all of them read, and no flag:
#: half of them take none.
NO_PASSPHRASE = (f"No passphrase: the encrypted store is opened with ${SECRET_KEY_ENV_VAR}, which this process does not have. Set it in the shell "
                 "that runs this, or in what starts it.")
#: A path, never a value: where a daemon started without the passphrase waits for it to be handed
#: over in a file it reads once and removes (``dbabrain.jobs.unlock``, 1.0.0).
UNLOCK_FILE_ENV_VAR = "DBABRAIN_UNLOCK_FILE"
ENCRYPTED_SECRET_TEXT_FILENAME = "encrypted_secret_text.json"
SECRET_TEXT_FILENAME = "secret_text.json"

_ENCRYPTED_MARKER = "db_ops.secret_text.v1"
_PBKDF2_ITERATIONS = 200_000
_SALT_BYTES = 16


def _crypto():
    """Import cryptography lazily so the package is only required when secrets
    are actually encrypted/decrypted."""
    try:
        from cryptography.fernet import Fernet, InvalidToken
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise errors.NotConfigured(
            "The 'cryptography' package is required for encrypted secret text. "
            "Install it with: pip install cryptography"
        ) from exc
    return Fernet, InvalidToken, hashes, PBKDF2HMAC


@lru_cache(maxsize=32)
def _derive_fernet_key(passphrase: str, salt: bytes, iterations: int) -> bytes:
    """The key of one envelope: 200,000 rounds of PBKDF2, 66 ms of CPU on a worker, and the same answer each time.

    Kept for the process, which holds the passphrase as long: the scheduler opens the secret store for the password of
    every connection it makes, several a pass, and spent more on this than on all it read. A store that is sealed again
    has a new salt, so it is a new key; a passphrase that opens nothing is refused by the ciphertext, never from here."""
    from dbabrain.lib.secret_broker import BROKER_KEY

    if passphrase == BROKER_KEY:
        # The stand-in is routed to the daemon before it gets here; a key derived from it would
        # seal a store that opens nowhere.
        raise errors.Refused("the secret broker's stand-in is not a passphrase and seals nothing")
    _, _, hashes, PBKDF2HMAC = _crypto()
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iterations)
    return base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8")))


def encrypt_secret_text(secrets: dict[str, Any], key: str, *, iterations: int = _PBKDF2_ITERATIONS) -> dict[str, Any]:
    """Encrypt a secrets dict into the on-disk envelope structure.

    With the broker's stand-in for a key (:func:`resolve_key` on a worker, 2.0.0) the daemon seals
    it: this process never holds the passphrase."""
    if not key:
        raise errors.NotConfigured(NO_PASSPHRASE)
    if not isinstance(secrets, dict):
        raise TypeError("secrets must be a dict.")
    from dbabrain.lib import secret_broker

    if key == secret_broker.BROKER_KEY:
        return secret_broker.encrypt(secrets, iterations=iterations)
    Fernet, _, _, _ = _crypto()
    salt = os.urandom(_SALT_BYTES)
    fernet = Fernet(_derive_fernet_key(key, salt, iterations))
    payload = json.dumps(secrets, ensure_ascii=False).encode("utf-8")
    token = fernet.encrypt(payload)
    return {
        "marker": _ENCRYPTED_MARKER,
        "kdf": "pbkdf2_hmac_sha256",
        "iterations": iterations,
        "salt": base64.b64encode(salt).decode("ascii"),
        "ciphertext": token.decode("ascii"),
    }


def decrypt_secret_text(blob: dict[str, Any], key: str) -> dict[str, str]:
    """Decrypt an on-disk envelope back into a {name: secret} mapping.

    With the broker's stand-in for a key the daemon opens it (2.0.0)."""
    if not key:
        raise errors.NotConfigured(NO_PASSPHRASE)
    from dbabrain.lib import secret_broker

    if key == secret_broker.BROKER_KEY:
        return secret_broker.decrypt(blob)
    Fernet, InvalidToken, _, _ = _crypto()
    try:
        salt = base64.b64decode(str(blob["salt"]))
        iterations = int(blob.get("iterations", _PBKDF2_ITERATIONS))
        token = str(blob["ciphertext"]).encode("ascii")
    except (KeyError, ValueError, TypeError) as exc:
        raise errors.InvalidConfig(f"Malformed encrypted secret text envelope: {exc}") from exc
    try:
        plaintext = Fernet(_derive_fernet_key(key, salt, iterations)).decrypt(token)
    except InvalidToken as exc:
        raise errors.InvalidConfig("Failed to decrypt secret text: wrong key or corrupted file.") from exc
    data = json.loads(plaintext.decode("utf-8"))
    if not isinstance(data, dict):
        raise errors.InvalidConfig("Decrypted secret text is not a JSON object.")
    return {str(name): str(value) for name, value in data.items()}


def is_encrypted_blob(data: Any) -> bool:
    return isinstance(data, dict) and data.get("marker") == _ENCRYPTED_MARKER and "ciphertext" in data


#: The passphrase held by THIS process and nowhere else - the worker's daemon, after it was handed
#: over (:func:`hold_key`). Never exported: its children ask the broker instead.
_HELD_KEY: list[str] = []


def hold_key(key: str) -> None:
    """Keep ``key`` in this process's memory for :func:`resolve_key`, and out of its environment.

    The daemon used to write it into ``os.environ``, where every child inherited it and
    ``/proc/<pid>/environ`` showed it (2.0.0)."""
    _HELD_KEY.clear()
    if key:
        _HELD_KEY.append(str(key))
    os.environ.pop(SECRET_KEY_ENV_VAR, None)


def passphrase_in_process() -> str:
    """The passphrase itself, if this process has it - held or in its environment; never the
    broker's stand-in. For the daemon, which serves the broker with it."""
    return _HELD_KEY[-1] if _HELD_KEY else os.environ.get(SECRET_KEY_ENV_VAR, "")


def resolve_key(explicit_key: str | None = None) -> str:
    """The key to seal and open with: the explicit argument, the key this process holds
    (:func:`hold_key`), the environment - and on a node with a secret broker, its stand-in
    (:data:`dbabrain.lib.secret_broker.BROKER_KEY`), which the daemon seals and opens with. Empty
    when there is none of them.

    Every reader of the passphrase asks here; none reads ``DBABRAIN_SECRET_KEY`` itself, or a node
    with a broker would find nothing and stop (``tests/lib/test_the_passphrase_is_held_by_the_daemon_alone.py``).
    """
    if explicit_key:
        return str(explicit_key)
    if _HELD_KEY:
        return _HELD_KEY[-1]
    from_env = os.environ.get(SECRET_KEY_ENV_VAR, "")
    if from_env:
        return from_env
    from dbabrain.lib import secret_broker

    return secret_broker.BROKER_KEY if secret_broker.socket_path() else ""


def decode_key_base64(key_base64: str) -> str:
    """Decode a UTF-8 passphrase supplied as base64 text."""
    try:
        return base64.b64decode(str(key_base64), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError) as exc:
        raise ValueError("--key_base64 must be valid base64-encoded UTF-8 text.") from exc


def resolve_cli_key(key: str | None = None, key_base64: str | None = None) -> str | None:
    """Resolve CLI key arguments, accepting either plaintext or base64."""
    if key and key_base64:
        raise ValueError("Use only one of --key or --key_base64.")
    if key_base64:
        return decode_key_base64(key_base64)
    return key


def set_key_env(key: str | None, key_base64: str | None = None) -> None:
    """Export the key so spawned child processes (e.g. daemon app commands)
    inherit it. No-op when key is empty.

    On a node with a secret broker it is held in this process instead (:func:`hold_key`): the
    children it starts ask the broker, and nothing exports the passphrase (2.0.0)."""
    resolved_key = resolve_cli_key(key, key_base64)
    if not resolved_key:
        return
    from dbabrain.lib import secret_broker

    if secret_broker.socket_path():
        hold_key(str(resolved_key))
    else:
        os.environ[SECRET_KEY_ENV_VAR] = str(resolved_key)


def add_key_argument(parser: Any, *, inherited: bool = False) -> None:
    """Add the standard ``--key`` / ``--key-base64`` arguments to an argparse parser.

    ``inherited=True`` is for a shared ``parents=[...]`` parser whose owner **also** registers
    these flags at the top level. argparse applies a subparser's defaults *after* the top-level
    parse, so a plain ``default=None`` on the inherited copy silently overwrites a
    ``--key-base64`` that was given before the subcommand — turning a correct command line into
    "No decryption key provided". ``SUPPRESS`` leaves the attribute untouched when the flag is
    absent, so whichever level actually supplied it wins.

    A parser built with ``inherited=True`` may leave the attribute unset, so its ``main`` must
    read the value with ``getattr(args, "key", None)`` rather than ``args.key``.
    """
    default = argparse.SUPPRESS if inherited else None
    parser.add_argument(
        "--key",
        default=default,
        help=(
            "Passphrase to decrypt data/encrypted_secret_text.json. "
            f"Falls back to the {SECRET_KEY_ENV_VAR} environment variable."
        ),
    )
    parser.add_argument(
        "--key-base64",
        "--key_base64",
        dest="key_base64",
        default=default,
        help=(
            "Base64-encoded UTF-8 passphrase to decrypt data/encrypted_secret_text.json. "
            "Use this instead of --key when the passphrase contains shell-sensitive characters."
        ),
    )


#: A passphrase flag and its value: `--key x`, `--key-base64=x`, `--key_base64 "x y"`. Only these
#: three names - `--key-file` or `--keyring` is not one.
_KEY_FLAG = re.compile(r"""(?P<name>--key(?:[-_]base64)?)(?P<sep>=|\s+)(?P<value>"[^"]*"|'[^']*'|\S+)""")
#: The passphrase variables, only when assigned: `-e DBABRAIN_SECRET_KEY` alone passes the caller's
#: value without naming it, and the word after it is not the key.
_KEY_VARIABLE = re.compile(
    r"""\b(?P<name>DBABRAIN_SECRET_KEY|DBABRAIN_KEY_BASE64)=(?P<value>"[^"]*"|'[^']*'|\S+)""")


def redact_key_arguments(text: str) -> str:
    """``text`` - a command line about to be shown - with every passphrase it carries hidden.

    The value after ``--key`` / ``--key-base64`` / ``--key_base64``, and the value assigned to
    ``DBABRAIN_SECRET_KEY`` or ``DBABRAIN_KEY_BASE64``, quoted values whole: the upgrade procedure's
    ``-e DBABRAIN_SECRET_KEY="$(echo <base64 key> | base64 -d)"`` carries the key inside the quotes.
    ``worker-run`` echoed such lines verbatim, the key in clear on the master's console and in any
    log of the session (until 0.27.0).
    """
    text = _KEY_FLAG.sub(lambda match: f"{match['name']}{match['sep']}***", str(text))
    return _KEY_VARIABLE.sub(lambda match: f"{match['name']}=***", text)


def load_secret_text_file(path: str | Path, *, key: str | None = None) -> dict[str, str]:
    """Load one secret-text file. Auto-detects encrypted vs. plaintext JSON.
    Returns {} when the file does not exist."""
    path = Path(path)
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8-sig") as file:
        raw = json.load(file)
    if is_encrypted_blob(raw):
        return decrypt_secret_text(raw, resolve_key(key))
    if isinstance(raw, dict):
        return {str(name): str(value) for name, value in raw.items()}
    raise errors.InvalidConfig(f"Secret text file must be a JSON object: {path}")


def load_secret_text(data_dir: str | Path, *, key: str | None = None) -> dict[str, str]:
    """Load secrets from ``<data_dir>/encrypted_secret_text.json``.

    Encrypted-only by design: there is NO fallback to a plaintext file. A wrong
    or missing key raises (it never silently degrades). A missing encrypted file
    returns {} so a not-yet-provisioned environment fails later with a clear
    "password ref not found" rather than here."""
    return load_secret_text_file(Path(data_dir) / ENCRYPTED_SECRET_TEXT_FILENAME, key=key)


def write_secret_file(path: Path, text: str) -> None:
    """The one way a secret file is written: atomic replace, a new file created 0600, an existing
    one keeping its mode and owner (`json_io.atomic_write_text`).

    ``write_text`` truncates first - a crash mid-write leaves an empty store - and creates by the
    umask, 0644: the plaintext source of every credential, readable by anyone on the host. The
    deploy's secret merge still wrote both that way.
    """
    from dbabrain.lib.json_io import atomic_write_text

    atomic_write_text(path, text, private=True)


def set_secret_text(data_dir: str | Path, ref: str, value: str, *, key: str | None = None,
                    overwrite: bool = False) -> bool:
    """Store ``value`` under ``ref`` - :func:`_set_secret_text_locked`, under the store's lock."""
    path = Path(data_dir) / ENCRYPTED_SECRET_TEXT_FILENAME
    with FileLock(path):
        return _set_secret_text_locked(data_dir, ref, value, key=key, overwrite=overwrite)


def _set_secret_text_locked(data_dir: str | Path, ref: str, value: str, *, key: str | None = None,
                            overwrite: bool = False) -> bool:
    """Store ``value`` under ``ref`` in ``<data_dir>/encrypted_secret_text.json``.

    The whole store is decrypted, updated and re-encrypted with the same passphrase, so the
    file on disk stays a single encrypted blob — a new secret never lands in plaintext.
    Returns True when the store was written; False when ``ref`` already holds that exact value.
    Refuses to overwrite a *different* value unless ``overwrite`` is set: a lab password typo
    must not silently replace a production credential that happens to share the ref.
    """
    ref = str(ref or "").strip()
    if not ref:
        raise errors.InvalidRequest("Secret ref must not be empty.")
    if not str(value or ""):
        raise errors.Refused(f"Refusing to store an empty secret for {ref}.")

    resolved_key = resolve_key(key)
    path = Path(data_dir) / ENCRYPTED_SECRET_TEXT_FILENAME
    secrets = load_secret_text_file(path, key=resolved_key)
    existing = secrets.get(ref)
    if existing == value:
        return False
    if existing is not None and not overwrite:
        raise errors.Refused(
            f"Secret ref '{ref}' already exists with a different value. "
            "Choose another ref, or pass overwrite=True to replace it."
        )

    secrets[ref] = str(value)
    blob = encrypt_secret_text(secrets, resolved_key)
    write_secret_file(path, json.dumps(blob, indent=2, ensure_ascii=False) + "\n")
    return True


def set_secret_everywhere(data_dir: str | Path, ref: str, value: str, *,
                          key: str | None = None, plaintext_store: str | Path | None = None,
                          overwrite: bool = True) -> bool:
    """Store one secret in the encrypted store **and** in the plaintext source that regenerates it.

    Writing only the encrypted blob looks complete and is silently undone: ``control.cli deploy``
    regenerates ``data/encrypted_secret_text.json`` from the gitignored
    ``secrets/secret_text.json`` before it ships, so a ref that exists only in the encrypted copy
    disappears at the next deploy — and the failure surfaces later, as an authentication error on
    a node nobody was looking at.

    ``plaintext_store`` that does not exist is not an error: the worker carries the encrypted store
    only, and a write there is meant to be picked up by ``worker-pull-data-config --merge-secrets``
    rather than to have a local source to update.

    Returns True when the encrypted store changed.
    """
    resolved_dir = Path(data_dir)
    written = set_secret_text(resolved_dir, ref, value, key=key, overwrite=overwrite)

    plain_path = Path(plaintext_store) if plaintext_store else None
    if plain_path is not None and plain_path.exists():
        with FileLock(plain_path):
            plain = json.loads(plain_path.read_text(encoding="utf-8"))
            if plain.get(ref) != value:
                plain[ref] = value
                write_secret_file(plain_path, json.dumps({name: plain[name] for name in sorted(plain)},
                                                          indent=2, ensure_ascii=False) + "\n")
                written = True
    return written


def remove_secret_text(data_dir: str | Path, ref: str, value: str, *, key: str | None = None,
                       plaintext_store: str | Path | None = None) -> dict[str, bool]:
    """Take ONE secret out of the encrypted store - and out of the plaintext source, where it is there.

    The rule: *one secret at a time, and the value must match*. The caller states the value it removes;
    a store holding anything else under ``ref`` is refused and nothing is written - so a ref named by
    mistake, or one rotated since, is never taken away on a name alone. Every place is checked before
    any is written: a mismatch in the plaintext source leaves the encrypted store as it was too.

    The plaintext source is held to the same value because ``control.cli deploy`` regenerates the
    encrypted store from it: a secret removed only from the encrypted copy comes back at the next
    deploy. A ref in neither place is refused (nothing to remove is not a removal).

    Returns ``{"removed": <from the encrypted store>, "plaintext_removed": <from the source>}``.
    """
    ref = str(ref or "").strip()
    if not ref:
        raise errors.InvalidRequest("Secret ref must not be empty.")
    if not str(value or ""):
        raise errors.Refused(f"Refusing to remove {ref} without its value: the value is what proves the ref.")
    resolved_key = resolve_key(key)
    path = Path(data_dir) / ENCRYPTED_SECRET_TEXT_FILENAME
    plain_path = Path(plaintext_store) if plaintext_store else None
    # Both held for the whole check-then-write: the value checked is the value removed.
    with FileLock(path), (FileLock(plain_path) if plain_path is not None else nullcontext()):
        secrets = load_secret_text_file(path, key=resolved_key)
        plain: dict[str, Any] | None = None
        if plain_path is not None and plain_path.exists():
            plain = json.loads(plain_path.read_text(encoding="utf-8-sig"))
        in_store = ref in secrets
        in_plain = plain is not None and ref in plain
        if not in_store and not in_plain:
            raise errors.Refused(f"{ref} is in neither the encrypted store nor the plaintext source; nothing removed.")
        if in_store and secrets[ref] != value:
            raise errors.Refused(f"{ref} in the encrypted store holds a different value; nothing removed.")
        if in_plain and str(plain[ref]) != value:
            raise errors.Refused(f"{ref} in the plaintext source ({plain_path}) holds a different value; "
                                 "nothing removed.")
        if in_store:
            del secrets[ref]
            blob = encrypt_secret_text(secrets, resolved_key)
            write_secret_file(path, json.dumps(blob, indent=2, ensure_ascii=False) + "\n")
        if in_plain:
            del plain[ref]
            write_secret_file(plain_path, json.dumps({name: plain[name] for name in sorted(plain)},
                                                      indent=2, ensure_ascii=False) + "\n")
    return {"removed": in_store, "plaintext_removed": in_plain}


def rekey_secret_text(text: str, *, old_key: str, new_key: str) -> tuple[str, int]:
    """The encrypted store in *text* sealed again with *new_key*: ``(new text, number of secrets)``.

    Opened with *old_key* (a wrong one raises and nothing is made), sealed with a fresh salt, and the
    result opened again with *new_key* and compared secret by secret before it is answered - the
    caller writes only what is already proven (1.0.0). No old copy is kept.
    """
    if not old_key or not new_key or old_key == new_key:
        raise ValueError("an old and a different new passphrase are both required")
    blob = json.loads(text)
    if not is_encrypted_blob(blob):
        raise errors.InvalidConfig("not an encrypted secret store")
    secrets = decrypt_secret_text(blob, old_key)
    sealed = json.dumps(encrypt_secret_text(secrets, new_key), indent=2) + "\n"
    if decrypt_secret_text(json.loads(sealed), new_key) != secrets:
        raise errors.InvalidConfig("the store sealed with the new passphrase does not read back the same")
    return sealed, len(secrets)


def rekey_secret_text_file(path: str | Path, *, old_key: str, new_key: str) -> int:
    """:func:`rekey_secret_text` on a file, under the store's lock, written whole (0600 kept)."""
    path = Path(path)
    with FileLock(path):
        sealed, count = rekey_secret_text(path.read_text(encoding="utf-8-sig"), old_key=old_key, new_key=new_key)
        write_secret_file(path, sealed)
        if decrypt_secret_text(json.loads(path.read_text(encoding="utf-8")), new_key) is None:
            raise errors.InvalidConfig(f"{path} does not open with the new passphrase after it was written")
    return count


def encrypt_secret_text_file(source: str | Path, dest: str | Path, key: str) -> int:
    """Encrypt the plaintext ``source`` JSON into the encrypted ``dest`` file.

    ``source`` is a flat ``{ref: secret}`` JSON object (gitignored plaintext); ``dest`` is
    the committed ``encrypted_secret_text.json`` blob. The result is round-tripped before it
    is written, so a bad key or broken crypto library never produces an unreadable file.
    Returns the number of secrets encrypted.
    """
    if not key:
        raise errors.NotConfigured(NO_PASSPHRASE)
    source = Path(source)
    dest = Path(dest)
    if not source.exists():
        raise FileNotFoundError(f"Plaintext secret file not found: {source}")

    with source.open("r", encoding="utf-8-sig") as file:
        secrets = json.load(file)
    if not isinstance(secrets, dict):
        raise errors.InvalidConfig(f"Secret file must be a JSON object: {source}")
    # Keys beginning with `_` are commentary, not secrets. `secret_text.example.json` has used
    # `_notes` since it was written, but nothing enforced it — so the notes were encrypted into the
    # store as a secret named `_notes`, and the count reported one more secret than existed. Free
    # to fix and worth fixing: a file an operator has to hand-edit needs somewhere to put a
    # sentence, and that place should not become data.
    secrets = {
        str(name): value
        for name, value in secrets.items()
        if not str(name).startswith("_")
    }
    # A *secret* that is not a scalar means the file has the wrapped shape — `{"secrets": {...}}`
    # rather than a flat `{ref: secret}`. `str(value)` turned that into one secret named `secrets`
    # holding the repr of a dict, and reported "Encrypted 1 secret(s)": the first run then failed
    # two commands later at `Password ref not found`, naming a ref this file appears to define.
    # Checked after the `_` keys are dropped, because commentary is legitimately a list.
    for name, value in secrets.items():
        if isinstance(value, (dict, list)):
            raise errors.InvalidConfig(
                f"{source}: '{name}' holds an object, so this file is nested. It must be flat — "
                f'{{"REF_NAME": "the secret"}} — with one entry per reference that '
                f"users.json points at with password_ref."
            )
    secrets = {name: str(value) for name, value in secrets.items()}

    blob = encrypt_secret_text(secrets, key)
    if decrypt_secret_text(blob, key) != secrets:
        raise errors.OperationFailed("Round-trip verification failed; refusing to write output.")

    with FileLock(Path(dest)):
        write_secret_file(Path(dest), json.dumps(blob, ensure_ascii=False, indent=2) + "\n")
    return len(secrets)
