"""A worker's files sealed at rest: one ``age`` file for one file (2.0.0).

The rule: *the master may be unencrypted, for DBA and DevOps to run it; on the worker the json files,
the data, the secrets, even the sql, py, metric sql files must all be encrypted.* This module is the
format and the rules - pure, like the rest of ``lib``; ``pyrage`` is imported where it is used.

**The tree.** Beside the clear tree a node keeps ``sealed/`` - ``sealed/data/sql_commands.json.age``
for ``data/sql_commands.json``, one sealed file for one clear one. A deploy of one file stays one
file, and a diff is still per file, made where the files are opened (the master).

**A sealed file** is ``age`` (X25519) for every recipient in the tree's manifest, holding one JSON
line - the format, the file's path in the tree, its SHA-256, size and mode - then the file's bytes,
any bytes: a ``.sql``, a ``.py``, the ``bin/`` executable. Opening holds the bytes to the SHA-256
and the path to the name it was opened under, so a sealed file moved to another name is refused,
not read as that other file.

**The manifest**, ``sealed/sealed_tree.json``, is public: the format, the ref in the node's secret
store holding the tree's private age identity (the passphrase stays the one secret that opens
everything), the identity's public half, and at least one **recovery** recipient whose private half
the operator keeps off every machine - as the certificate vault's files (``lib.vault_file``). A lost
passphrase does not lose the files: ``age -d -i recovery.key``, then drop the first line.

**What is sealed**: ``config.json``, everything under ``data/`` and ``assets/``, and the runtime
outputs that must outlive a restart (instance bundles, evidence) - except the secret store, which
the passphrase opens directly and which must open before anything else can.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Mapping, Sequence

from dbabrain.lib import errors
# A sealed file is named as an encrypted backup is: one age suffix, defined once.
from dbabrain.lib.repository_keys import SUFFIX
from dbabrain.lib.vault_file import check_identity, check_recipient

FORMAT = "dbabrain-sealed-file/1"
TREE_FORMAT = "dbabrain-sealed-tree/1"
#: The sealed tree's folder, under the tool root.
TREE_DIR = "sealed"
#: The tree's manifest, inside ``TREE_DIR``: public halves and a ref, no secret.
MANIFEST_NAME = "sealed_tree.json"
#: The store ref of a tree's private identity unless its manifest names another.
DEFAULT_IDENTITY_REF = "WORKER_DATA_AGE_IDENTITY"

#: Files of the tool root that are sealed. Not ``runtime/node_identity`` (a name, no secret) nor the report
#: pages' inventory (``runtime/reports/``, beside dated copies and pages that hold the same):
#: ``runtime/`` stays on the disk - the worker's held 20 GB of report pages on 2026-12-02, and its
#: certificate vault files, SLA months and claims must outlive a restart.
SEALED_FILES = ("config.json",)
#: Folders of the tool root whose every file is sealed.
SEALED_FOLDERS = ("data/", "assets/", "runtime/instance_bundles/", "runtime/evidence/")
#: Never in the tree: opened by the passphrase itself, before any identity can be.
NOT_SEALED = ("data/encrypted_secret_text.json",)

_REF = re.compile(r"^[A-Z][A-Z0-9_]{2,127}$")


class SealedTreeError(errors.ConfigError):
    """A manifest, a path or a sealed file is not what it must be."""


@dataclass(frozen=True)
class Manifest:
    #: The store ref holding the tree's private identity (``AGE-SECRET-KEY-1...``).
    identity_ref: str
    #: The identity's public half - what a writer seals to, without the store.
    recipient: str
    #: The offline recovery keys' public halves - at least one.
    recovery_recipients: tuple[str, ...]

    @property
    def recipients(self) -> tuple[str, ...]:
        """Everyone a file is sealed for: the tree's own identity first, then the recovery keys."""
        return (self.recipient, *self.recovery_recipients)

    def document(self) -> dict[str, Any]:
        return {"format": TREE_FORMAT, "identity_ref": self.identity_ref, "recipient": self.recipient,
                "recovery_recipients": list(self.recovery_recipients)}


def check_ref(value: Any) -> str:
    ref = str(value or "").strip()
    if not _REF.match(ref):
        raise SealedTreeError(f"identity_ref {value!r} is not a secret ref (UPPER_CASE letters, digits, _)")
    return ref


def parse_manifest(raw: Any) -> Manifest:
    """A tree's manifest, every field checked; a refusal names the field."""
    if not isinstance(raw, Mapping):
        raise SealedTreeError(f"{MANIFEST_NAME} is a JSON object")
    if raw.get("format") != TREE_FORMAT:
        raise SealedTreeError(f"{MANIFEST_NAME}: format {raw.get('format')!r} is not {TREE_FORMAT!r}")
    recovery = raw.get("recovery_recipients")
    if not isinstance(recovery, list) or not recovery:
        raise SealedTreeError(f"{MANIFEST_NAME}: recovery_recipients is a list of at least one age1... key - "
                              "the operator's offline key, so a lost passphrase does not lose the files")
    return Manifest(identity_ref=check_ref(raw.get("identity_ref")), recipient=check_recipient(raw.get("recipient")),
                    recovery_recipients=tuple(check_recipient(item) for item in recovery))


def check_relative(value: Any) -> str:
    """A path in the tool root, ``/``-separated, inside it; refused when it could point anywhere else."""
    text = str(value or "").strip()
    if not text or "\\" in text or text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise SealedTreeError(f"path {value!r} is a path inside the tool root, with / (e.g. data/sql_commands.json)")
    parts = PurePosixPath(text).parts
    if any(part in {"..", "."} for part in parts) or text.endswith("/"):
        raise SealedTreeError(f"path {value!r} names a file inside the tool root, with no . or .. in it")
    return "/".join(parts)


def in_scope(relative: str) -> bool:
    """Whether a worker keeps this file of its tool root sealed."""
    path = check_relative(relative)
    if path in NOT_SEALED:
        return False
    return path in SEALED_FILES or any(path.startswith(folder) for folder in SEALED_FOLDERS)


def sealed_relative(relative: str) -> str:
    """``data/x.json`` -> ``sealed/data/x.json.age``; a path out of scope is refused by name."""
    path = check_relative(relative)
    if not in_scope(path):
        raise SealedTreeError(f"{path} is not sealed: the tree holds {', '.join(SEALED_FILES)} and the files under "
                              f"{', '.join(SEALED_FOLDERS)} - not {', '.join(NOT_SEALED)}")
    return f"{TREE_DIR}/{path}{SUFFIX}"


def clear_relative(sealed: str) -> str:
    """``sealed/data/x.json.age`` -> ``data/x.json``."""
    path = check_relative(sealed)
    prefix = f"{TREE_DIR}/"
    if not path.startswith(prefix) or not path.endswith(SUFFIX) or len(path) <= len(prefix) + len(SUFFIX):
        raise SealedTreeError(f"{path} is not a sealed file of the tree ({prefix}...{SUFFIX})")
    return path[len(prefix):-len(SUFFIX)]


def _age():
    from dbabrain.lib.repository_keys import age

    return age()


def seal(data: bytes, *, relative: str, recipients: Sequence[str], mode: int | None = None) -> bytes:
    """``data`` - the file at ``relative`` - sealed for every recipient."""
    if not recipients:
        raise SealedTreeError("nothing is sealed for no one: the manifest names the recipients")
    header = {"format": FORMAT, "path": check_relative(relative), "sha256": hashlib.sha256(data).hexdigest(),
              "size": len(data), "mode": None if mode is None else int(mode) & 0o7777}
    pyrage, x25519 = _age()
    keys = [x25519.Recipient.from_str(check_recipient(item)) for item in recipients]
    return pyrage.encrypt(json.dumps(header, sort_keys=True).encode("utf-8") + b"\n" + bytes(data), keys)


def open_sealed(blob: bytes, identity: str, *, relative: str) -> tuple[bytes, dict[str, Any]]:
    """``(the file's bytes, its header)``; refused when it is not the file named ``relative`` or not whole."""
    pyrage, x25519 = _age()
    try:
        plain = pyrage.decrypt(bytes(blob), [x25519.Identity.from_str(check_identity(identity))])
    except Exception as exc:  # noqa: BLE001 - pyrage's errors are its own types; said as one refusal.
        raise SealedTreeError(f"{relative}: does not open with the tree's identity ({type(exc).__name__}: {exc})") from exc
    line, newline, data = plain.partition(b"\n")
    try:
        header = json.loads(line.decode("utf-8")) if newline else None
    except ValueError:
        header = None
    if not isinstance(header, dict) or header.get("format") != FORMAT:
        raise SealedTreeError(f"{relative}: opens, but is not a {FORMAT} file")
    expected = check_relative(relative)
    if header.get("path") != expected:
        raise SealedTreeError(f"{relative}: holds {header.get('path')!r} - a sealed file under another name is "
                              "never read as this one")
    if header.get("size") != len(data) or header.get("sha256") != hashlib.sha256(data).hexdigest():
        raise SealedTreeError(f"{relative}: its bytes do not match the SHA-256 and size it was sealed with")
    return data, header


# --------------------------------------------------------------------------- #
# The tree on a node (2.0.0): opened into memory at unlock, written through
# --------------------------------------------------------------------------- #
#: Set on a sealed node (the worker's compose file): the sealed tree's folder. The tool root is its parent;
#: ``data/``, ``assets/`` and ``runtime/`` there are ``tmpfs`` mounts the tree is opened into.
SEALED_TREE_ENV_VAR = "DBABRAIN_SEALED_TREE"
#: Kept in the tree as they are: already sealed by the passphrase, and needed before any identity is open.
RAW_FILES = ("data/encrypted_secret_text.json",)
#: The tool root's folders that hold clear files on a sealed node - each must be a ``tmpfs``. ``runtime/``
#: itself is the host's disk; only the folders of it the tree keeps, and the one ``config.json`` opens into,
#: are memory mounted inside it.
CLEAR_FOLDERS = ("data", "assets", "runtime/sealed_open", "runtime/instance_bundles", "runtime/evidence")
#: A file whose place in the tool root is not in memory: ``config.json`` sits in the image's folder (the
#: container's layer on the host's disk), so it is opened into ``runtime/`` and its place is a link to it.
OPENED_ELSEWHERE = {"config.json": "runtime/sealed_open/config.json"}


def tree_from_env(environ: Mapping[str, str] | None = None):
    """The sealed tree this node keeps, or ``None`` on a node that keeps its files clear (a master)."""
    import os
    from pathlib import Path

    value = str((os.environ if environ is None else environ).get(SEALED_TREE_ENV_VAR, "") or "").strip()
    return Path(value) if value else None


def is_transient(relative: str) -> bool:
    """A writer's temp file or lock beside a file - never sealed, never opened."""
    name = relative.rsplit("/", 1)[-1]
    return name.startswith(".") or name.endswith((".tmp", ".lock"))


def clear_path(tool_root, relative: str):
    """Where the clear file of ``relative`` is read and written on a sealed node."""
    return tool_root / OPENED_ELSEWHERE.get(relative, relative)


def relative_of(tool_root, path) -> str | None:
    """``path``'s name in the tree - ``None`` when it is not a file the tree keeps."""
    from pathlib import Path

    try:
        relative = Path(path).resolve().relative_to(Path(tool_root).resolve()).as_posix()
    except ValueError:
        return None
    for name, opened in OPENED_ELSEWHERE.items():
        if relative == opened:
            return name
    if is_transient(relative):
        return None
    if relative in RAW_FILES:
        return relative
    try:
        return relative if in_scope(relative) else None
    except SealedTreeError:
        return None


def _chown(path, owner) -> None:
    """``path`` given ``owner``'s uid and gid where this process may (root on Linux); a no-op elsewhere."""
    import os

    if os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() != 0:
        return
    try:
        os.chown(path, owner.st_uid, owner.st_gid)
    except OSError:
        pass


def write_bytes(path, data: bytes, *, mode: int) -> None:
    """``data`` at ``path`` whole or not at all: a temp file beside it, then a rename. Asked of the disk before this returns, the
    folder's names too (2.10): the sealed file is all that is left of a registration after a power cut. In memory (a ``tmpfs``,
    where the tree is opened) asking costs nothing."""
    import os
    import tempfile
    from pathlib import Path

    from dbabrain.lib.json_io import folder_to_disk

    # The owner of what it replaces, or of the nearest folder above: the worker's container writes as root,
    # and the master reads sealed/ over SSH as the host's login - a root 0600 file there stops deploy-code's
    # tar of the tree and every pull (the 2026-08-05 lesson, json_io.atomic_write_text).
    anchor = path
    while not anchor.exists() and anchor.parent != anchor:
        anchor = anchor.parent
    owner = anchor.stat()
    made = [folder for folder in (path.parent, *path.parent.parents) if not folder.exists()]
    path.parent.mkdir(parents=True, exist_ok=True)
    for folder in made:
        _chown(folder, owner)
    handle, name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(name, mode)
        _chown(Path(name), owner)
        os.replace(name, path)
    except BaseException:
        try:
            os.unlink(name)
        except OSError:
            pass
        raise
    for folder in (path.parent, *(new.parent for new in made)):
        folder_to_disk(folder)


def load_manifest(tree) -> Manifest:
    path = tree / MANIFEST_NAME
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SealedTreeError(f"{tree} has no {MANIFEST_NAME}: no sealed tree there "
                              "(dbabrain common.cli sealed-file {\"action\": \"init\", ...})") from None
    except ValueError as exc:
        raise SealedTreeError(f"{path} is not JSON: {exc}") from exc
    return parse_manifest(raw)


def seal_into(tree, relative: str, data: bytes, *, mode: int | None, manifest: Manifest | None = None) -> str:
    """``data`` as the tree's file for ``relative``; its SHA-256. A raw file is kept as it is."""
    if relative in RAW_FILES:
        write_bytes(tree / relative, data, mode=0o600)
    else:
        sealed_relative(relative)   # refuses a path the tree does not keep
        found = manifest or load_manifest(tree)
        write_bytes(tree / f"{relative}{SUFFIX}", seal(data, relative=relative, recipients=found.recipients, mode=mode),
                    mode=0o600)
    return hashlib.sha256(data).hexdigest()


def reseal(path, environ: Mapping[str, str] | None = None) -> str | None:
    """Write-through: on a sealed node, the file just written at ``path`` sealed into the tree at once.

    Called by the shared writer (``lib.json_io.atomic_write_text``) after every write; on a node with no
    tree, or for a file the tree does not keep, nothing happens. Sealing needs the manifest's public
    halves only - no passphrase, no broker. Returns the name sealed, or ``None``.
    """
    import os
    from pathlib import Path

    tree = tree_from_env(environ)
    if tree is None:
        return None
    relative = relative_of(tree.parent, path)
    if relative is None:
        return None
    clear = Path(path)
    seal_into(tree, relative, clear.read_bytes(), mode=os.stat(clear).st_mode & 0o7777)
    return relative


def forget(path, environ: Mapping[str, str] | None = None) -> str | None:
    """The other half of taking a file out on purpose: its sealed twin goes too, or the next start would open it again. ``path`` is the
    clear file, already gone. Returns the name forgotten, or ``None`` where there is no tree or the tree does not hold it."""
    from pathlib import Path

    tree = tree_from_env(environ)
    if tree is None:
        return None
    if Path(path).exists():
        raise SealedTreeError(f"{path} is still there: its sealed copy is not taken away under it")
    relative = relative_of(tree.parent, path)
    if relative is None or not (tree.parent / sealed_relative(relative)).is_file():
        return None
    (tree.parent / sealed_relative(relative)).unlink()
    return relative


def reseal_folder(folder, environ: Mapping[str, str] | None = None) -> list[str]:
    """Every file under ``folder`` written through, for a writer that lays down many files at once (an
    instance export). Nothing on a node with no tree."""
    from pathlib import Path

    if tree_from_env(environ) is None or not Path(folder).is_dir():
        return []
    return [name for name in (reseal(path, environ) for path in sorted(Path(folder).rglob("*"))
                            if path.is_file() and not path.is_symlink()) if name]


def tree_files(tree):
    """``(relative, path in the tree)`` for every file the tree keeps - sealed and raw."""
    found = []
    for raw in RAW_FILES:
        if (tree / raw).is_file():
            found.append((raw, tree / raw))
    for path in sorted(tree.rglob(f"*{SUFFIX}")):
        if path.is_file():
            found.append((path.relative_to(tree).as_posix()[:-len(SUFFIX)], path))
    return found


def clear_files(tool_root) -> list[str]:
    """Every file the tree keeps that is in the clear tree now - the backstop's walk."""
    names = []
    for relative in OPENED_ELSEWHERE:
        if clear_path(tool_root, relative).is_file():
            names.append(relative)
    for folder in (*SEALED_FOLDERS, *(name.rsplit("/", 1)[0] + "/" for name in RAW_FILES)):
        base = tool_root / folder.rstrip("/")
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if path.is_file() and not path.is_symlink():
                relative = relative_of(tool_root, path)
                if relative is not None and relative not in names:
                    names.append(relative)
    return names


def copy_raw_files(tree) -> list[str]:
    """Before unlock: the files kept as they are (the secret store) into the clear tree."""
    copied = []
    for relative, path in tree_files(tree):
        if relative in RAW_FILES:
            write_bytes(clear_path(tree.parent, relative), path.read_bytes(), mode=0o600)
            copied.append(relative)
    return copied


def open_one(tree, relative: str, identity: str) -> tuple[bytes, int]:
    """One file of the tree, opened: ``(bytes, mode)``. A raw file is read as it is."""
    path = tree / (relative if relative in RAW_FILES else f"{relative}{SUFFIX}")
    if relative in RAW_FILES:
        return path.read_bytes(), 0o600
    data, header = open_sealed(path.read_bytes(), identity, relative=relative)
    mode = header.get("mode")
    return data, (int(mode) & 0o777) if isinstance(mode, int) else 0o600


def put_clear(tool_root, relative: str, data: bytes, *, mode: int) -> None:
    """``relative``'s clear bytes at its place in memory; a file opened elsewhere (``config.json``)
    gets a link at its place - refused if a clear file is already there: that would be
    configuration on the container's layer, on the host's disk."""
    import os

    target = clear_path(tool_root, relative)
    write_bytes(target, data, mode=mode)
    if relative in OPENED_ELSEWHERE:
        place = tool_root / relative
        if place.is_symlink():
            if os.readlink(place) == str(target):
                return
            place.unlink()
        elif place.exists():
            raise SealedTreeError(f"{place} is a clear file on the container's disk; a sealed node keeps "
                                  f"{relative} only in memory - remove it")
        os.symlink(target, place)


def open_tree(tree, identity: str) -> dict[str, str]:
    """At unlock: every sealed file opened into the clear tree; ``{relative: sha256}`` of what was opened.
    The raw files are already in place (:func:`copy_raw_files`)."""
    tool_root = tree.parent
    opened: dict[str, str] = {}
    for relative, _path in tree_files(tree):
        data, mode = open_one(tree, relative, identity)
        if relative not in RAW_FILES:
            put_clear(tool_root, relative, data, mode=mode)
        opened[relative] = hashlib.sha256(data).hexdigest()
    return opened


def not_in_memory(tool_root, mounts_text: str) -> list[str]:
    """The clear tree's folders that are not a ``tmpfs`` mount (``/proc/mounts``): where clear files
    would land on a disk. A sealed node refuses to open its tree into them."""
    tmpfs = {fields[1] for fields in (line.split() for line in mounts_text.splitlines())
             if len(fields) > 2 and fields[2] == "tmpfs"}
    return [folder for folder in CLEAR_FOLDERS if str(tool_root / folder) not in tmpfs]


# --------------------------------------------------------------------------- #
# The worker's compose file, sealed (2.0.0)
# --------------------------------------------------------------------------- #
#: The tool root's binds a compose file has; a sealed worker drops the first three (:data:`DROPPED_BINDS`) -
#: its configuration and files live in the tree and in memory - and keeps ``./runtime``.
_CLEAR_BIND = re.compile(r"^(?P<indent>\s*)-\s*\./(?P<name>config\.json|data|assets|runtime):(?P<root>/\S+?)/"
                         r"(?P=name)(?::ro|:rw)?\s*$")
DROPPED_BINDS = ("config.json", "data", "assets")
#: Caps, not reservations: a tmpfs takes memory as it is filled (on 2026-12-02 the worker held data/ 3 MB,
#: assets/ 15 MB, instance bundles 0.7 MB, evidence 2.3 MB).
TMPFS_OPTIONS = {"data": "mode=0700,size=256m", "assets": "mode=0700,size=256m,exec",
                 "runtime/sealed_open": "mode=0700,size=16m", "runtime/instance_bundles": "mode=0700,size=512m",
                 "runtime/evidence": "mode=0700,size=256m", "runtime/output": "mode=0700,size=1g",
                 "runtime/metric_claims": "mode=0700,size=16m"}
#: Docker keeps what a container prints, in clear, under ``/var/lib/docker/containers`` for the container's whole
#: life (8.8 MB in nine hours - every daemon event line). On a sealed worker it is capped, so it holds the last
#: hours at most, like the day's own live log (*the old days sealed, today's may stay clear*); ``max-file`` 1
#: drops the older part instead of keeping it beside.
LOG_CAP = {"driver": "json-file", "max-size": "10m", "max-file": "1"}


def compose_is_sealed(text: str) -> bool:
    """Whether the compose file names the tree - in a setting, not in a comment that shows how."""
    return any(SEALED_TREE_ENV_VAR in line.split("#", 1)[0] for line in text.splitlines())


def compose_tool_root(text: str) -> str:
    """The tool root inside the container, as the compose file's bind of ``./data`` names it; ``""`` if none."""
    for line in text.splitlines():
        hit = _CLEAR_BIND.match(line)
        if hit and hit["name"] == "data":
            return hit["root"]
    return ""


def sealed_compose(text: str) -> str:
    """The worker's compose file with its tool root sealed: the clear binds of ``config.json``,
    ``data/`` and ``assets/`` replaced by the tree's bind, a ``tmpfs`` mount for each of
    :data:`CLEAR_FOLDERS` and ``DBABRAIN_SEALED_TREE``; ``./runtime`` stays bound. A file already sealed comes back as it is; one this cannot read for
    certain is refused, never half rewritten."""
    if compose_is_sealed(text):
        return text
    lines = text.splitlines()
    found = {}
    for number, line in enumerate(lines):
        hit = _CLEAR_BIND.match(line)
        if hit:
            if hit["name"] in found:
                raise SealedTreeError(f"the compose file binds ./{hit['name']} twice")
            found[hit["name"]] = (number, hit["indent"], hit["root"])
    missing = [name for name in DROPPED_BINDS if name not in found]
    if missing:
        raise SealedTreeError(f"the compose file has no bind of ./{', ./'.join(missing)} into the tool root: "
                              "it is not the worker layout this rewrites - seal it by hand (docker-compose.runtime.yml)")
    roots = {root for _n, _i, root in found.values()}
    if len(roots) != 1:
        raise SealedTreeError(f"the compose file binds into more than one tool root: {sorted(roots)}")
    root = roots.pop()
    first = min(found[name][0] for name in DROPPED_BINDS)
    item_indent = found["data"][1]
    unlock = [n for n, line in enumerate(lines) if re.match(r"^\s*-?\s*DBABRAIN_UNLOCK_FILE\s*[:=]", line)]
    if len(unlock) != 1:
        raise SealedTreeError("the compose file names DBABRAIN_UNLOCK_FILE "
                              f"{len(unlock)} times; a sealed worker starts locked, so it needs it once")
    volumes = [n for n in range(first, -1, -1) if re.match(r"^\s*volumes:\s*$", lines[n])]
    if not volumes:
        raise SealedTreeError("the compose file's binds are under no volumes: key")
    key_indent = re.match(r"^(\s*)", lines[volumes[0]]).group(1)
    if any(re.match(rf"^{key_indent}tmpfs:", line) for line in lines):
        raise SealedTreeError("the compose file already has a tmpfs: key - seal it by hand")
    env_line = lines[unlock[0]]
    env_indent = re.match(r"^(\s*)", env_line).group(1)
    tree_env = (f"{env_indent}- {SEALED_TREE_ENV_VAR}={root}/{TREE_DIR}" if env_line.strip().startswith("-")
                else f"{env_indent}{SEALED_TREE_ENV_VAR}: {root}/{TREE_DIR}")
    dropped = {found[name][0] for name in DROPPED_BINDS}
    for number in sorted(dropped):
        # The comment right above a dropped bind is about that bind: it goes with it.
        above = number - 1
        while above >= 0 and lines[above].strip().startswith("#") and above not in dropped:
            dropped.add(above)
            above -= 1
    out: list[str] = []
    for number, line in enumerate(lines):
        if number == volumes[0]:
            out.append(f"{key_indent}# A sealed worker (2.0.0): the clear tree in memory, opened at unlock.")
            out.append(f"{key_indent}tmpfs:")
            out.extend(f"{item_indent}- {root}/{name}:{TMPFS_OPTIONS[name]}" for name in CLEAR_FOLDERS + SCRATCH_FOLDERS)
        if number == first:
            out.append(f"{item_indent}# The sealed tree: the only copy of the configuration on this disk.")
            out.append(f"{item_indent}- ./{TREE_DIR}:{root}/{TREE_DIR}")
        if number in dropped:
            continue
        out.append(line)
        if number == unlock[0]:
            out.append(tree_env)
    return with_log_cap("\n".join(out) + ("\n" if text.endswith("\n") else ""))


# --------------------------------------------------------------------------- #
# Sealed in place (2.0.0): the folders too big for memory
# --------------------------------------------------------------------------- #
#: The first bytes of every age file - how a file sealed in place is told from a clear one.
AGE_MAGIC = b"age-encryption.org/v1\n"
IN_PLACE_FORMAT = "dbabrain-sealed-in-place/1"
#: Folders whose every file is sealed where it is (*seal all the reports*). The worker held 20 GB of report pages
#: there - no tmpfs holds that - and the web host opens a page when it is asked for. ``runtime/sla/`` holds the
#: closed months' availability per server: small, written once a month and read by the SLA page, so it is sealed
#: the same way rather than kept in memory and counted again at each start.
IN_PLACE_FOLDERS = ("runtime/reports/", "runtime/sla/")
#: A day the log handler archived (``logs/<name>_YYYYMMDD.log``) is sealed in place; the live ``<name>.log``
#: stays clear - the web console reads it, and a crash loses none of it.
_ARCHIVED_LOG = re.compile(r"^logs/[^/]+_\d{8}(\.[A-Za-z0-9]+)?$")
#: The output of a restore somebody started over MCP, a file a run (``<stamp>_<restore_id>.log``). Its name does not say that it has
#: ended, so it is sealed a day after its last line, when no process has it open (2.10): sealed under a restore that still runs, what the
#: restore says from then on would go into the file that was replaced. Until then it is clear, as the day's own logs are, for who follows it.
RUN_LOG_FOLDER = "logs/mcp_restores/"
RUN_LOG_STILL_SECONDS = 86400
#: Scratch folders that are a ``tmpfs`` on a sealed node and are never sealed: what is there is a task's output,
#: sent and done with.
#: ``runtime/metric_claims`` holds the collector's lock files: empty, named by server and category, and
#: held only by an open handle - nothing in them outlives the process, so they need no disk.
SCRATCH_FOLDERS = ("runtime/output", "runtime/metric_claims")


def in_place_scope(relative: str) -> bool:
    """Whether the file at ``relative`` (the tool root's path) is sealed where it is on a sealed node."""
    relative = str(relative).replace("\\", "/")
    if is_transient(relative):
        return False
    return bool(_ARCHIVED_LOG.match(relative)) or any(relative.startswith(folder) for folder in (*IN_PLACE_FOLDERS, RUN_LOG_FOLDER))


def still_written(path, relative: str) -> bool:
    """Whether somebody may still write into the file at ``relative``, a run's own output (:data:`RUN_LOG_FOLDER`). Every other file that
    is sealed in place is whole by its name."""
    import os
    import time

    if not str(relative).startswith(RUN_LOG_FOLDER):
        return False
    if os.stat(path).st_mtime > time.time() - RUN_LOG_STILL_SECONDS:
        return True
    from dbabrain.lib import process_liveness

    return process_liveness.has_open(path)


def in_place_names(tool_root):
    """``(path, relative)`` of every file under ``tool_root`` that is sealed in place - the report folders whole,
    the output of the restores started over MCP, and the archived days directly under ``logs/`` - each path as text.

    The daemon walks them every few seconds, tens of thousands of pages: with a ``Path`` made and taken apart for
    each file one walk was a second of CPU, on a standby node too. So a folder's name is worked out once and a
    file's is put after it."""
    import os

    for folder in (*IN_PLACE_FOLDERS, RUN_LOG_FOLDER):
        base = os.path.join(os.fspath(tool_root), *folder.strip("/").split("/"))
        for current, _dirs, files in os.walk(base):
            inside = current[len(base):].replace(os.sep, "/").strip("/")
            under = f"{folder}{inside}/" if inside else folder
            for name in sorted(files):
                relative = under + name
                if in_place_scope(relative):
                    yield os.path.join(current, name), relative
    try:
        entries = sorted(os.scandir(os.path.join(os.fspath(tool_root), "logs")), key=lambda entry: entry.name)
    except OSError:
        entries = []
    for entry in entries:
        relative = f"logs/{entry.name}"
        if entry.is_file(follow_symlinks=False) and in_place_scope(relative):
            yield entry.path, relative


def in_place_files(tool_root):
    """:func:`in_place_names`, each path a ``Path``."""
    from pathlib import Path

    for path, relative in in_place_names(tool_root):
        yield Path(path), relative


def is_sealed_head(head: bytes) -> bool:
    return bytes(head).startswith(AGE_MAGIC)


def file_is_sealed(path) -> bool:
    with open(path, "rb") as handle:
        return is_sealed_head(handle.read(len(AGE_MAGIC)))


class _Joined:
    """A reader of the header line, then the file - so the file is streamed into age, never held whole."""

    def __init__(self, head: bytes, handle) -> None:
        import io

        self._parts = [io.BytesIO(head), handle]

    def read(self, size: int = -1) -> bytes:
        chunks: list[bytes] = []
        wanted = size
        while self._parts and (wanted is None or wanted < 0 or wanted > 0):
            chunk = self._parts[0].read(wanted if wanted and wanted > 0 else -1)
            if not chunk:
                self._parts.pop(0)
                continue
            chunks.append(chunk)
            if wanted and wanted > 0:
                wanted -= len(chunk)
        return b"".join(chunks)

    def readinto(self, buffer) -> int:
        data = self.read(len(buffer))
        buffer[:len(data)] = data
        return len(data)

    def readable(self) -> bool:
        return True


def seal_in_place(path, *, relative: str, recipients: Sequence[str]) -> bool:
    """The file at ``path`` replaced by its sealed copy under the same name, its mode, owner and mtime kept;
    ``True`` when it was sealed now. ``False`` when it was already sealed, is gone, or changed while it was
    read (a writer is at it: the next pass takes it). Streamed - a log of gigabytes never sits in memory."""
    import os
    import secrets
    from pathlib import Path

    if not recipients:
        raise SealedTreeError("nothing is sealed for no one: the manifest names the recipients")
    path = Path(path)
    try:
        before = os.stat(path)
        if still_written(path, relative):
            return False
    except FileNotFoundError:
        return False
    pyrage, x25519 = _age()
    keys = [x25519.Recipient.from_str(check_recipient(item)) for item in recipients]
    # One writer's alone. The pid was the whole of it until two nodes of a host shared their pages:
    # each container's daemon is the same pid, each runs this pass over the one folder, and two sealers that
    # took the same page in the same pass wrote one temp file together - whose mix of two ciphertexts then
    # replaced the page. With a name of its own each replaces the page with a whole copy; the later one wins.
    temp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(8)}.sealing.tmp")
    header = json.dumps({"format": IN_PLACE_FORMAT, "path": str(relative).replace("\\", "/"),
                         "mode": before.st_mode & 0o7777, "size": before.st_size}, sort_keys=True).encode("utf-8") + b"\n"
    try:
        with open(path, "rb") as source:
            if is_sealed_head(source.read(len(AGE_MAGIC))):
                return False
            source.seek(0)
            with open(temp, "wb") as out:
                pyrage.encrypt_io(_Joined(header, source), out, keys)
                out.flush()
                os.fsync(out.fileno())
        os.chmod(temp, before.st_mode & 0o7777)
        _chown(temp, before)
        os.utime(temp, ns=(before.st_atime_ns, before.st_mtime_ns))
        now = os.stat(path)
        if (now.st_ino, now.st_mtime_ns, now.st_size) != (before.st_ino, before.st_mtime_ns, before.st_size):
            os.unlink(temp)
            return False
        os.replace(temp, path)
    except FileNotFoundError:
        _unlink_quietly(temp)
        return False
    except BaseException:
        _unlink_quietly(temp)
        raise
    return True


def _unlink_quietly(path) -> None:
    import os

    try:
        os.unlink(path)
    except OSError:
        pass


def open_in_place(blob: bytes, identity: str, *, name: str = "") -> tuple[bytes, dict[str, Any]]:
    """``(the file's bytes, its header)`` of a file sealed in place. A copy under another name opens as well
    (``report_archive`` copies a sealed page to its dated name); age itself refuses a file cut short."""
    import io

    pyrage, x25519 = _age()
    out = io.BytesIO()
    try:
        pyrage.decrypt_io(io.BytesIO(bytes(blob)), out, [x25519.Identity.from_str(check_identity(identity))])
    except Exception as exc:  # noqa: BLE001 - pyrage's errors are its own types; said as one refusal.
        raise SealedTreeError(f"{name or 'a file sealed in place'}: does not open with the tree's identity "
                              f"({type(exc).__name__}: {exc})") from exc
    line, newline, data = out.getvalue().partition(b"\n")
    try:
        header = json.loads(line.decode("utf-8")) if newline else None
    except ValueError:
        header = None
    if not isinstance(header, dict) or header.get("format") != IN_PLACE_FORMAT:
        raise SealedTreeError(f"{name or 'the file'}: opens, but is not a {IN_PLACE_FORMAT} file")
    if header.get("size") not in (None, len(data)):
        raise SealedTreeError(f"{name or 'the file'}: holds {len(data)} bytes, sealed with {header.get('size')}")
    return data, header


#: The tree's identity, once a reader in this process opened a file sealed in place - the RAM rule.
_NODE_IDENTITY: list[str] = []


def node_identity(tree=None) -> str:
    """This sealed node's tree identity, from its store (through the daemon's broker in a child)."""
    if _NODE_IDENTITY:
        return _NODE_IDENTITY[0]
    tree = tree if tree is not None else tree_from_env()
    if tree is None:
        raise SealedTreeError("a file sealed in place opens where the tree's identity is - the sealed node, or "
                              "the master through control.sealed_worker; this process is on neither")
    manifest = load_manifest(tree)
    # Asked of the daemon's broker, the one holder of the passphrase on a sealed node (the store's envelope is
    # in the tree as it is) - never read through the data folder: lib stays free of local state (R04's guard).
    from dbabrain.lib import secret_broker

    if not secret_broker.socket_path():
        raise SealedTreeError(f"a file sealed in place opens through the daemon's broker, and "
                              f"{secret_broker.SECRET_SOCKET_ENV_VAR} names none here")
    store = tree / RAW_FILES[0]
    try:
        envelope = json.loads(store.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise SealedTreeError(f"{store} cannot be read: {exc}") from exc
    identity = secret_broker.decrypt(envelope).get(manifest.identity_ref, "")
    if not identity:
        raise SealedTreeError(f"the store holds no {manifest.identity_ref}: a file sealed in place cannot be opened")
    _NODE_IDENTITY.append(identity)
    return identity


def read_opened(path) -> bytes:
    """``path``'s bytes, opened when it is sealed in place - every reader of a report or an archived log reads
    through this, so a page sealed by the daemon's pass reads as it was written. A clear file -
    any file on a master - is read as it is."""
    from pathlib import Path

    blob = Path(path).read_bytes()
    if not is_sealed_head(blob[:len(AGE_MAGIC)]):
        return blob
    return open_in_place(blob, node_identity(), name=str(path))[0]


def read_text_opened(path, *, encoding: str = "utf-8") -> str:
    return read_opened(path).decode(encoding)


def with_every_tmpfs(text: str) -> str:
    """A sealed compose file with every ``tmpfs`` mount this version needs: a worker sealed by an earlier one
    lacks the later ones (``runtime/output``), and ``deploy-code`` adds them - after the last
    ``tmpfs`` item, in its spelling. A file with nothing missing comes back as it is; a clear one is refused."""
    if not compose_is_sealed(text):
        raise SealedTreeError("the compose file names no sealed tree: seal the worker first (control seal-worker)")
    lines = text.splitlines()
    keys = [n for n, line in enumerate(lines) if re.match(r"^\s*tmpfs:\s*$", line)]
    if len(keys) != 1:
        raise SealedTreeError(f"the compose file has {len(keys)} tmpfs: keys; expected one")
    items = []
    for number in range(keys[0] + 1, len(lines)):
        stripped = lines[number].strip()
        if stripped.startswith("- "):
            items.append(number)
        elif stripped and not stripped.startswith("#"):
            break
    if not items:
        raise SealedTreeError("the compose file's tmpfs: list is empty")
    first = re.match(r"^(\s*)-\s*(\S+?)/(?:data|assets|runtime/\S+?):", lines[items[0]])
    root = next((hit.group(1) for hit in (re.match(r"^\s*-\s*(\S+?)/data:", lines[n]) for n in items) if hit), "")
    if not first or not root:
        raise SealedTreeError("the compose file's tmpfs: list names no tool root's data/ - fix it by hand")
    indent = first.group(1)
    mounted = [re.match(r"^\s*-\s*(\S+?):", lines[n]) for n in items]
    have = {hit.group(1)[len(root) + 1:] for hit in mounted if hit and hit.group(1).startswith(root + "/")}
    missing = [name for name in CLEAR_FOLDERS + SCRATCH_FOLDERS if name not in have]
    if not missing:
        return text
    added = [f"{indent}- {root}/{name}:{TMPFS_OPTIONS[name]}" for name in missing]
    out = lines[:items[-1] + 1] + added + lines[items[-1] + 1:]
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def with_log_cap(text: str) -> str:
    """A sealed compose file whose service keeps no more of its printed output than :data:`LOG_CAP` - a
    ``logging:`` key added after the ``tmpfs:`` list, at its indent. A service that already names a ``logging:``
    is the operator's choice and is left as it is (``worker-status`` says whether it is capped)."""
    if not compose_is_sealed(text):
        raise SealedTreeError("the compose file names no sealed tree: seal the worker first (control seal-worker)")
    lines = text.splitlines()
    keys = [n for n, line in enumerate(lines) if re.match(r"^\s*tmpfs:\s*$", line)]
    if len(keys) != 1:
        raise SealedTreeError(f"the compose file has {len(keys)} tmpfs: keys; expected one")
    key_indent = re.match(r"^(\s*)", lines[keys[0]]).group(1)
    if any(re.match(rf"^{key_indent}logging:", line) for line in lines):
        return text
    end = keys[0]
    item_indent = ""
    for number in range(keys[0] + 1, len(lines)):
        stripped = lines[number].strip()
        if stripped.startswith("- "):
            end = number
            item_indent = item_indent or re.match(r"^(\s*)", lines[number]).group(1)
        elif stripped and not stripped.startswith("#"):
            break
    step = item_indent[len(key_indent):] if len(item_indent) > len(key_indent) else "  "
    added = [f"{key_indent}# A sealed worker (2.0.0, plan S9): Docker keeps no more than the last hours of output.",
             f"{key_indent}logging:",
             f"{key_indent}{step}driver: {LOG_CAP['driver']}",
             f"{key_indent}{step}options:",
             *(f'{key_indent}{step}{step}{name}: "{LOG_CAP[name]}"' for name in ("max-size", "max-file"))]
    out = lines[:end + 1] + added + lines[end + 1:]
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")
