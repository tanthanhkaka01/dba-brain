"""Master-side helpers for the docker-db SRE feature.

Two operations, both reusing the existing control transport (paramiko SSH/SFTP,
same host/user/key resolution as every other control command):

* :func:`pull_data_config` — copy updated ``data/`` config files from the worker
  back to the master. The worker's ``data/`` is bind-mounted on the host at
  ``<remote-dir>/data``, so this is a plain SFTP fetch (no docker cp needed).
* :func:`create_db_docker_on_worker` — build a lab database on the worker's host through
  ``common.cli create-db-docker``, and register it here.
"""

from __future__ import annotations

from dbabrain.lib import errors
from dbabrain.lib.data_sources import REGISTRY_FILENAME  # noqa: F401 - one definition

import copy
import json
import os
import stat as stat_mod
import sys
import tempfile
from pathlib import Path, PurePath, PureWindowsPath
from typing import Any

from dbabrain.control._support import (
    DBABRAIN_ROOT,
    DEFAULT_CONTAINER,
    DEFAULT_REMOTE_DIR,
    ssh_connect,
    worker_connect,
)
from dbabrain.lib.json_io import atomic_write_text
from dbabrain.lib.paths import OPERATOR_ASSET_KINDS
from dbabrain.lib.secret_text import write_secret_file
from dbabrain.lib.data_files import known_names, pullable_names


# The worker's data/ is bind-mounted on the host under <remote-dir>/data.
DEFAULT_WORKER_DATA_PATH = f"{DEFAULT_REMOTE_DIR}/data"
DEFAULT_MASTER_DATA_PATH = str(DBABRAIN_ROOT / "data")
# Local plaintext source used to regenerate the encrypted store. It is gitignored
# and is never copied to the worker. Lives inside the tool (dbabrain/secrets/) so the
# tool is self-contained.
DEFAULT_PLAINTEXT_SECRET_PATH = str(DBABRAIN_ROOT / "secrets" / "secret_text.json")
# The worker's sql/ is bind-mounted on the host under <remote-dir>/sql.
DEFAULT_WORKER_SQL_PATH = f"{DEFAULT_REMOTE_DIR}/assets"
DEFAULT_MASTER_SQL_PATH = str(DBABRAIN_ROOT / "assets")
# Never pull the encrypted secret store back by default — master is its source of truth.
SECRET_FILES = frozenset({"encrypted_secret_text.json", "secret_text.json"})
SECRET_STORE_FILENAME = "encrypted_secret_text.json"
# Config files the worker may mutate at runtime (Telegram add-sql, etc.). These are
# pulled back with overwrite by the config-writeback preset so the master stays in sync.
WORKER_OWNED_CONFIG_FILES = ("sql_commands.json", "sql_targets.json", "app_commands.json")

# Config the worker *adds records to* at runtime, and the field(s) that identify one record.
# `deploy` unions these worker-side records into the master's copy before it builds the bundle,
# because the bundle overwrites the worker's data/ wholesale: without the merge, everything the
# bot registered since the last deploy is destroyed by the next one. That is not hypothetical —
# on 2026-07-31 a deploy silently deleted a SQL task an operator had just added through
# /spbot_add_sql, and the only reason it could be rebuilt was that its run history happened to
# record the resolved target.
#
# `telegram_groups`/`telegram_users` grow the same way: the bot writes every new chat and user it
# sees in getUpdates, with permissions defaulted off.
MERGED_ON_DEPLOY: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("sql_commands.json", "sql_commands", ("sql_id",)),
    ("sql_targets.json", "sql_targets", ("sql_id", "target_no")),
    ("telegram_groups.json", "telegram_groups", ("group_id",)),
    ("telegram_users.json", "telegram_users", ("user_id",)),
    # The SRE app's create-db-docker registers a lab database here, on the worker, by `id`.
    ("docker_db_connections.json", "docker_db_connections", ("id",)),
    # Nothing writes app_commands.json at runtime today; unioning it costs nothing and means a
    # future runtime writer does not silently lose entries before anyone notices.
    ("app_commands.json", "app_commands", ("app_command_id",)),
)

# Config the worker *edits in place* rather than appends to, and the exact leaf paths it owns.
# `/spbot_metric_toggle` is the only runtime writer of `db_instances.json`, and it touches only
# these four; everything else in a record (ip, port, credentials, cmd_access, service_name...) is
# master-owned inventory. A union by server_id alone would keep the master's record whole and
# throw the operator's toggle away — the file would look merged while the metric they switched
# off overnight came back on.
#
# The paths are leaves on purpose. `metrics` also holds `collector_env` and `severity_map`, which
# the toggle never writes; taking the worker's whole `metrics` object would revert those.
FIELD_MERGED_ON_DEPLOY: tuple[tuple[str, str, tuple[str, ...], tuple[tuple[str, ...], ...]], ...] = (
    (
        "db_instances.json", "db_instances", ("server_id",),
        (
            ("metrics", "enabled"),
            ("metrics", "disabled_collector_types"),
            ("metrics", "metric_overrides"),
            # Why and since when the two above are off: written by the same toggle, so owned with them.
            ("metrics", "off_notes"),
            ("report_policy", "disabled_metric_codes"),
        ),
    ),
)


class SecretMergeConflict(errors.Refused):
    """The same secret ref holds different values in stores being merged."""


class WorkerConfigUnreadable(errors.DbaBrainError, RuntimeError):
    """A worker config file exists but cannot be read, so the merge cannot honour it."""

    kind = errors.KIND_CONFIG


def _tool_root_of(folder: str) -> str:
    """The worker's tool root above its ``data/`` or ``assets/`` folder."""
    from pathlib import PurePosixPath

    return str(PurePosixPath(folder.rstrip("/")).parent)


def _remote_exists(client, remote: str) -> bool:
    """Is ``remote`` there at all? ``stat`` needs only directory search, not file read."""
    try:
        client.stat(remote)
        return True
    except IOError:
        return False


def _record_key(record: dict, fields: tuple[str, ...]) -> tuple:
    return tuple(str(record.get(field)) for field in fields)


def merge_record_lists(
    *, master: list[dict], worker: list[dict], key_fields: tuple[str, ...]
) -> tuple[list[dict], list[tuple], list[str]]:
    """Master's records, plus every worker record whose key the master does not have.

    **The master wins on a shared key, and that direction is deliberate.** A record present on
    both sides has usually been *edited* on the master (a schedule retuned, a group's
    `allow_command` raised from the 0 the bot writes for every chat it discovers); taking the
    worker's copy would revert that edit invisibly. A record only the worker has can only be an
    addition, so it is kept.

    What this does not do is merge *field by field* within a shared record. Two people editing
    the same target between deploys is a conflict, and quietly interleaving their fields would
    produce a row neither of them wrote.

    Returns ``(merged, added_keys, overridden_descriptions)``.

    The third value is the half that was missing. "Master wins" is the right rule and it was also
    completely silent: a `--merge` reported `+0 added / SAME` while discarding a worker record that
    differed, and the deploy that followed uploaded the master's copy over it. Measured on
    `sql_targets[29|1]`, a task deliberately `active: false` on the master because it writes to
    production and must only run where it is meant to — which is exactly the record whose override
    an operator needs to see named before it ships, not after the task stops running.
    """
    worker_by_key = {
        _record_key(item, key_fields): item for item in worker if isinstance(item, dict)
    }
    master_by_key = {
        _record_key(item, key_fields): item for item in master if isinstance(item, dict)
    }
    merged = list(master)
    added: list[tuple] = []
    overridden: list[str] = []
    for item in worker:
        if not isinstance(item, dict):
            continue
        key = _record_key(item, key_fields)
        counterpart = master_by_key.get(key)
        if counterpart is not None:
            if counterpart != item:
                # An empty note means every field that differs is per-node state, which is not an
                # override anybody needs told about.
                note = _override_note(counterpart, item)
                if note:
                    overridden.append(f"{'/'.join(key)}{note}")
            continue
        merged.append(item)
        master_by_key[key] = item
        added.append(key)
    return merged, added, overridden


#: Fields that differ between any two nodes **by design**, so a difference in one is not news.
#:
#: ``node_role`` is "THIS node's role, resolved per-node" (`config.py`), so it differs on every node
#: that has ever existed: the first live run of the override report printed nine OVERRIDE lines for
#: nine app commands, all of them `node_role` alone — master `worker` against a node's `all`. A
#: report that is nine-tenths inevitable is one whose reader learns to skip it, which is exactly what
#: this report exists to prevent, so a record differing *only* in these is not reported at all.
#:
#: This affects the REPORT only. The merge is unchanged: the master still wins the whole record, as
#: it always has.
PER_NODE_FIELDS: tuple[str, ...] = ("node_role",)


def _override_note(master_record: dict, worker_record: dict) -> str:
    """The fields the master is about to impose, or ``""`` when none of them is news.

    `active` is singled out rather than listed alphabetically among the rest because it is the only
    field whose override *stops something that is currently running*. Every other difference ships a
    changed configuration; this one ships a stopped job, and reading that out of a list of five
    field names is how it gets missed.
    """
    names = [name for name in dict.fromkeys(list(master_record) + list(worker_record))
             if master_record.get(name) != worker_record.get(name)
             and name not in PER_NODE_FIELDS]
    if not names:
        return ""
    stopping = (worker_record.get("active") is True and master_record.get("active") is False)
    shown = ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "")
    return f" ({shown}){' STOPS A JOB THAT IS ACTIVE ON THE WORKER' if stopping else ''}"


_MISSING = object()


def _get_path(record: dict, path: tuple[str, ...]):
    """The value at ``path``, or ``_MISSING`` — absent and ``None`` are not the same thing here."""
    node = record
    for part in path:
        if not isinstance(node, dict) or part not in node:
            return _MISSING
        node = node[part]
    return node


def _set_path(record: dict, path: tuple[str, ...], value) -> None:
    node = record
    for part in path[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child
    node[path[-1]] = value


def merge_records_by_field(
    *,
    master: list[dict],
    worker: list[dict],
    key_fields: tuple[str, ...],
    worker_owned_paths: tuple[tuple[str, ...], ...],
) -> tuple[list[dict], list[tuple], list[str]]:
    """Master's records with the worker's value applied at ``worker_owned_paths`` only.

    For records the master does not have, the worker's is taken whole (it can only be an
    addition). For shared records the master's copy is the base — its inventory fields are
    authoritative — and each worker-owned path is overlaid from the worker, because those paths
    hold decisions an operator made *on the worker* through the bot.

    A path the worker does not have is left as the master has it, so re-deploying a master that
    knows about a toggle the worker has since removed does not resurrect it as ``null``.

    Returns ``(merged, added_keys, changed_descriptions)``.
    """
    worker_by_key = {
        _record_key(item, key_fields): item for item in worker if isinstance(item, dict)
    }
    master_keys = {_record_key(item, key_fields) for item in master if isinstance(item, dict)}

    merged: list[dict] = []
    changed: list[str] = []
    for item in master:
        if not isinstance(item, dict):
            merged.append(item)
            continue
        key = _record_key(item, key_fields)
        counterpart = worker_by_key.get(key)
        if counterpart is None:
            merged.append(item)
            continue
        record = copy.deepcopy(item)
        for path in worker_owned_paths:
            worker_value = _get_path(counterpart, path)
            if worker_value is _MISSING:
                continue
            if _get_path(record, path) == worker_value:
                continue
            _set_path(record, path, copy.deepcopy(worker_value))
            changed.append(f"{'/'.join(key)}:{'.'.join(path)}")
        merged.append(record)

    added: list[tuple] = []
    for key, item in worker_by_key.items():
        if key in master_keys:
            continue
        merged.append(item)
        added.append(key)
    return merged, added, changed


def _detect_json_indent(text: str, default: int = 4) -> int:
    """The indent width the file already uses.

    These configs are hand-read and version-controlled, and they do not agree: `db_instances.json`
    is 1 space, the Telegram files 2, the SQL ones 4. Re-indenting one on a merge would turn a
    two-line change into a whole-file diff and bury what actually changed.
    """
    for line in text.splitlines()[1:]:
        stripped = line.lstrip(" ")
        if stripped and stripped != line:
            return len(line) - len(stripped)
    return default


def _write_json_atomic(path: Path, data: dict, *, indent: int = 4) -> None:
    # Through the one atomic writer, which keeps the replaced file's mode and owner: this copy made
    # every merged file 0600 and owned by whoever ran the deploy.
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=indent) + "\n")


def merge_worker_secrets(
    *,
    host: str,
    user: str,
    password: str | None,
    port: int = 22,
    key: str | None = None,
    from_worker_path: str = DEFAULT_WORKER_DATA_PATH,
    to_master_path: str | None = None,
    plaintext_secret_path: str | Path | None = None,
    dry_run: bool = False,
) -> str:
    """Union the worker's secret store into the master's, before a deploy ships the master's.

    `/spbot_create_db_docker` registers a new database password **on the worker**. A deploy then
    re-encrypts the master's plaintext source over the top and the ref is gone — the same loss
    that destroyed a bot-created SQL task on 2026-07-31, one layer down and harder to notice,
    because what breaks is a connection that used to work.

    Both master stores are written (encrypted **and** the plaintext source), or the very next
    ``_refresh_encrypted_secret_store`` would refuse over the merged refs (it never drops one).

    A ref that exists on both sides with **different values is a conflict**, not a merge:
    :class:`SecretMergeConflict` is raised and nothing is written. Guessing which side is current
    is how a production credential gets replaced by a lab password.
    """
    from dbabrain.lib.secret_text import resolve_key

    # Both stores are encrypted, so with no key there is nothing to compare and no way to write.
    # Skip loudly rather than abort: a deploy that ran fine before this step existed must keep
    # running, and the operator is told which refs are therefore unprotected.
    if not resolve_key(key):
        print("NOTE: no secret key given; skipping the worker secret merge. A ref created on "
              "the worker (e.g. by /spbot_create_db_docker) will be lost by this deploy. "
              "Re-run with --key-base64 to merge it.", flush=True)
        return "SKIPPED"

    to_master = Path(to_master_path or DEFAULT_MASTER_DATA_PATH)
    plaintext = Path(plaintext_secret_path or DEFAULT_PLAINTEXT_SECRET_PATH)
    local = to_master / SECRET_STORE_FILENAME
    remote = f"{from_worker_path.rstrip('/')}/{SECRET_STORE_FILENAME}"

    client = worker_connect(host, user, password, port, remote_dir=_tool_root_of(from_worker_path),
                            passphrase=resolve_key(key))
    try:
        print(f"# merge worker secrets {user}@{host}:{remote} -> {local}"
              f"{' (dry-run)' if dry_run else ''}", flush=True)
        try:
            client.stat(remote)
        except IOError:
            print("  MISSING  encrypted_secret_text.json (not on worker)", flush=True)
            return "MISSING"
        if not local.exists():
            print("  MISSING  encrypted_secret_text.json (not on master)", flush=True)
            return "MISSING"
        action = _merge_secret_store(
            client, remote=remote, local=local, key=key, dry_run=dry_run,
            plaintext=plaintext if plaintext.exists() else None,
        )
        print(f"  {action:<8} encrypted_secret_text.json", flush=True)
        return action
    finally:
        client.close()


def merge_worker_config(
    *,
    host: str,
    user: str,
    password: str | None,
    port: int = 22,
    from_worker_path: str = DEFAULT_WORKER_DATA_PATH,
    to_master_path: str | None = None,
    dry_run: bool = False,
) -> int:
    """Fold the worker's runtime config changes into the master's files.

    Run before the bundle is built, so a deploy ships *both* sides instead of overwriting the
    worker's away. Two kinds of file, because the worker changes them two different ways:

    * :data:`MERGED_ON_DEPLOY` — files the worker **appends records to**. Union by key; the
      master wins a shared key (see :func:`merge_record_lists`).
    * :data:`FIELD_MERGED_ON_DEPLOY` — files the worker **edits in place**. The master's record
      is the base, with the worker's value overlaid at the named leaf paths only (see
      :func:`merge_records_by_field`).

    Returns the number of records added *or* changed.
    """
    to_master = Path(to_master_path or DEFAULT_MASTER_DATA_PATH)
    client = worker_connect(host, user, password, port, remote_dir=_tool_root_of(from_worker_path))
    try:
        def read_source(name: str):
            remote = f"{from_worker_path.rstrip('/')}/{name}"
            try:
                with tempfile.TemporaryDirectory() as tmpdir:
                    worker_copy = Path(tmpdir) / name
                    client.get(remote, str(worker_copy))
                    return json.loads(worker_copy.read_text(encoding="utf-8-sig"))
            except IOError as exc:
                # A file that is *there but unreadable* is the dangerous case, and it used to
                # be indistinguishable from an absent one: both printed "not on worker", the
                # merge skipped, and the copy step then overwrote whatever the operator had
                # changed. That is how a `/spbot_metric_toggle` was lost on 2026-08-05 — the
                # container had rewritten the file as root 0600 and the master reads it as
                # tuser. Refuse instead: nothing is built or shipped yet, so stopping is free,
                # and continuing means destroying the very change this step exists to keep.
                if _remote_exists(client, remote):
                    raise WorkerConfigUnreadable(
                        f"{name} exists on the worker but could not be read over SFTP as this "
                        f"user ({exc}). Merging would skip it and the deploy would then "
                        f"overwrite it, losing whatever was changed on the worker. Fix the "
                        f"file's ownership/permissions on the worker and deploy again — "
                        f"`ls -l {remote}` shows who owns it."
                    ) from exc
                return None

        return merge_config_sources(
            read_source=read_source, to_master=to_master,
            source_label=f"{user}@{host}:{from_worker_path}", dry_run=dry_run)
    finally:
        client.close()


def merge_config_sources(
    *,
    read_source,
    to_master: Path,
    source_label: str,
    dry_run: bool = False,
) -> int:
    """The merge itself, over a reader — so a second transport reuses it instead of copying it.

    ``read_source(name)`` returns the parsed document, ``None`` when the source does not have the
    file, or raises :class:`WorkerConfigUnreadable` when it has it and cannot read it. Everything
    about *which* files merge and *how* stays in :data:`MERGED_ON_DEPLOY` and
    :data:`FIELD_MERGED_ON_DEPLOY`; a transport supplies bytes and nothing else.
    """
    total = 0
    print(f"# merge config {source_label} -> {to_master}"
          f"{' (dry-run)' if dry_run else ''}", flush=True)

    plans = [(name, key, fields, ()) for name, key, fields in MERGED_ON_DEPLOY]
    plans += [(name, key, fields, paths)
              for name, key, fields, paths in FIELD_MERGED_ON_DEPLOY]

    for name, list_key, key_fields, worker_owned_paths in plans:
        local = to_master / name
        worker_data = read_source(name)
        if worker_data is None:
            print(f"  MISSING  {name} (not on the source)", flush=True)
            continue
        if not local.exists():
            print(f"  MISSING  {name} (not on master)", flush=True)
            continue
        master_text = local.read_text(encoding="utf-8-sig")
        master_data = json.loads(master_text)
        master_records = list(master_data.get(list_key) or [])
        worker_records = list(worker_data.get(list_key) or [])

        # `changed` is the master being MODIFIED (a field merge overlays the worker's value);
        # `overridden` is the worker's copy being REFUSED. Opposite directions, so they are counted
        # and written differently: only `changed` is a change to the master.
        overridden: list[str] = []
        if worker_owned_paths:
            merged, added, changed = merge_records_by_field(
                master=master_records, worker=worker_records,
                key_fields=key_fields, worker_owned_paths=worker_owned_paths,
            )
        else:
            merged, added, overridden = merge_record_lists(
                master=master_records, worker=worker_records, key_fields=key_fields)
            changed = []

        # Reported whether or not anything else happened, and before the SAME short-circuit: a file
        # whose only news is "the master is about to overwrite three of the worker's records" used
        # to print SAME, which is how the news never reached anybody.
        for note in overridden:
            print(f"  OVERRIDE {name}: master keeps {note}", flush=True)

        if not added and not changed:
            # Not SAME when an override was just printed for this same file. Nine OVERRIDE lines
            # followed by `SAME app_commands.json` is what the first run of this actually produced,
            # and `SAME` reads as "no differences" — the opposite of the nine lines above it.
            if overridden:
                print(f"  KEPT     {name}: nothing to carry back; the master's copy stands",
                      flush=True)
            else:
                print(f"  SAME     {name}", flush=True)
            continue

        details = [f"+{len(added)} added"] if added else []
        if changed:
            details.append(f"{len(changed)} field(s) taken from worker")
        shown = ", ".join(["/".join(k) for k in added[:4]] + changed[:4])
        extra = len(added) + len(changed) - len(added[:4]) - len(changed[:4])
        more = f" (+{extra} more)" if extra > 0 else ""
        verb = "WOULD" if dry_run else "MERGED"
        print(f"  {verb:<8} {name}: {', '.join(details)} [{shown}{more}]", flush=True)
        total += len(added) + len(changed)
        if not dry_run:
            master_data[list_key] = merged
            _write_json_atomic(local, master_data,
                               indent=_detect_json_indent(master_text))
    verb = "would apply" if dry_run else "applied"
    print(f"{verb} {total} change(s) to the master config.", flush=True)
    return total


def _merge_secret_store(
    client,
    *,
    remote: str,
    local: Path,
    key: str | None,
    dry_run: bool,
    plaintext: Path | None = None,
) -> str:
    """Merge worker, master-encrypted, and optional master-plaintext stores.

    A plain file copy is last-writer-wins: a ref the master added since the last deploy exists
    only on the master, and pulling the worker's file would delete it without a word. So both
    encrypted stores are decrypted and unioned. When ``plaintext`` is supplied, its refs are
    included in the same union and both master stores are brought to the same content.

    A ref that exists on both sides with *different* values is a conflict, not a merge: it is
    reported and nothing is written. Guessing which one is current is how a production
    credential gets replaced by a lab password.
    """
    from dbabrain.lib.secret_text import (
        encrypt_secret_text,
        load_secret_text_file,
        resolve_key,
    )

    with tempfile.TemporaryDirectory() as tmp:
        worker_copy = Path(tmp) / local.name
        client.get(remote, str(worker_copy))
        return _merge_secret_stores_from_files(
            node=worker_copy, master=local, key=key, plaintext=plaintext, dry_run=dry_run)


def _merge_secret_stores_from_files(
    *,
    node: Path,
    master: Path,
    key: str | None,
    plaintext: Path | None = None,
    dry_run: bool = False,
) -> str:
    """The union itself, over two files — the transport above only has to produce them.

    Split out on 2026-09-09 so a node that is a local directory merges by exactly the rules the
    SSH path uses, rather than by a second implementation that agrees with it until it does not.
    """
    from dbabrain.lib.secret_text import (
        encrypt_secret_text,
        load_secret_text_file,
        resolve_key,
    )

    local = master
    resolved_key = resolve_key(key)
    worker_secrets = load_secret_text_file(node, key=resolved_key)
    master_secrets = load_secret_text_file(local, key=resolved_key)
    plaintext_secrets = (
        load_secret_text_file(plaintext, key=resolved_key) if plaintext is not None else {}
    )

    # 2.3: no ref is the node's own any more - its registration with dbabrain.dev (token, certificate, signed status,
    # contact window) lives in the runtime store the master and the worker share (db.node_certificate), so every ref
    # here is one a person typed, merged by the one rule.
    worker_conflicts = sorted(
        ref for ref, value in worker_secrets.items()
        if ref in master_secrets and master_secrets[ref] != value
    )
    if worker_conflicts:
        raise SecretMergeConflict(
            "Refs differ between the master and the worker: "
            + ", ".join(worker_conflicts)
            + ". "
            "Decide which value is current and align them before pulling "
            "(no secret was written)."
        )

    encrypted_merged = {**master_secrets, **worker_secrets}
    plaintext_conflicts = sorted(
        ref for ref, value in encrypted_merged.items()
        if ref in plaintext_secrets and plaintext_secrets[ref] != value
    )
    if plaintext_conflicts:
        raise SecretMergeConflict(
            "Refs differ between the merged encrypted store and the master plaintext source: "
            + ", ".join(plaintext_conflicts)
            + ". Decide which value is current and align them before pulling "
            "(no secret was written)."
        )

    merged = {**plaintext_secrets, **encrypted_merged}
    encrypted_added = sorted(set(merged) - set(master_secrets))
    plaintext_added = sorted(set(merged) - set(plaintext_secrets)) if plaintext is not None else []
    master_only = sorted(set(master_secrets) - set(worker_secrets))
    if not encrypted_added and not plaintext_added:
        return "UNCHANGED"
    if dry_run:
        if encrypted_added:
            print(
                f"           encrypted store would add {len(encrypted_added)} ref(s): "
                f"{', '.join(encrypted_added)}",
                flush=True,
            )
        if plaintext_added:
            print(
                f"           plaintext source would add {len(plaintext_added)} ref(s): "
                f"{', '.join(plaintext_added)}",
                flush=True,
            )
        return "WOULD"

    if encrypted_added:
        write_secret_file(
            local,
            json.dumps(encrypt_secret_text(merged, resolved_key), indent=2, ensure_ascii=False) + "\n",
        )
        print(
            f"           encrypted store added {len(encrypted_added)} ref(s): "
            f"{', '.join(encrypted_added)}",
            flush=True,
        )
    if master_only:
        print(f"           kept {len(master_only)} master-only ref(s)", flush=True)
    if plaintext is not None and plaintext_added:
        write_secret_file(plaintext, json.dumps(merged, indent=2, ensure_ascii=False) + "\n")
        print(
            f"           plaintext source added {len(plaintext_added)} ref(s): "
            f"{', '.join(plaintext_added)}",
            flush=True,
        )
    return "MERGED"


def _remote_json_files(client, remote_dir: str, *, include_secrets: bool) -> list[str]:
    """Which of the worker's ``*.json`` a sweep may take — the manifest first, the worker second.

    This was ``sorted(sftp.listdir(remote_dir))``, and that is the defect. Without ``--overwrite``
    the sweep skips every file the master already has, so its *only* possible effect was to create
    files the master does not have — which is exactly the set somebody has just deleted. On
    2026-08-25 it restored ``metric_groups.json`` and ``notify_levels.json``, deleted on
    2026-08-21 because nothing read them, and nothing said so for four days.

    So the manifest decides, and the listing only narrows: a file the master does not know about
    cannot arrive by being present on a worker. A pullable file that is *absent* there is reported
    by the caller as ``MISSING``, which is the right place for it — the manifest says what may
    travel, not what exists on any particular host.
    """
    allowed = [name for name in pullable_names() if include_secrets or name not in SECRET_FILES]
    present = set(client.listdir(remote_dir))
    unknown = sorted(name for name in present
                     if name.endswith(".json") and name not in known_names())
    if unknown:
        # Named, never taken. A file on the worker that the master has never heard of is either
        # something new that belongs in the manifest, or a leftover the master already removed —
        # and only a person can tell those apart.
        print(f"  IGNORED  {len(unknown)} worker file(s) not in the data-file manifest: "
              f"{', '.join(unknown)}", flush=True)
    return allowed


def _fetch_whole(client: Any, remote: str, local: Path) -> None:
    """The worker's *remote* over the master's *local*, once all of it is here.

    It was written straight onto the master's file: a pull that was cut left the operator's own configuration cut too."""
    aside = local.with_name(local.name + ".pulled")
    try:
        client.get(remote, str(aside))
        os.replace(aside, local)
    finally:
        aside.unlink(missing_ok=True)


def pull_data_config(
    *,
    host: str,
    user: str,
    password: str | None,
    port: int = 22,
    from_worker_path: str = DEFAULT_WORKER_DATA_PATH,
    to_master_path: str | None = None,
    files: list[str] | None = None,
    all_json: bool = False,
    include_secrets: bool = False,
    merge_secrets: bool = False,
    secret_key: str | None = None,
    plaintext_secret_path: str | Path | None = None,
    overwrite: bool = False,
    dry_run: bool = False,
) -> int:
    """Copy config files from the worker's data dir back to the master.

    By default only the docker-db connection registry is pulled (the file
    ``create-db-docker`` updates). ``--all-json`` widens this to every ``*.json``
    in the worker data dir (still excluding the secret store unless
    ``--include-secrets``).
    """
    to_master = Path(to_master_path or DEFAULT_MASTER_DATA_PATH)
    plaintext_secret = Path(plaintext_secret_path or DEFAULT_PLAINTEXT_SECRET_PATH)
    client = worker_connect(host, user, password, port, remote_dir=_tool_root_of(from_worker_path),
                            passphrase=secret_key or None)
    copied: list[str] = []
    skipped: list[str] = []
    try:
        if all_json:
            names = _remote_json_files(client, from_worker_path, include_secrets=include_secrets)
        else:
            names = list(files or [REGISTRY_FILENAME])

        print(f"# pull {user}@{host}:{from_worker_path} -> {to_master} "
              f"({'dry-run' if dry_run else 'copy'}; overwrite={overwrite})", flush=True)
        to_master.mkdir(parents=True, exist_ok=True)

        for name in names:
            remote = f"{from_worker_path.rstrip('/')}/{name}"
            local = to_master / name
            try:
                remote_stat = client.stat(remote)
            except IOError:
                print(f"  MISSING  {name} (not on worker)", flush=True)
                continue
            if local.exists() and not overwrite:
                print(f"  SKIP     {name} (exists; pass --overwrite)", flush=True)
                skipped.append(name)
                continue
            if name in SECRET_FILES and merge_secrets:
                action = _merge_secret_store(
                    client, remote=remote, local=local, key=secret_key, dry_run=dry_run,
                    plaintext=plaintext_secret,
                )
                print(f"  {action:<8} {name}", flush=True)
                copied.append(name)
                continue
            if dry_run:
                print(f"  WOULD    {name} ({remote_stat.st_size} bytes)", flush=True)
                copied.append(name)
                continue
            _fetch_whole(client, remote, local)
            if remote_stat.st_mode is not None:
                try:
                    os.chmod(local, stat_mod.S_IMODE(remote_stat.st_mode))
                except OSError:
                    pass
            print(f"  COPIED   {name} ({remote_stat.st_size} bytes)", flush=True)
            copied.append(name)
    finally:
        client.close()

    verb = "would copy" if dry_run else "copied"
    print(f"\n{verb} {len(copied)} file(s); skipped {len(skipped)}.", flush=True)
    return 0


#: What a compared file came to, as :func:`compare_data_config` prints it.
SAME, CONTENT_SAME, DIFFERS, MASTER_ONLY, WORKER_ONLY = "same", "same-content", "DIFFERS", "MASTER-ONLY", "WORKER-ONLY"


def compare_one(name: str, master: bytes | None, worker: bytes | None) -> dict[str, str]:
    """One file's verdict: byte-equal, equal in meaning, or what differs - never a guess."""
    import hashlib

    if master is None and worker is None:
        return {"file": name, "state": "absent", "detail": "on neither side"}
    if worker is None:
        return {"file": name, "state": MASTER_ONLY, "detail": "not on the worker"}
    if master is None:
        return {"file": name, "state": WORKER_ONLY, "detail": "not on the master"}
    sha_m, sha_w = hashlib.sha256(master).hexdigest(), hashlib.sha256(worker).hexdigest()
    if sha_m == sha_w:
        return {"file": name, "state": SAME, "detail": f"sha256 {sha_m[:16]}"}
    try:
        on_master, on_worker = json.loads(master.decode("utf-8-sig")), json.loads(worker.decode("utf-8-sig"))
    except ValueError:
        return {"file": name, "state": DIFFERS, "detail": "bytes differ; one side is not readable as JSON"}
    if on_master == on_worker:
        return {"file": name, "state": CONTENT_SAME, "detail": "formatting only (same content)"}
    return {"file": name, "state": DIFFERS, "detail": _what_differs(name, on_master, on_worker)}


def _what_differs(name: str, on_master: object, on_worker: object) -> str:
    """The records that differ, by their key where the catalogue declares one, else the top-level keys."""
    try:
        from dbabrain.db import config_sync

        changed = config_sync._changed_keys(config_sync.spec_for(name), on_master, on_worker)
    except Exception:  # noqa: BLE001 - not catalogued: fall back to the top-level keys.
        changed = []
    if not changed and isinstance(on_master, dict) and isinstance(on_worker, dict):
        changed = sorted(key for key in set(on_master) | set(on_worker) if on_master.get(key) != on_worker.get(key))
    shown = ", ".join(str(item) for item in changed[:6])
    return ("content differs" + (f": {shown}" if shown else "")
            + (f" and {len(changed) - 6} more" if len(changed) > 6 else ""))


def compare_data_config(
    *,
    host: str,
    user: str,
    password: str | None,
    port: int = 22,
    from_worker_path: str = DEFAULT_WORKER_DATA_PATH,
    master_path: str | None = None,
    files: list[str] | None = None,
    secret_key: str | None = None,
    out=None,
) -> int:
    """Are the master's ``data/*.json`` and the worker's the same? Reads both; changes nothing on either.

    The rule: *master and worker data/ must not differ.* Proving it took a pull of every file into a scratch folder
    and a ``sha256sum`` inside the container, by hand, before every push (sessions of 12-07 to 12-11). Every file the
    manifest lets travel is read from the worker - on a sealed worker its opened copy, as the pull reads it - and
    held to the master's: byte-equal, equal in meaning, or the records that differ. The secret store is left out: it
    is encrypted per write, so its bytes never match; ``deploy --merge`` compares its refs.
    Exit 0 when nothing differs, 1 when something does.
    """
    stream = out or sys.stdout
    master_dir = Path(master_path or DEFAULT_MASTER_DATA_PATH)
    if files:
        names = list(files)
    else:
        from dbabrain.lib.data_files import TRANSFER_LOCAL, load_manifest

        # Every file that travels, either way - not only the runtime-written ones a pull takes back.
        names = [item.file for item in load_manifest(master_dir)
                 if item.transfer != TRANSFER_LOCAL and item.file not in SECRET_FILES]
    client = worker_connect(host, user, password, port, remote_dir=_tool_root_of(from_worker_path),
                            passphrase=secret_key or None)
    results: list[dict[str, str]] = []
    try:
        with tempfile.TemporaryDirectory(prefix="dbabrain_compare_") as scratch:
            for name in names:
                remote = f"{from_worker_path.rstrip('/')}/{name}"
                worker_bytes = None
                try:
                    client.stat(remote)
                except IOError:
                    pass
                else:
                    local = Path(scratch) / name
                    client.get(remote, str(local))
                    worker_bytes = local.read_bytes()
                master_file = master_dir / name
                master_bytes = master_file.read_bytes() if master_file.is_file() else None
                results.append(compare_one(name, master_bytes, worker_bytes))
    finally:
        client.close()

    print(f"# compare {master_dir} with {user}@{host}:{from_worker_path} (read only)", file=stream, flush=True)
    for item in results:
        if item["state"] != "absent":
            print(f"  {item['state']:<12} {item['file']:<40} {item['detail']}", file=stream, flush=True)
    differing = [item for item in results if item["state"] in (DIFFERS, MASTER_ONLY, WORKER_ONLY)]
    same = sum(1 for item in results if item["state"] in (SAME, CONTENT_SAME))
    print(f"\n{same} file(s) the same, {len(differing)} differing"
          + (": " + ", ".join(item["file"] for item in differing) if differing else "") + ".", file=stream, flush=True)
    return 1 if differing else 0


#: Where ``--root-config`` puts the worker's ``config.json`` unless told: under ``runtime/`` (generated,
#: never committed), beside the master's own and never over it.
DEFAULT_WORKER_ROOT_CONFIG_COPY = "runtime/worker_config.json"


def pull_root_config(
    *,
    host: str,
    user: str,
    password: str | None,
    port: int = 22,
    from_worker_path: str = DEFAULT_WORKER_DATA_PATH,
    to_path: str | Path | None = None,
    secret_key: str | None = None,
    overwrite: bool = False,
    dry_run: bool = False,
) -> int:
    """Copy the worker's tool-root ``config.json`` to *to_path* on the master (2.1).

    Reading it took a hand-written command inside the container: this pull reached only ``data/``,
    while the push side has ``deploy --type config.json``. On a sealed worker the file is
    ``sealed/config.json.age`` and is opened here (``worker_connect``), with the passphrase. The
    master's own ``config.json`` is refused as the destination: the two are different files - each
    names its own store and paths - and a pull that replaced the master's would point it at the
    worker's.
    """
    from dbabrain.lib.paths import TOOL_ROOT

    tool_root = _tool_root_of(from_worker_path)
    destination = Path(to_path or (Path(TOOL_ROOT) / DEFAULT_WORKER_ROOT_CONFIG_COPY))
    if destination.resolve() == (Path(TOOL_ROOT) / "config.json").resolve():
        print(f"ERROR: {destination} is the master's own config.json; the worker's is read beside it "
              f"(default {DEFAULT_WORKER_ROOT_CONFIG_COPY}), never over it.", flush=True)
        return 2
    remote = f"{tool_root.rstrip('/')}/config.json"
    client = worker_connect(host, user, password, port, remote_dir=tool_root, passphrase=secret_key or None)
    try:
        print(f"# pull {user}@{host}:{remote} -> {destination} ({'dry-run' if dry_run else 'copy'})", flush=True)
        try:
            remote_stat = client.stat(remote)
        except IOError:
            print("  MISSING  config.json (not on worker)", flush=True)
            return 1
        if destination.exists() and not overwrite:
            print(f"  SKIP     config.json ({destination} exists; pass --overwrite)", flush=True)
            return 0
        size = getattr(remote_stat, "st_size", None)
        if size is None:
            size = getattr(remote_stat, "size", "?")
        if dry_run:
            print(f"  WOULD    config.json ({size} bytes)", flush=True)
            return 0
        destination.parent.mkdir(parents=True, exist_ok=True)
        _fetch_whole(client, remote, destination)
        print(f"  COPIED   config.json ({size} bytes) -> {destination}", flush=True)
    finally:
        client.close()
    return 0


def _iter_remote_sql_files(client, remote_dir: str, rel: str = "") -> list[str]:
    """Return sql-tree files as posix relative paths, recursing into subdirs.

    Only ``*.sql`` files are pulled; directories are walked but never fetched.

    **Only the asset kinds the operator owns are walked at all.** The pull exists for one thing:
    task SQL and bot-command SQL that were registered on the worker at runtime, which live under
    ``assets/tasks/`` and ``assets/sql_telegram_commands/``. Everything else under the worker's
    ``assets/`` is a leftover from an older layout, and pulling it is worse than useless — it
    **recreates the directory on the master**, so the next bundle ships it back and the prune in
    ``deploy.superseded_dirs`` correctly concludes the bundle still carries it.

    That is not hypothetical: the 2026-08-22 redeploy moved three stale directories aside and left
    ``assets/metrics.superseded-20260822`` in place, because ``--merge`` had just pulled its 189
    ``.sql`` files onto the master minutes earlier. A merge that resurrects exactly what the prune
    exists to remove makes a stale tree permanent.
    """
    out: list[str] = []
    base = f"{remote_dir.rstrip('/')}/{rel}".rstrip("/")
    try:
        entries = client.listdir_attr(base)
    except IOError:
        return out
    for entry in sorted(entries, key=lambda item: item.filename):
        child_rel = f"{rel}/{entry.filename}".lstrip("/")
        if entry.st_mode is not None and stat_mod.S_ISDIR(entry.st_mode):
            if not rel and entry.filename not in OPERATOR_ASSET_KINDS:
                print(f"  SKIP     {entry.filename}/ (not an operator asset kind)", flush=True)
                continue
            out.extend(_iter_remote_sql_files(client, remote_dir, child_rel))
        elif entry.filename.endswith(".sql"):
            out.append(child_rel)
    return out


def landing_of(root: PurePath, rel: str) -> PurePath:
    """Where the file the worker calls ``rel`` lands under ``root`` here; a name that would take it elsewhere is refused.

    A backslash, a drive letter or a colon is a character of a Linux file's name and a direction on Windows: a file called
    ``..\\..\\x.sql`` under the worker's ``assets/tasks`` was written two folders above the master's ``assets/tasks``.
    """
    local = root / rel
    try:
        same = local.relative_to(root).as_posix() == rel
    except ValueError:
        same = False
    if not same or ".." in rel.split("/") or (isinstance(root, PureWindowsPath) and ":" in rel):
        raise SystemExit(f"The worker holds a file whose name this machine would write elsewhere: {rel!r} would land at {local}. "
                         "Nothing was pulled. Look at that file on the worker; renamed, it is pulled like the others.")
    return local


def pull_sql_tree(
    *,
    host: str,
    user: str,
    password: str | None,
    port: int = 22,
    from_worker_path: str = DEFAULT_WORKER_SQL_PATH,
    to_master_path: str | None = None,
    overwrite: bool = False,
    dry_run: bool = False,
) -> int:
    """Copy the worker's ``sql/`` tree (``*.sql`` files) back to the master.

    New task scripts registered at runtime (Telegram add-sql / ``config_admin``)
    live under ``assets/tasks/<db_type>/<server>/``; this mirrors them to the master
    so a subsequent deploy does not overwrite them away.
    """
    to_master = Path(to_master_path or DEFAULT_MASTER_SQL_PATH)
    client = worker_connect(host, user, password, port, remote_dir=_tool_root_of(from_worker_path))
    copied: list[str] = []
    skipped: list[str] = []
    try:
        rel_files = _iter_remote_sql_files(client, from_worker_path)
        print(f"# pull-sql {user}@{host}:{from_worker_path} -> {to_master} "
              f"({'dry-run' if dry_run else 'copy'}; overwrite={overwrite}); {len(rel_files)} file(s)", flush=True)
        # Every name before the first file: a pull that stops half way has written some of them.
        places = [(rel, Path(landing_of(to_master, rel))) for rel in rel_files]
        wanted: list[tuple[str, Path]] = []
        for rel, local in places:
            if local.exists() and not overwrite:
                print(f"  SKIP     {rel} (exists; pass --overwrite)", flush=True)
                skipped.append(rel)
                continue
            if dry_run:
                print(f"  WOULD    {rel}", flush=True)
                copied.append(rel)
                continue
            wanted.append((f"{from_worker_path.rstrip('/')}/{rel}", local))
        # One tar for the lot: a task tree is a few hundred small files, and each fetch on its own
        # is a session of its own.
        client.get_files(wanted)
        for remote, local in wanted:
            rel = local.relative_to(to_master).as_posix()
            print(f"  COPIED   {rel}", flush=True)
            copied.append(rel)
    finally:
        client.close()
    verb = "would copy" if dry_run else "copied"
    print(f"\n{verb} {len(copied)} sql file(s); skipped {len(skipped)}.", flush=True)
    return 0


#: What a record built by :func:`create_db_docker_on_worker` says made it.
CREATED_BY_WORKER_COMMAND = "dbabrain.control.worker-create-db-docker"


def create_db_docker_on_worker(
    *,
    host: str,
    user: str,
    password: str | None,
    port: int = 22,
    name: str,
    engine: str,
    version: str,
    mode: str = "single",
    replicas: int | None = None,
    host_port: int | None = None,
    password_ref: str | None = None,
    password_text: str | None = None,
    containers_dir: str | None = None,
    network_subnet: str | None = None,
    worker_host: str | None = None,
    install_docker: bool = False,
    overwrite_secret: bool = False,
    force: bool = False,
    dry_run: bool = False,
    register: bool = True,
    key: str | None = None,
    key_base64: str | None = None,
    data_dir: str | Path | None = None,
) -> int:
    """Build a lab database on the worker's host, then register it on this node.

    Until 0.24.0 this ran ``sre.cli create-db-docker`` inside the worker container - one app
    driving another's CLI (rules R42), with the secret-store passphrase on that command line, and
    the record written into the *worker's* ``data/`` for ``--pull-config`` to fetch back. Now the
    build is ``common.cli create-db-docker`` with the worker's SSH login as ``remote`` (on stdin,
    like the database password), and everything around it - the password, the secret store, the
    registry - is ``lib.docker_db_registry``, the one copy ``sre`` uses too.

    So the record and a new password land **here**, where configuration starts, and reach the
    worker with the next deploy - the direction every other change takes.
    """
    from dbabrain.lib import docker_db_registry as registry
    from dbabrain.lib.data_sources import DEFAULT_DATA_DIR
    from dbabrain.lib import lab_folders
    from dbabrain.lib.docker_db_spec import ENGINE_META, DockerDbSpec
    from dbabrain.transport import common_cli

    data_dir = Path(data_dir or DEFAULT_DATA_DIR)
    meta = ENGINE_META.get(engine)
    folders = lab_folders.load(data_dir)
    replicas_explicit = replicas is not None
    spec = DockerDbSpec(
        name=name, engine=engine, version=version, mode=mode,
        # Oracle ha-lab is Data Guard 1/1, so its implicit default is one standby.
        replicas=replicas if replicas_explicit else (1 if engine == "oracle" else 2),
        host_port=host_port or (meta.container_port if meta else 0),
        password_env=password_ref or f"{str(name or '').upper()}_PASSWORD",
        network_subnet=str(network_subnet or "").strip(),
        # The node's backup folder, for the engine that mounts one (SQL Server); a node that
        # states none is refused by the spec, by name, before anything is built.
        backup_mount=(folders.backup_mount or None) if (meta and meta.mounts_backup) else None,
    )
    try:
        # A bad spec, or a password the store would refuse, fails before anything is built.
        spec.validate(replicas_explicit=replicas_explicit)
        if password_text:
            registry.assert_password_can_be_stored(
                spec.password_env, password_text, data_dir=data_dir, key=key,
                key_base64=key_base64, overwrite=overwrite_secret)
            db_password = password_text
        else:
            print(f"Secret ref {spec.password_env}: no password given, reusing the stored value.")
            db_password, _source = registry.resolve_password_value(
                spec.password_env, key=key, key_base64=key_base64, data_dir=data_dir,
                allow_missing=dry_run)
        # The worker's sshd takes no password from the master (1.0.0): its key, when the node
        # names one; the password still rides along - it is what `sudo -S` is fed there.
        from dbabrain.control._support import worker_key_login

        key_file, key_passphrase = worker_key_login(host)
        remote = {"host": host, "port": int(port), "username": user, "password": password or "",
                  "key_file": key_file}
        if key_passphrase:
            remote["key_passphrase"] = key_passphrase
        request = {
            "name": spec.name, "engine": spec.engine, "version": spec.version, "mode": spec.mode,
            "host_port": spec.host_port, "password_ref": spec.password_env,
            "password": db_password or "", "network_subnet": spec.network_subnet,
            # A flag, else what this node's configuration states for its labs. The command reads no
            # configuration and assumes no folder: a request that states none is refused by name.
            "containers_dir": containers_dir or folders.containers_dir,
            "remote": remote,
            "install_docker": bool(install_docker),
            "force": bool(force), "dry_run": bool(dry_run),
        }
        if replicas_explicit:
            request["replicas"] = spec.replicas
        if spec.backup_mount is not None:
            request["backup_mount"] = spec.backup_mount
        # stderr streams: an Oracle first start takes many minutes, and the progress is the point.
        result = common_cli.run("create-db-docker", request, stream_stderr=True)
        if password_text and not dry_run:
            written = registry.store_password(
                spec.password_env, password_text, data_dir=data_dir, key=key,
                key_base64=key_base64, overwrite=overwrite_secret)
            print(f"Secret ref {spec.password_env}: "
                  f"{'stored in the encrypted secret store' if written else 'already had this value'}.")
    except (ValueError, registry.DockerDbRequestError, common_cli.CommonCliError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    # Where the database answers: --worker-host when the worker is known to clients by another
    # address than the one this node reaches it on, else the host it was built on.
    recorded_host = str(worker_host or result.get("worker_host") or host)
    entry = registry.build_connection_entry(
        spec, host=recorded_host, compose_path=str(result.get("compose_path") or ""),
        worker_host=recorded_host, created_by=CREATED_BY_WORKER_COMMAND)
    registry_path = registry.default_registry_path(data_dir)
    if dry_run:
        print(result.get("plan_text") or "")
        print(f"\n# connection entry that would be registered "
              f"({'skipped: --no-register' if not register else registry_path}):")
        print(json.dumps({registry.REGISTRY_ROOT_KEY: [entry]}, indent=2, ensure_ascii=False))
    elif register:
        action = registry.register_connection(registry_path, entry)
        print(f"Connection {action} in {registry_path} - the worker has it after the next deploy.",
              flush=True)
    print("\n" + str(result.get("summary") or ""))
    return 0


def merge_node_config(
    *,
    from_node_path: str | Path,
    to_master_path: str | None = None,
    dry_run: bool = False,
) -> int:
    """Carry back what a **local** node originated — a PC root, not the container worker.

    `dbabrain` is the origin for code and for deliberate configuration, and everything downstream is
    a copy. One flow runs the other way and it is not optional: the bot and the web console
    *create* configuration on whichever node is running. A `/spbot_create_db_docker` run registers
    a lab container and stores its password there, and if that node is later replaced, the
    container survives with a password nobody holds.

    ``deploy --merge`` and ``worker-pull-data-config`` already do this for the worker **container**
    over SSH. The estate has since moved to an ordinary directory on a PC, where neither applies —
    so the carry-back was being done by hand, which is how a secret ref and a
    `docker_db_connections` record sat on a node with no copy in this tree.

    Same rules as the SSH path, because it is the same function underneath: union by key for
    :data:`MERGED_ON_DEPLOY`, the master winning a shared key; the named leaves only for
    :data:`FIELD_MERGED_ON_DEPLOY`.
    """
    source = Path(from_node_path)
    if not source.is_dir():
        raise FileNotFoundError(f"{source} is not a directory; point --from at a node's data/.")

    def read_source(name: str):
        path = source / name
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except OSError as exc:
            # Present but unreadable is the dangerous case, exactly as it is over SFTP: skipping
            # it silently is what lets the next push overwrite the change being rescued.
            raise WorkerConfigUnreadable(
                f"{name} is on the node but could not be read ({exc}). Merging would skip it and "
                f"the next export would then overwrite it.") from exc

    return merge_config_sources(
        read_source=read_source,
        to_master=Path(to_master_path or DEFAULT_MASTER_DATA_PATH),
        source_label=str(source),
        dry_run=dry_run,
    )


#: Files a node legitimately differs on, which must **never** be carried back.
#:
#: ``store_config.json`` is per-node by design - it is what says "this node writes to its own
#: sqlite" - and copying it back would point the master at a test node's file.
#: ``telegram_config.json`` holds ``update_offset``, the getUpdates cursor: it is runtime
#: bookkeeping wearing a config file's name, and a newer offset copied onto a node that has not
#: consumed those updates skips messages silently.
NEVER_CARRIED_BACK: tuple[str, ...] = ("store_config.json", "telegram_config.json")


def merge_node_secrets(
    *,
    from_node_path: str | Path,
    to_master_path: str | None = None,
    key: str | None = None,
    plaintext: str | Path | None = None,
    dry_run: bool = False,
) -> str:
    """Union a local node's encrypted secret store into the master's. Conflicts refuse.

    The same contract as the SSH path: a ref holding different values in the two stores is a
    conflict and nothing is written, because guessing which password is current is the one thing
    this must not do.
    """
    source = Path(from_node_path) / SECRET_STORE_FILENAME
    if not source.is_file():
        return f"no {SECRET_STORE_FILENAME} on the node; nothing to merge"
    master = Path(to_master_path or DEFAULT_MASTER_DATA_PATH) / SECRET_STORE_FILENAME
    return _merge_secret_stores_from_files(
        node=source, master=master, key=key,
        plaintext=Path(plaintext) if plaintext else None, dry_run=dry_run)
