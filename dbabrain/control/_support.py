"""Shared helpers for the dbabrain control app: paths, local docker exec, and the
SSH session used to drive the worker host from the master (PC).

The session is a :class:`dbabrain.lib.remote_host.RemoteHost` - every command and every file goes
through ``common.cli`` (``run-cmd``, ``push-file``, ``pull-file``). Until 0.24.0 it was a raw
paramiko client out of ``common.ssh``, which made ``control`` an app importing ``common`` (rules
R03). The helpers below kept their names, so the deploy reads as it did.

These were previously the standalone ``scripts/python/dbabrain_py`` helpers; they now
live inside the control app so the master-side operations follow the same package
layout as the other dbabrain apps.
"""

from __future__ import annotations

from dbabrain.lib.secret_text import resolve_key as resolve_store_key

import getpass
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from dbabrain.lib.config import DEFAULT_CONFIG_PATH, NodePortInvalid, load_config
from dbabrain.lib.node_role import NodeRoleNotDeclared
from dbabrain.lib.paths import TOOL_ROOT
from dbabrain.lib.remote_host import RemoteError, RemoteHost
from dbabrain.lib.secret_text import redact_key_arguments

# The project root, resolved once in dbabrain/lib/paths.py rather than re-derived here from
# __file__ — that idiom answers "where is my config" with "where is my code", which is only
# true for a checkout and the container. Kept under its own name because deploy.py and
# worker_data.py import it; it is an alias, not a second value.
DBABRAIN_ROOT = TOOL_ROOT
# dbabrain is a standalone repo root; keep REPO_ROOT as an alias so path resolution
# never escapes the project (was DBABRAIN_ROOT.parents[1] under the old repo/tools/dbabrain layout).
REPO_ROOT = DBABRAIN_ROOT
BUNDLE_DIR = DBABRAIN_ROOT / "deploy" / "dbabrain_deploy"
INIT_PY = DBABRAIN_ROOT / "dbabrain" / "lib" / "version.py"
IMAGE_TAR_NAME = "dbabrain_image.tar"
IMAGE_REPO = "dbabrain"
# Where the worker's tool root and its container are, as of 2026-09-16.
#
# **They moved together, and a stale default here does not fail — it lies.** The worker used to run
# a container built on the master and `docker load`ed from a tar, from another folder; since then it
# runs under `docker compose` from `/opt/dbabrain`. Measured the minute after that switch, with these
# constants still pointing at the old pair: `worker-status` answered `Exited (0)` — the worker
# reported **down** while it was collecting metrics normally under the new name, and
# `worker-pull-data-config` would have carried config back out of the retired folder into the next
# `--merge` deploy. The old container was removed on 2026-10-09; `/opt/db_ops` on that host still
# holds the live `backup/` and `containers/` folders, which are configuration's, not this code's.
DEFAULT_REMOTE_DIR = "/opt/dbabrain"
DEFAULT_CONTAINER = "dbabrain"

# The one directory under the deploy root that the deploy must never re-own: the lab DB
# containers keep their data and backup bind mounts here, owned by the database users inside
# them. See the note in control.deploy.copy_bundle.
CONTAINER_DATA_DIR_NAME = "containers"


# --------------------------------------------------------------------------- #
# Version (single source of truth: dbabrain/lib/version.py __version__)
# --------------------------------------------------------------------------- #
def read_version() -> str:
    text = INIT_PY.read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if not match:
        raise SystemExit(f"Could not read __version__ from {INIT_PY}")
    return match.group(1)


# --------------------------------------------------------------------------- #
# Local docker / shell
# --------------------------------------------------------------------------- #
def run_local(cmd: list[str], *, cwd: Path | None = None) -> None:
    printable = " ".join(cmd)
    print(f"$ {printable}", flush=True)
    result = subprocess.run(cmd, cwd=str(cwd) if cwd else None)
    if result.returncode != 0:
        raise SystemExit(f"Command failed (exit {result.returncode}): {printable}")


def require_docker() -> None:
    if shutil.which("docker") is None:
        raise SystemExit("docker not found on PATH. Install/Start Docker first.")


# --------------------------------------------------------------------------- #
# Cluster (read worker host etc. from config.json master/worker arrays)
# --------------------------------------------------------------------------- #
def _optional_config(config_path: str | Path | None):
    """config.json, or ``None`` where there is none to read - never ``None`` for a wrong role.

    A ``DBABRAIN_NODE_ROLE`` that is not a role fails the configuration, and these readers took that
    for "no configuration": ``worker-run`` answered *no worker node in config.json* (2026-12-02,
    while the role was required). The role is said, and nothing runs.
    """
    try:
        return load_config(config_path or DEFAULT_CONFIG_PATH)
    except (NodeRoleNotDeclared, NodePortInvalid) as exc:
        raise SystemExit(f"ERROR: {exc}") from exc
    except Exception:  # noqa: BLE001 - config is optional for the deploy commands.
        return None


def default_worker_host(config_path: str | Path | None = None) -> str | None:
    """First worker host from config.json, used as the default --host."""
    config = _optional_config(config_path)
    if config is None:
        return None
    for node in config.worker:
        if node.host:
            return node.host
    return None


def default_worker_user(config_path: str | Path | None = None) -> str | None:
    """First worker SSH user from config.json (``worker[].user``), used as the default --user."""
    config = _optional_config(config_path)
    if config is None:
        return None
    for node in config.worker:
        if node.user:
            return node.user
    return None


def worker_port(host: str | None, config_path: str | Path | None = None) -> int:
    """The SSH port of the worker node at ``host`` in config.json (``worker[].port``, 2.2.0); 22 when
    the node states none or the host is not a configured worker."""
    config = _optional_config(config_path)
    if config is None or not host:
        return 22
    node = next((n for n in config.worker if n.host == host), None)
    return node.port if node is not None else 22


def default_worker_password_ref(config_path: str | Path | None = None) -> str | None:
    """First worker SSH password ref from config.json (``worker[].password_ref``). The control
    app decrypts this from the secret store with the supplied key instead of prompting."""
    config = _optional_config(config_path)
    if config is None:
        return None
    for node in config.worker:
        if node.password_ref:
            return node.password_ref
    return None


def worker_nodes(config_path: str | Path | None = None) -> tuple:
    """Every worker node config.json names (``worker[]``) - empty when there is no config or no worker."""
    config = _optional_config(config_path)
    return tuple(config.worker) if config is not None else ()


def worker_proxies(config_path: str | Path | None = None) -> tuple:
    """The reverse proxy of each host that has one (``worker_proxy[]`` of config.json, 2.7.0.20) - empty
    when there is no config or it names none."""
    config = _optional_config(config_path)
    return tuple(config.worker_proxy) if config is not None else ()


def web_proxy_address() -> str:
    """``web.proxy_address`` of this tree's ``data/webhost_config.json`` - the address the consoles
    believe a forwarded client address from; ``""`` when the file, or the field, is not there.

    Read from the same file the console reads at its start, for the reason it reads it there: the proxy
    is written to stand at exactly the address the consoles trust, so the two are one field."""
    from dbabrain.lib import web_proxy
    from dbabrain.lib.json_io import load_json_file

    path = DBABRAIN_ROOT / "data" / "webhost_config.json"
    if not path.is_file():
        return ""
    block = (load_json_file(path) or {}).get("web") or {}
    return web_proxy.parse_proxy_address(block.get(web_proxy.PROXY_ADDRESS_FIELD), source=str(path))


def worker_login(host: str | None, config_path: str | Path | None = None) -> tuple[str | None, str | None]:
    """The SSH user and password ref the worker node at ``host`` states in config.json - ``(None, None)``
    when the host is not a configured worker; each is ``None`` where the node states none.

    Since 2.7.0.20 an estate may have two workers, and the second has its own login: ``--host`` naming it
    took the first worker's user and password ref, and reached the right machine with the wrong account.
    """
    config = _optional_config(config_path)
    node = next((n for n in config.worker if n.host == host), None) if config is not None and host else None
    if node is None:
        return None, None
    return (node.user or None), (node.password_ref or None)


# --------------------------------------------------------------------------- #
# Passwords / keys
# --------------------------------------------------------------------------- #
def resolve_password(password: str | None, *, host: str, user: str,
                     key_base64: str | None = None, key: str | None = None,
                     password_ref: str | None = None) -> str:
    """Resolve the SSH password. Order: explicit ``--password`` > the secret store
    (``password_ref`` decrypted with the supplied ``--key``/``--key-base64``) > prompt.
    This lets control commands authenticate with only ``--key-base64`` and no ``--password``."""
    if password:
        return password
    if password_ref:
        from dbabrain.lib import data_sources
        from dbabrain.lib.secret_text import SECRET_KEY_ENV_VAR, resolve_cli_key
        try:
            secret_key = resolve_cli_key(key, key_base64)
        except ValueError:
            secret_key = None
        # Fall back to the DBABRAIN_SECRET_KEY env the daemon exports to its children,
        # so a daemon-scheduled command works without --key-base64 in command_text.
        if not secret_key:
            secret_key = resolve_store_key() or None
        if secret_key:
            _STORE_KEY.append(secret_key)
            try:
                secrets = data_sources.load_secret_text(key=secret_key)
            except Exception as exc:  # noqa: BLE001 - wrong key etc.; fall back to prompt.
                print(f"Could not decrypt secret store ({exc}); falling back to prompt.", flush=True)
                secrets = {}
            value = secrets.get(password_ref)
            if value:
                print(f"SSH password resolved from secret '{password_ref}'.", flush=True)
                return value
            if secrets:
                print(f"Secret '{password_ref}' not found/empty; falling back to prompt.", flush=True)
    return getpass.getpass(f"SSH password for {user}@{host}: ")


# --------------------------------------------------------------------------- #
# SSH / file transfer, through common.cli
# --------------------------------------------------------------------------- #
def ssh_connect(host: str, user: str, password: str, port: int = 22) -> RemoteHost:
    """The worker host, reached through ``common.cli``. Nothing is opened here: each command and
    each transfer is its own session, so a login that fails says so on the first call.

    A worker node in ``config.json`` with a ``key_file`` is logged into with that key (1.0.0, 1.413:
    the worker's sshd takes no passwords); the password still rides along for ``sudo -S``.
    """
    from dbabrain.transport import common_cli

    key_file, key_passphrase = worker_key_login(host)
    print(f"Connecting to {user}@{host}:{port}{' (key)' if key_file else ''} ...", flush=True)
    return RemoteHost(host=host, username=user, password=password or "", port=port,
                      key_file=key_file, key_passphrase=key_passphrase,
                      call=common_cli.run_allowing_failure)


def worker_connect(host: str, user: str, password: str, port: int = 22, *, remote_dir: str,
                   passphrase: str | None = None) -> "RemoteHost":
    """:func:`ssh_connect`, for a command that reads or writes the worker's tool-root files: on a sealed
    worker (2.0.0) they go through its sealed tree - sealed on the way there, opened here on the way back
    (``control.sealed_worker``). The host itself for a worker that keeps them clear."""
    from dbabrain.control import sealed_worker

    client = ssh_connect(host, user, password, port)
    try:
        return sealed_worker.worker_host(client, remote_dir=remote_dir,
                                         passphrase=(lambda: passphrase) if passphrase else None)
    except BaseException:
        client.close()
        raise


#: The store passphrase a control command was given, kept for the key login of the same run: a
#: sealed key's passphrase is in the store (set by :func:`resolve_password`).
_STORE_KEY: list[str] = []


def remember_store_key(secret_key: str) -> None:
    """Keep the passphrase this control run was given, for the steps of the same run that need it."""
    if secret_key and secret_key not in _STORE_KEY:
        _STORE_KEY.append(secret_key)


def worker_key_login(host: str, config_path: str | Path | None = None) -> tuple[str, str]:
    """``(key path, passphrase)`` for the worker node at *host*, or ``("", "")`` for a password login."""
    config = _optional_config(config_path)
    if config is None:     # no config: a password login, as before
        return "", ""
    node = next((n for n in config.worker if n.host == host and n.key_file), None)
    if node is None:
        return "", ""
    from dbabrain.lib import data_sources

    from dbabrain.lib.cmd_access import is_key_name

    named = node.key_file
    # A bare name is a key in data/ssh_keys/; any other relative path is under the tool root (the master's
    # own key lives in secrets/ssh/), never under whatever folder the command was started in.
    if not Path(named).is_absolute() and not is_key_name(named):
        named = str(TOOL_ROOT / named)
    path = data_sources.resolve_ssh_key(named)
    store_key = (_STORE_KEY[-1] if _STORE_KEY else "") or resolve_store_key()
    secrets = data_sources.load_secret_text(key=store_key) if store_key else None
    return path, data_sources.key_passphrase(path, secrets=secrets)


def _emit(text: str, *, err: bool = False) -> None:
    """Write remote output to the console without crashing on characters the console
    encoding cannot represent. A Windows master runs a cp1252 console, but remote output
    (compose YAML, a BOM, Vietnamese text) is UTF-8; a bare print() then raises
    UnicodeEncodeError and aborts the whole worker-run. Encode to the console's own
    encoding with errors='replace' so unrepresentable characters become '?' instead."""
    stream = sys.stderr if err else sys.stdout
    encoding = getattr(stream, "encoding", None) or "utf-8"
    stream.write(text.encode(encoding, "replace").decode(encoding, "replace"))
    stream.flush()


def ssh_run(client: RemoteHost, command: str, *, sudo: bool = False,
            check: bool = True, quiet: bool = False) -> int:
    """Run one shell line on the worker and show what it printed; the exit code is returned.

    ``sudo`` runs it as root through ``sudo -S``, the login's own password on stdin - never on the
    remote argv. The output arrives when the command ends rather than as it is written: the price
    of going through ``run-cmd``, visible on a long ``docker load`` and nowhere else.
    """
    # Shown, never run, with its passphrases hidden: an operator types `--key-base64 <key>` or
    # `-e DBABRAIN_SECRET_KEY="$(echo <key> | base64 -d)"` into a remote line, and this echo and the
    # failure message below printed it back in clear (0.27.0 item 1.92).
    shown = redact_key_arguments(command)
    if not quiet:
        _emit(f"[remote] $ {'sudo ' if sudo else ''}{shown}\n")
    try:
        result = client.run(command, sudo=sudo)
    except RemoteError as exc:
        raise SystemExit(redact_key_arguments(str(exc))) from exc
    if not quiet:
        if result.stdout:
            _emit(result.stdout if result.stdout.endswith("\n") else result.stdout + "\n")
        if result.stderr.strip():
            _emit(result.stderr if result.stderr.endswith("\n") else result.stderr + "\n", err=True)
    if check and result.exit_code != 0:
        raise SystemExit(f"Remote command failed (exit {result.exit_code}): {shown}")
    return result.exit_code


def ssh_capture(client: RemoteHost, command: str) -> tuple[int, str, str]:
    """Run a remote command and return (exit_code, stdout, stderr) without printing."""
    try:
        result = client.run(command)
    except RemoteError as exc:
        raise SystemExit(str(exc)) from exc
    return result.exit_code, result.stdout, result.stderr


def sftp_put_tree(client: RemoteHost, local_dir: Path, remote_dir: str) -> None:
    """Every file under ``local_dir`` to the same place under ``remote_dir``, said as it lands."""
    files = [p for p in Path(local_dir).rglob("*") if p.is_file()]
    total = len(files)
    done = [0]

    def _report(local: Path, _remote: str) -> None:
        done[0] += 1
        rel = local.relative_to(local_dir).as_posix()
        print(f"  [{done[0]}/{total}] {rel} ({local.stat().st_size / (1024 * 1024):.1f} MB)", flush=True)

    try:
        client.put_tree(Path(local_dir), remote_dir, on_file=_report)
    except RemoteError as exc:
        raise SystemExit(str(exc)) from exc


def sftp_get(client: RemoteHost, remote_path: str, local_path: Path) -> None:
    try:
        client.get(remote_path, local_path)
    except RemoteError as exc:
        raise SystemExit(str(exc)) from exc


def sftp_put_files(client: RemoteHost, pairs, *, on_file=None) -> None:
    """Upload named files, creating the directories above them.

    The counterpart of :func:`sftp_put_tree` for a push that names its files instead of a
    directory. The small ones travel as one tar, not a transfer each: a whole ``assets/`` push is a
    few hundred small files. Every transfer is hash-checked at both ends, so a truncated one raises
    here rather than leaving the worker holding half a config file that parses as valid JSON right
    up to where it stops.
    """
    try:
        client.put_files(pairs, on_file=on_file)
    except RemoteError as exc:
        raise SystemExit(str(exc)) from exc
