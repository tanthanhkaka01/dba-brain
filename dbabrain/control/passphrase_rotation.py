"""Change the secret store's passphrase on the master and every node, in one run (1.0.0).

The rule: *change the worker's key; the secrets need not change*; *do not update the important data and lose
its trace - set the old one inactive, then make the new one active*; *for the secret store, keep no old
copy*. Every node reads the one runtime store, so all of them move in the run, or none does: a node left out
goes on with the old passphrase and opens nothing the store holds.

1. **Plan** (always, and all a run without ``--apply`` does): the master's store, each node's store and every
   active envelope in the runtime store (age keys, backup certificates, the node's registration with
   dbabrain.dev - 2.3 - and its data identity) are opened. Each opens with the old passphrase, or with the new one
   where an earlier run already moved it. A thing that opens with neither stops the run before anything is touched.
2. **Stop every node's container**, the one that schedules last - a daemon holding the old passphrase must not run a
   job while its stores change under it, and a node stopped last is never followed by one that takes its place (a
   backup in flight gets ``docker compose stop``'s 120 s, as a deploy does). No schedule and no console until step 6.
3. **The runtime store**: every envelope table re-sealed in one transaction, old rows retired
   (:mod:`dbabrain.db.passphrase_rotation`).
4. **Each node's secret store** fetched again (its container is stopped, so it is final), sealed with the
   new passphrase here, written there whole, fetched once more and opened with the new one.
5. **The master's secret store** sealed with the new passphrase, read back. After the nodes': it holds the logins that
   reach them, and it is the one an operator runs this command from again.
6. **Start every container** - each starts locked - and hand it the new passphrase (``unlock-worker``), the node that
   scheduled first; the daemon accepts it only if it opens that node's store.
7. The runtime store planned again with the new passphrase: every active envelope opens.

A step that fails says which step and which passphrase opens each part now; nothing is retried behind the
operator's back. **The same command run again goes on from there**: what the new passphrase already opens is left as
it is. The plaintext source on the master (``secrets/secret_text.json``) holds no passphrase and is not touched.
"""

from __future__ import annotations

import json
import shlex
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

from dbabrain.control import _support, sealed_worker, worker_unlock
from dbabrain.control._support import ssh_run, worker_connect
from dbabrain.lib import secret_text
from dbabrain.lib.config import DEFAULT_CONFIG_PATH, load_config
from dbabrain.lib.paths import DEFAULT_DATA_DIR

REASON = "passphrase rotated"

#: Which passphrase opens a part of the estate, as the plan found it.
OLD, NEW = "old", "new"


class RotationRefused(SystemExit):
    """A refusal: nothing was changed, or the run stopped at the step it names."""


@dataclass(frozen=True)
class RotatedNode:
    """One node whose passphrase changes: where it is, and how it is logged into."""
    node_id: str
    host: str
    user: str
    port: int
    remote_dir: str
    container: str
    #: The master's secret that holds its SSH password ("" for a login by key alone).
    password_ref: str = ""

    @property
    def store_path(self) -> str:
        return f"{self.remote_dir.rstrip('/')}/data/{secret_text.ENCRYPTED_SECRET_TEXT_FILENAME}"


def _store_target(config_path: str | Path, key: str):
    from dbabrain.db.backend import StoreTarget

    return StoreTarget.from_config(load_config(config_path), key=key)


def _who_schedules(target: Any) -> str:
    """The node that holds the scheduler's lease, "" when none does."""
    from dbabrain.db.store import DbaBrainStore

    return str(DbaBrainStore(target).scheduler_lease_read().get("holder_node") or "")


def _opened(text: str, *, old_key: str, new_key: str, what: str) -> tuple[str, dict[str, str]]:
    """``(OLD or NEW, the secrets)`` of an encrypted store - refused when neither passphrase opens it."""
    blob = json.loads(text)
    for name, key in ((OLD, old_key), (NEW, new_key)):
        try:
            return name, secret_text.decrypt_secret_text(blob, key)
        except Exception:  # noqa: BLE001 - the other passphrase is tried, and neither opening is said below
            continue
    raise RotationRefused(f"{what} opens with neither the old passphrase nor the new one - nothing was changed")


def _runtime_state(target: Any, *, old_key: str, new_key: str, say: Callable[[str], None]) -> str:
    """Which passphrase opens the runtime store's envelopes. They move in one transaction, so it is one of the two."""
    from dbabrain.db import passphrase_rotation as store_rotation

    envelopes = store_rotation.plan(target, old_passphrase=old_key)
    state, refused = OLD, {t: f["not_opening"] for t, f in envelopes.items() if f["not_opening"]}
    if refused:
        moved = store_rotation.plan(target, old_passphrase=new_key)
        if any(facts["not_opening"] for facts in moved.values()):
            raise RotationRefused(f"rows that do not open with the old passphrase: {refused} - nothing was changed")
        state, envelopes = NEW, moved
    for table, facts in envelopes.items():
        todo = "re-sealed as new rows, the old retired" if state == OLD else "open with the new passphrase already"
        say(f"runtime store {table}: {facts['active']} active ({todo}), {facts['retired']} retired already")
    return state


def rotate_passphrase(nodes: Sequence[RotatedNode], *, old_key: str, new_key: str, password: str | None = None,
                      apply: bool = False, config_path: str | Path = DEFAULT_CONFIG_PATH,
                      data_dir: str | Path = DEFAULT_DATA_DIR, say: Callable[[str], None] = print) -> int:
    from dbabrain.db import passphrase_rotation as store_rotation

    if not old_key or not new_key:
        raise RotationRefused("both the old passphrase (--key / --key-base64) and the new one "
                              "(--new-key-base64) are required")
    if old_key == new_key:
        raise RotationRefused("the new passphrase is the old one")
    if not nodes:
        raise RotationRefused("no worker node to change it on")
    keys = {OLD: old_key, NEW: new_key}
    master_store = Path(data_dir) / secret_text.ENCRYPTED_SECRET_TEXT_FILENAME

    # 1. Plan - read only.
    opens: dict[str, str] = {}
    opens["master"], secrets = _opened(master_store.read_text(encoding="utf-8-sig"), old_key=old_key, new_key=new_key,
                                       what=f"the master's store {master_store}")
    say(f"master store  {master_store}: {len(secrets)} secrets open with the {opens['master']} passphrase")
    # The logins that reach the nodes and the runtime store are in the master's store, whichever opens it now.
    _support.remember_store_key(keys[opens["master"]])
    target = _store_target(config_path, keys[opens["master"]])
    opens["runtime store"] = _runtime_state(target, old_key=old_key, new_key=new_key, say=say)
    clients: dict[str, Any] = {}
    try:
        for node in nodes:
            client = clients[node.node_id] = worker_connect(
                node.host, node.user, _password(node, password, secrets), node.port, remote_dir=node.remote_dir,
                passphrase=old_key)
            opens[node.node_id], held = _opened(_fetch(client, node.store_path), old_key=old_key, new_key=new_key,
                                                what=f"node {node.node_id}'s store {node.host}:{node.store_path}")
            if sealed_worker.is_sealed(client):
                # Its tree's identity is in that store: read now, with the passphrase that opens it.
                client.use_passphrase(keys[opens[node.node_id]])
                client.identity()
            say(f"node store    {node.node_id} ({node.host}:{node.store_path}): {len(held)} secrets open with the "
                f"{opens[node.node_id]} passphrase")
        schedules = _who_schedules(target) if len(nodes) > 1 else nodes[0].node_id
        in_turn = sorted(nodes, key=lambda node: node.node_id == schedules)     # the one that schedules last
        left = [name for name, state in opens.items() if state == OLD]
        if not apply:
            stopping = ", ".join(f"{node.node_id} ({node.container})" for node in in_turn)
            say("PLAN ONLY - nothing changed. --apply would: "
                + (f"stop {stopping}, in that order - no schedule and no console until they are started again; "
                   f"seal with the new passphrase: {', '.join(left)}; " if left else "")
                + "start every container and unlock it with the new passphrase.")
            return 0

        step = ""
        try:
            if left:
                step = "2. stop every node's container"
                say(f"\n{step}")
                for node in in_turn:
                    say(f"  {node.node_id} ({node.container})")
                    ssh_run(clients[node.node_id],
                            f"cd {shlex.quote(node.remote_dir)} && docker compose stop -t 120")
            if opens["runtime store"] == OLD:
                step = "3. re-seal the runtime store's envelopes"
                say(step)
                done = store_rotation.reseal_all(target, old_passphrase=old_key, new_passphrase=new_key, reason=REASON)
                opens["runtime store"] = NEW
                for table, rows in done.items():
                    say(f"  {table}: " + (", ".join(f"{r['old_id']} -> {r['new_id']}" for r in rows) or "none"))
            for node in in_turn:
                if opens[node.node_id] == NEW:
                    continue
                step = f"4. seal node {node.node_id}'s secret store with the new passphrase"
                say(step)
                say(f"  {_rekey_node(clients[node.node_id], node, old_key=old_key, new_key=new_key)} secrets, read "
                    "back with the new passphrase")
                opens[node.node_id] = NEW
            if opens["master"] == OLD:
                step = "5. seal the master's secret store with the new passphrase"
                say(step)
                say(f"  {secret_text.rekey_secret_text_file(master_store, old_key=old_key, new_key=new_key)} secrets")
                opens["master"] = NEW
            for node in reversed(in_turn):      # the one that scheduled first: it schedules again
                step = f"6. start node {node.node_id} and unlock it with the new passphrase"
                say(step)
                client = clients[node.node_id]
                ssh_run(client, f"cd {shlex.quote(node.remote_dir)} && docker compose up -d")
                if worker_unlock.unlock_worker(client, container=node.container, secret_key=new_key, force=True,
                                               say=say) != 0:
                    raise RotationRefused(f"node {node.node_id} did not accept the new passphrase")
        except BaseException as exc:
            say(f"\nSTOPPED at step {step}: {exc}")
            say("Opens now with - " + "; ".join(f"{name}: the {state} passphrase" for name, state in opens.items())
                + ". The part this step was changing may have moved. Containers may be stopped; nothing was retried. "
                  "The same command run again reads each part and goes on from there.")
            raise
    finally:
        for client in clients.values():
            client.close()

    # 7. Every active envelope opens with the new passphrase.
    after = store_rotation.plan(_store_target(config_path, new_key), old_passphrase=new_key)
    for table, facts in after.items():
        say(f"runtime store {table}: {facts['active']} active, {facts['retired']} retired, "
            f"{len(facts['not_opening'])} not opening with the NEW passphrase")
    return 0 if not any(f["not_opening"] for f in after.values()) else 1


def _password(node: RotatedNode, given: str | None, secrets: dict[str, str]) -> str:
    """The node's SSH password: the one given, else its own in the master's store; a login by key needs none."""
    password = given or (secrets.get(node.password_ref, "") if node.password_ref else "")
    if not password and not _support.worker_key_login(node.host)[0]:
        raise RotationRefused(f"node {node.node_id}: no SSH password for {node.user}@{node.host} - "
                              + (f"the master's store holds no {node.password_ref}" if node.password_ref
                                 else "its worker[] entry names no password_ref")
                              + ", and none was given (--password). Nothing was changed")
    return password


def _rekey_node(client: Any, node: RotatedNode, *, old_key: str, new_key: str) -> int:
    sealed, count = secret_text.rekey_secret_text(_fetch(client, node.store_path), old_key=old_key, new_key=new_key)
    if sealed_worker.is_sealed(client):
        # What goes there is sealed with the new passphrase from here on: the wrapper opens it on its way out, to
        # hold this node's identity in it, and with the old one it opened nothing.
        client.use_passphrase(new_key)
    client.put_bytes(sealed.encode("utf-8"), node.store_path)
    secret_text.decrypt_secret_text(json.loads(_fetch(client, node.store_path)), new_key)
    return count


def _fetch(client: Any, remote: str) -> str:
    """The remote file's text, through a private temporary file removed at once (it is the encrypted
    store - still, no copy of it is left behind)."""
    folder = tempfile.mkdtemp(prefix="dbabrain_rotation_")
    local = Path(folder) / "store.json"
    try:
        client.get(remote, local)
        return local.read_text(encoding="utf-8-sig")
    finally:
        try:
            local.unlink()
        except OSError:
            pass
        Path(folder).rmdir()
