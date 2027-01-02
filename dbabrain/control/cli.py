"""dbabrain control app — master-side operations (deploy, versioning, inventory).

Runs on the master (PC). The worker host defaults to the first ``worker`` node in
config.json, so most commands only need ``--user`` (and a password prompt).

    python -m dbabrain.control.cli deploy --user <user>
    python -m dbabrain.control.cli bump-version --part minor
    python -m dbabrain.control.cli inventory-health --user <user>
    python -m dbabrain.common.cli inventory-summary '{}'     # the summary is common's (rules R43)
"""

from __future__ import annotations

import argparse
from typing import Any
import sys
from pathlib import Path

from dbabrain.lib.secret_broker import BROKER_KEY
from dbabrain.lib.secret_text import encrypt_secret_text_file, resolve_cli_key, resolve_key
from dbabrain.lib.version import __version__
from dbabrain.lib.stdout_lines import line_by_line
from dbabrain.control import deploy as deploy_ops, config_gate
from dbabrain.control import inventory as inventory_ops
from dbabrain.control import node_reader
from dbabrain.control import version as version_ops
from dbabrain.control import worker_exec as worker_exec_ops
from dbabrain.control import worker_status as worker_status_ops
from dbabrain.control._support import (
    DBABRAIN_ROOT,
    DEFAULT_CONTAINER,
    DEFAULT_REMOTE_DIR,
    default_worker_host,
    default_worker_password_ref,
    default_worker_user,
    resolve_password,
    ssh_connect,
    web_proxy_address,
    worker_login,
    worker_nodes,
    worker_port,
    worker_proxies,
)

# Encrypt-secret-text defaults: read the gitignored plaintext source that now lives inside
# the tool (dbabrain/secrets/) and write the committed encrypted store under dbabrain/data/.
DEFAULT_PLAINTEXT_SECRET = DBABRAIN_ROOT / "secrets" / "secret_text.json"
DEFAULT_ENCRYPTED_SECRET = DBABRAIN_ROOT / "data" / "encrypted_secret_text.json"


def _secret_key_from_env() -> str | None:
    """Passphrase fallback for commands that can run without an explicit ``--key``.

    This was a hard-coded base64 constant until 2026-08-06. Base64 is encoding, not
    protection: a tracked default put the live store's passphrase into every checkout,
    every clone and every image layer built from this source, so anyone with read access
    to the repository could decrypt ``data/encrypted_secret_text.json``. The environment
    variable is the same one the daemon already exports to every child process, so an
    operator who can run a deploy already has it set.
    """
    return resolve_key(None).strip() or None


def _own_passphrase(args: Any) -> str:
    """The passphrase for a command on another machine: ``--key`` / ``--key-base64``, else ``DBABRAIN_SECRET_KEY`` of this shell, else
    empty. ``worker-run`` took the flags alone, so whoever had set the variable, as every guide says, was told that there was none.
    A node's stand-in for its key opens nothing elsewhere and is never sent."""
    own = resolve_cli_key(getattr(args, "key", None), getattr(args, "key_base64", None)) or _secret_key_from_env() or ""
    return "" if own == BROKER_KEY else own


class _FirstWorkers(str):
    """A ``--user`` nobody typed: the first worker's, from config.json. Told apart from a typed one so that
    ``--host`` naming another worker[] entry takes that entry's own user."""


def _add_target(parser, *, require_user: bool = True) -> None:
    default_user = default_worker_user()
    default_user = _FirstWorkers(default_user) if default_user else default_user
    parser.add_argument("--host", "--ip", dest="host", default=None,
                        help="Worker host (default: first worker in config.json).")
    parser.add_argument("--node", dest="node", default=None,
                        help="The worker[] entry of config.json to act on, by node_id: its host, its container "
                             "and its tool root. Required when two nodes are two containers on one host.")
    # --user defaults to the worker's user in config.json; only required when none is set there. A node with
    # no worker at all is not asked for it here (1.5.0): argparse's "required: --user" told a new install
    # nothing - _resolve_host says there is no worker, and what one is.
    parser.add_argument("--user", default=default_user,
                        required=require_user and not default_user and default_worker_host() is not None,
                        help="SSH username (default: worker 'user' in config.json).")
    parser.add_argument("--password", default=None,
                        help="SSH password. If omitted, resolved from the secret store via the worker "
                             "'password_ref' + --key/--key-base64, else prompted.")
    parser.add_argument("--port", type=int, default=None,
                        help="SSH port (default: the worker's 'port' in config.json, else 22).")
    parser.add_argument("--key-base64", dest="key_base64", default=None,
                        help="Base64 secret passphrase (decrypts the SSH password ref and, for the "
                             "daemon, the runtime secrets).")
    parser.add_argument("--key", default=None, help="Secret passphrase (plaintext alternative to --key-base64).")


#: The commands that act on one of two nodes on a host by its container and its tool root alone. Every
#: other command reads a folder or a container it names itself somewhere - the full deploy's compose
#: file, the pull's data folder - and is not run against a second node on a host until it is built for
#: one: refused there, by name, rather than run on the first node's folder in silence.
_NODE_AWARE = frozenset({"deploy-code", "unlock-worker", "worker-status", "worker-run", "worker-prune",
                         "scheduler-handover"})


#: What puts a node up by stopping it: the full deploy and the start of a container by hand.
_STOPS_THE_NODE = frozenset({"deploy", "start-daemon"})


def _acts_on_one_node(args) -> bool:
    command = getattr(args, "command", "")
    # The push (`deploy --type ...`) writes named files under --remote-dir and nothing else.
    return command in _NODE_AWARE or (command == "deploy" and bool(getattr(args, "push_type", None)))


def _print_file(text: str) -> None:
    """A file that is printed is printed as the file is written: UTF-8.

    Through the console's own encoding a Windows shell (cp1252) has no arrow and no long dash, the
    runtime compose file's comments have both, and `node-compose` with no --output died on the first
    one - found by the first run of it on the master, 2026-12-22."""
    sys.stdout.flush()
    sys.stdout.buffer.write(text.encode("utf-8"))
    sys.stdout.buffer.flush()


def _node_acted_on(args, host: str | None):
    """The ``worker[]`` entry a command acts on, and the other entries on its host.

    ``--node`` names it. Without it the host decides - and a host that holds two nodes decides nothing:
    the command is refused, naming them, because the container and the folder it would fall back to are
    the first node's.
    """
    nodes = worker_nodes()
    if getattr(args, "rolling", False):
        # Both nodes of the host, in the order `control.rolling_deploy` decides: no one node's place is taken.
        if getattr(args, "node", None):
            raise SystemExit("--rolling upgrades both nodes of a host, in its own order: it takes no --node. "
                             "One node alone is deploy-code --node <node_id>.")
        if getattr(args, "apply_store_steps", False):
            # The node still on the old version would have the store changed under it while it schedules.
            raise SystemExit("--rolling and --apply-store-steps do not go together: a version that takes store "
                             "steps is not rolled - the other node would have the store changed under it. Stop "
                             "the other node's container, deploy this one with --node and --apply-store-steps, "
                             "then deploy the other.")
        on_host = [n for n in nodes if host and n.host == host]
        if len(on_host) != 2:
            raise SystemExit(f"--rolling upgrades the two nodes of one host one after the other; config.json names "
                             f"{len(on_host)} node(s) on {host or '(no host)'}"
                             + (f" ({', '.join(n.node_id for n in on_host)})" if on_host else "") + ".")
        from dbabrain.control import node_compose

        found = node_compose.collisions(on_host, worker_proxies())
        if found:
            raise SystemExit("config.json (worker[]): " + "; ".join(found) + ".")
        args.rolling_nodes = tuple(on_host)
        return None, ()
    if getattr(args, "node", None):
        node = next((n for n in nodes if n.node_id == args.node), None)
        if node is None:
            raise SystemExit(f"--node {args.node}: config.json names no such worker node. It names: "
                             f"{', '.join(n.node_id for n in nodes) or 'none'}.")
        if host and host != node.host:
            raise SystemExit(f"--node {args.node} is on {node.host} (config.json) and --host says {host}: give one.")
    else:
        on_host = [n for n in nodes if host and n.host == host]
        if len(on_host) > 1:
            raise SystemExit(f"config.json names {len(on_host)} nodes on {host} "
                             f"({', '.join(n.node_id for n in on_host)}): say which this acts on with --node "
                             "<node_id>.")
        node = on_host[0] if on_host else None
    if node is None:
        return None, ()
    return node, tuple(n for n in nodes if n.host == node.host and n.node_id != node.node_id)


def _take_the_nodes_place(args, node, others) -> None:
    """Point the command at *node*: its container and its tool root, where the node states them."""
    from dbabrain.control import node_compose

    if others:
        found = node_compose.collisions((node, *others), worker_proxies())
        if found:
            raise SystemExit("config.json (worker[]): " + "; ".join(found) + ".")
        if args.command in _STOPS_THE_NODE and not getattr(args, "push_type", None):
            # Two nodes are there so that a deploy stops nothing: the way that stops one is not taken.
            raise SystemExit(
                f"{args.command} stops the container it replaces, and {node.host} runs {len(others) + 1} nodes so that "
                "a deploy stops nothing: use deploy-code --rolling for the code, and deploy --type config --node "
                "<node_id> for the configuration, once for each node.")
        first_nodes = (node.container, node.remote_dir) == (DEFAULT_CONTAINER, DEFAULT_REMOTE_DIR)
        if not _acts_on_one_node(args) and not first_nodes:
            raise SystemExit(
                f"{args.command} is not built for a second node on one host yet: it reads {DEFAULT_REMOTE_DIR} "
                f"or container {DEFAULT_CONTAINER} somewhere by itself, and node {node.node_id} is "
                f"{node.remote_dir} / {node.container}. Built for it: {', '.join(sorted(_NODE_AWARE))} and the "
                "push (deploy --type).")
    for name, default in (("container", DEFAULT_CONTAINER), ("remote_dir", DEFAULT_REMOTE_DIR)):
        stated = getattr(node, name)
        if not stated or not hasattr(args, name):
            continue
        typed = getattr(args, name)
        if typed not in (default, stated):
            raise SystemExit(f"--{name.replace('_', '-')} {typed} and node {node.node_id}'s {name} {stated} "
                             "(config.json) name two places: give one.")
        setattr(args, name, stated)
    # The other nodes of the host, for the commands that must leave them alone (deploy-code, the prune).
    args.other_nodes = tuple((n.node_id, n.container, n.remote_dir) for n in others)


def _nodes_to_rekey(args) -> tuple:
    """Every node whose passphrase ``rotate-passphrase`` changes: all that ``worker[]`` names.

    The nodes read one runtime store, so its passphrase is one. Until 2.7 the first node was taken alone - the
    other, the one that schedules as often as not, went on with the old passphrase and opened nothing there - and then
    two nodes were refused. So a node is not chosen: with more than one, what would name one is refused."""
    from dbabrain.control import node_compose
    from dbabrain.control.passphrase_rotation import RotatedNode

    nodes = worker_nodes()
    if len(nodes) > 1:
        named = [option for option, typed in (("--node", args.node), ("--host", args.host), ("--port", args.port),
                                              ("--container", args.container != DEFAULT_CONTAINER),
                                              ("--remote-dir", args.remote_dir != DEFAULT_REMOTE_DIR)) if typed]
        if named:
            raise SystemExit(f"{args.command} changes the passphrase of every node that reads the runtime store "
                             f"({', '.join(n.node_id for n in nodes)}), or of none: it takes no {', '.join(named)}. "
                             "Nothing was changed.")
        found = node_compose.collisions(nodes, worker_proxies())
        if found:
            raise SystemExit("config.json (worker[]): " + "; ".join(found) + ".")
        rekeyed = []
        for node in nodes:
            user = node.user if isinstance(args.user, _FirstWorkers) or not args.user else str(args.user)
            if not user:
                raise SystemExit(f"--user: the SSH user on {node.host} (or worker[].user in config.json).")
            rekeyed.append(RotatedNode(node_id=node.node_id, host=node.host, user=user, port=worker_port(node.host),
                                       remote_dir=node.remote_dir or DEFAULT_REMOTE_DIR,
                                       container=node.container or DEFAULT_CONTAINER, password_ref=node.password_ref))
        return tuple(rekeyed)
    host = _resolve_host(args)
    return (RotatedNode(node_id=nodes[0].node_id if nodes and nodes[0].host == host else host, host=host,
                        user=str(args.user), port=args.port, remote_dir=args.remote_dir, container=args.container,
                        password_ref=worker_login(host)[1] or default_worker_password_ref() or ""),)


def _rotate_passphrase_command(args) -> int:
    import getpass as _getpass

    from dbabrain.control import passphrase_rotation

    nodes = _nodes_to_rekey(args)
    old_key = deploy_ops._daemon_secret_key(args.key_base64, args.key)
    if args.new_key_base64:
        new_key = resolve_cli_key(None, args.new_key_base64) or ""
    else:
        new_key = _getpass.getpass("NEW passphrase: ")
        if new_key != _getpass.getpass("NEW passphrase again: "):
            print("ERROR: the two do not match.", file=sys.stderr)
            return 2
    return passphrase_rotation.rotate_passphrase(nodes, old_key=old_key, new_key=new_key, password=args.password,
                                                 apply=args.apply)


def _resolve_host(args) -> str:
    node, others = _node_acted_on(args, args.host or (None if getattr(args, "node", None)
                                                      else default_worker_host()))
    host = node.host if node is not None else (args.host or default_worker_host())
    if not host:
        raise SystemExit("No --host given and no worker node in config.json: this node runs everything itself. "
                         "A worker - a second machine that runs the schedule while this one keeps the "
                         "configuration - is named in config.json's worker[] (docs/11_control_app.md, Part A).")
    if node is not None:
        _take_the_nodes_place(args, node, others)
    # A second node has its own login. A user that was typed stays; one left to config.json is
    # the user of the node reached, and the first worker's only where that node states none.
    if isinstance(getattr(args, "user", None), _FirstWorkers):
        args.user = worker_login(host)[0] or str(args.user)
    if hasattr(args, "user") and not getattr(args, "user", None):
        raise SystemExit(f"--user: the SSH user on {host} (or worker[].user in config.json).")
    if getattr(args, "port", None) is None:
        # Read for the host the command reaches, not worker[0]: a --host naming another worker
        # takes that node's port.
        args.port = worker_port(host)
    return host


def _add_drift_argument(parser) -> None:
    """How this run answers config drift between the store and ``data/``.

    A flag rather than only a prompt because a deploy runs from CI as well as from a keyboard, and
    an unattended run must be able to *declare* which side it trusts. What it may not do is
    proceed without saying — see :mod:`dbabrain.control.config_gate`.
    """
    parser.add_argument(
        "--on-config-drift", dest="on_config_drift", default="ask",
        choices=list(config_gate.DRIFT_CHOICES),
        help="What to do when the runtime store and this master's data/ disagree: "
             "ask (default, needs a terminal), adopt (rebuild data/ from the store), "
             "keep (ship data/ and re-sync the store from it), keep-own (keep only when the "
             "store equals the committed file - the drift is this master's own edit - else "
             "stop), abort.")


def _gate_config_records(data_dir: Path, names: list[str] | tuple[str, ...] | None = None, *,
                         report_only: bool = False) -> dict:
    """Refuse to ship a configuration file a reader would leave an active record of out (2.2).

    On 2026-12-15 14:40Z a push of an RMAN entry stating offload_delete_source true reached the worker,
    whose loader refused it - and, before 2.2, every backup with it, for 18 minutes. A reader now leaves
    only the broken record out (``lib.config_check``, the strict models), but a push that switches a record
    off by mistake is still the push to stop. Each file is judged the way a reader on the node will read it -
    ``config_check.refused``, in this process: the rule is lib's, so control asks no other app's CLI (rules
    R42). ``names`` limits it to a partial push's files; every configuration file in ``data_dir`` when not given.
    ``report_only`` (``--dry-run``) prints what would be refused and stops nothing."""
    from dbabrain.lib import config_check

    paths = [data_dir / name for name in names] if names is not None else sorted(data_dir.glob("*.json"))
    answers = {path.name: config_check.refused(path) for path in paths
               if path.is_file() and config_check.is_config_file(path)}
    stopping = False
    for name, answer in answers.items():
        for why in answer["whole"]:
            stopping = True
            print(f"ERROR: {name} cannot be read by the node: {why}", file=sys.stderr)
        for item in answer["left_out"]:
            stopping = stopping or item["active"]
            fields = "; ".join(f"{finding['field']}: {finding['detail']}" for finding in item["findings"])
            print(f"{'ERROR' if item['active'] else 'NOTE'}: {name}: {item['record']}"
                  f"{' (' + item['name'] + ')' if item.get('name') else ''} "
                  f"({'ACTIVE' if item['active'] else 'inactive'}) is left out by the node's reader - "
                  f"it breaks {item['object']}: {fields}", file=sys.stderr)
    result = {"ok": not stopping, "files": answers}
    if stopping:
        if report_only:
            print("DRY RUN: a real push would stop here - a file above loses an active record or cannot be read.",
                  file=sys.stderr)
            return result
        print("ERROR: not shipped - fix or switch off each ACTIVE record above first.", file=sys.stderr)
        raise SystemExit(2)
    print(f"configuration: {len(answers)} file(s) load whole" + (
        f", {sum(len(answer['left_out']) for answer in answers.values())} inactive record(s) left out"
        if any(answer["left_out"] for answer in answers.values()) else "") + ".")
    return result


def _node_name(args, host: str) -> str:
    """The node a push goes to, as config.json calls it - or its container and its host, where it names none."""
    node = next((n for n in worker_nodes() if n.host == host and (n.container or DEFAULT_CONTAINER) == args.container), None)
    return node.node_id if node is not None else f"{args.container} on {host}"


def _what_to_do_about_a_refusal(node_version: str, *, adopted: bool) -> str:
    if adopted:
        return ("What was asked about is the store's text (--on-config-drift adopt), which this master has not judged: a field "
                "of a newer version needs the node's code first (deploy-code); a wrong value is corrected on the console.")
    # `_gate_config_records` has read these very bytes, so what the node does not know is in this master's code.
    return (f"This master's own code (dbabrain {__version__}) reads them: give the node that code first (deploy-code), then push "
            "again." + (" Both state one version number: this tree has changed since the node's was built (bump-version)."
                        if node_version == __version__ else ""))


def _gate_what_the_node_reads(args, documents: dict[str, bytes], *, host: str, password: str, adopted: bool) -> None:
    """Refuse to give a node a file its own code cannot read (``control.node_reader``).

    Called with the bytes that would land and before anything is written - no file on the node, nothing in the store,
    nothing in this master's ``data/`` - so a refusal leaves the three as they were. A node that cannot be asked gets
    nothing either: that is not a word that it reads them. ``--push-when-not-asked`` is the operator's own word for a
    node that is down, and the output says the node was not asked. ``--dry-run`` asks too and stops nothing; with no
    passphrase to log in with it says that the node was not asked, for asking for one would make the plan wait."""
    names = ", ".join(sorted(documents))
    if not host:
        print("DRY RUN: the node was not asked whether it reads these files - no passphrase to log in to its host with "
              "(--key-base64). A real push asks it first.", file=sys.stderr)
        return
    node = _node_name(args, host)
    client = ssh_connect(host, args.user, password, args.port)
    try:
        answer = node_reader.ask(client, container=args.container, node=node, documents=documents)
    except node_reader.NodeNotAsked as exc:
        if args.push_when_not_asked:
            print(f"NOTE: node {node} was NOT asked whether it reads {names}: {exc}. Given to it all the same "
                  "(--push-when-not-asked): a file its version cannot read stops whatever reads it.", file=sys.stderr)
            return
        print(f"ERROR: node {node} could not be asked whether it reads {names}: {exc}. Nothing was written. Start its "
              "container and push again - a locked daemon answers too - or say --push-when-not-asked to give the files "
              "to a node that is down.", file=sys.stderr)
    else:
        for line in answer.notes:
            print(f"NOTE: node {node}: {line}", file=sys.stderr)
        if answer.ok:
            said = [f"it reads {', '.join(answer.read)}"] if answer.read else []
            said += [f"its version has no model to refuse {', '.join(answer.not_held)} by"] if answer.not_held else []
            print(f"node {node} (dbabrain {answer.version}) was asked: {'; '.join(said)}.")
            return
        for line in answer.refused:
            print(f"ERROR: node {node} (dbabrain {answer.version}): {line}", file=sys.stderr)
        print("ERROR: nothing was written: no file of this push, not the store, not this master's data/. "
              + _what_to_do_about_a_refusal(answer.version, adopted=adopted), file=sys.stderr)
    if args.dry_run:
        print("DRY RUN: a real push would stop here.", file=sys.stderr)
        return
    raise SystemExit(2)


def _gate_config_drift(args, *, files: tuple[str, ...] | list[str] = (),
                       report_only: bool = False, before_writing=None) -> None:
    """Stop a deploy that would silently revert what the web console changed.

    Skipped only when the store cannot be opened at all — a master with no access to the runtime
    store has no drift to detect, and refusing to deploy from it would be a new failure rather
    than a caught one. That case is reported, never swallowed.

    ``files`` scopes the gate to a partial push's own files. It still asks — that is the whole
    point of the gate, and a push is exactly as capable of reverting a console edit as a deploy
    is — but it asks about what is being shipped rather than about every catalogued file.

    ``report_only`` is for ``--dry-run``: the drift is printed and nothing is decided. A plan that
    rewrote ``data/`` or the store on its way to changing nothing would be a plan that lies.

    ``before_writing`` is handed the files the answer would rewrite (``config_gate.resolve``) before either side is.
    """
    let_go = before_writing or (lambda _landing: None)
    try:
        from dbabrain.lib.config import load_config
        from dbabrain.db.config_store import ConfigStore
        from dbabrain.lib import secret_text

        secret_text.set_key_env(getattr(args, "key", None), getattr(args, "key_base64", None))
        store = ConfigStore.from_config(load_config())
    except Exception as exc:  # noqa: BLE001 - see docstring.
        print(f"NOTE: config drift not checked ({exc}); the deploy will ship data/ as it is.",
              file=sys.stderr)
        let_go({})
        return
    if report_only:
        drifted = config_gate.attribute(store, config_gate.check(store, files=files))
        if drifted:
            print(config_gate.describe(drifted), file=sys.stderr)
            print("  --dry-run: not resolved. A real push asks this before it uploads.",
                  file=sys.stderr)
        let_go(config_gate.landing(store, files=files)
               if drifted and getattr(args, "on_config_drift", "ask") == "adopt" else {})
        return
    config_gate.resolve(store, decision=getattr(args, "on_config_drift", "ask"),
                        files=files, actor="deploy-gate", before_writing=before_writing)


def _refresh_encrypted_secret_store(*, key: str | None, key_base64: str | None) -> None:
    """Re-encrypt the plaintext secret source into the committed store before a deploy.

    A deploy always ships ``data/encrypted_secret_text.json``, so refresh it from the
    plaintext source first — that way ``deploy`` alone picks up secret edits without a
    separate ``encrypt-secret-text`` run. Falls back to ``DBABRAIN_SECRET_KEY`` when no
    ``--key``/``--key-base64`` is given. Skipped (with a notice) when the plaintext source
    is absent, e.g. a tree that only carries the already-encrypted store.
    """
    resolved = resolve_cli_key(key, key_base64) if (key or key_base64) else _secret_key_from_env()
    if not resolved:
        # Say so rather than skipping quietly: without a key the deploy still ships the
        # encrypted store, so a secret edited in the plaintext source would reach the
        # worker as its previous value and the failure would only surface at connect time.
        print("NOTE: no --key/--key-base64 and no DBABRAIN_SECRET_KEY; "
              "shipping the existing encrypted store without refreshing it.")
        return
    if not DEFAULT_PLAINTEXT_SECRET.exists():
        print(f"NOTE: plaintext secret source not found ({DEFAULT_PLAINTEXT_SECRET}); "
              "shipping the existing encrypted store as-is.")
        return
    # 2.3: no ref is carried over any more - what the node itself wrote (its proof of contact with dbabrain.dev, its
    # contact window, its token and certificate) lives in the runtime store the master and the worker share
    # (db.node_certificate), never in this file.
    _refuse_a_refresh_that_would_drop_refs(resolved)
    count = encrypt_secret_text_file(DEFAULT_PLAINTEXT_SECRET, DEFAULT_ENCRYPTED_SECRET, resolved)
    print(f"Refreshed encrypted secret store: {count} secrets -> {DEFAULT_ENCRYPTED_SECRET}")


def _refuse_a_refresh_that_would_drop_refs(key: str, *, report_only: bool = False) -> None:
    """Stop the deploy, before anything is written or shipped, when the refresh would lose a ref.

    The refresh rebuilds the encrypted store from the plaintext source alone, so a ref set only into the
    encrypted store (``secret-set``, a session) went with it - on 2026-12-14 six refs were gone for ~15 minutes,
    said only by a WARNING after the fact. The code never removes a secret by itself: each ref is named and the
    operator chooses - keep it by adding it to the plaintext source, or remove it on purpose with
    ``secret-remove``. ``report_only`` is ``--dry-run``: the same names, nothing decided.
    """
    dropped = _refs_only_in_the_encrypted_store(key)
    if not dropped:
        return
    print(f"ERROR: the secret refresh would drop {len(dropped)} ref(s) held only in {DEFAULT_ENCRYPTED_SECRET} "
          f"(not in {DEFAULT_PLAINTEXT_SECRET}): {', '.join(dropped)}.", file=sys.stderr)
    print(f"  To keep a ref: add it with its value to {DEFAULT_PLAINTEXT_SECRET}.\n"
          "  To remove a ref: `python -m dbabrain.common.cli secret-remove -` with {\"ref\": ..., \"value\": ...} "
          "on stdin.\n  Then run this again.", file=sys.stderr)
    if report_only:
        print("DRY RUN: a real push would stop here - nothing written, nothing shipped.", file=sys.stderr)
        return
    print("ERROR: not shipped - nothing was written or sent.", file=sys.stderr)
    raise SystemExit(2)


def _refs_only_in_the_encrypted_store(key: str) -> list[str]:
    """What the refresh would lose: every ref held only in the encrypted store, by name - said, never guessed at.
    No plaintext source means there is no refresh (it ships the store as it is), so nothing to lose."""
    if not DEFAULT_PLAINTEXT_SECRET.exists():
        return []
    if not DEFAULT_ENCRYPTED_SECRET.exists():
        return []
    from dbabrain.lib.secret_text import load_secret_text_file

    held = load_secret_text_file(DEFAULT_ENCRYPTED_SECRET, key=key)
    plain = {ref for ref in load_secret_text_file(DEFAULT_PLAINTEXT_SECRET) if not str(ref).startswith("_")}
    return sorted(set(held) - plain)


def _pull_node_config_command(args) -> int:
    """The carry-back for a node that is a directory rather than the worker container.

    `dbabrain` is the origin for code and for deliberate configuration, but the bot and the console
    *create* config on whichever node runs the estate, and that is the one flow that has to come
    back here. Over SSH `worker-pull-data-config` does it; the estate now runs from an ordinary
    directory on a PC, where nothing did — so it was being done by hand.
    """
    from dbabrain.control import worker_data

    try:
        changes = worker_data.merge_node_config(
            from_node_path=args.from_node_path, dry_run=args.dry_run)
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except worker_data.WorkerConfigUnreadable as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.merge_secrets:
        try:
            key = resolve_cli_key(args.key, args.key_base64) or _secret_key_from_env()
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        if not key:
            print("ERROR: --merge-secrets needs --key/--key-base64 or DBABRAIN_SECRET_KEY: both "
                  "stores have to be decrypted to be unioned.", file=sys.stderr)
            return 2
        try:
            status = worker_data.merge_node_secrets(
                from_node_path=args.from_node_path, key=key, dry_run=args.dry_run)
        except worker_data.SecretMergeConflict as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        print(f"secret store: {status}")

    print(f"\nNot carried back, by design: {', '.join(worker_data.NEVER_CARRIED_BACK)} - "
          "a node's own store declaration and its getUpdates cursor are per-node state, and "
          "copying either one back breaks the node it came from or the one it lands on.")
    return 0


def _push_command(args) -> int:
    """``deploy --type ...`` — upload named config/assets and nothing else.

    Everything a full deploy does that a push does not is a deliberate omission, documented at
    :func:`dbabrain.control.deploy.push_selected`. What a push keeps is the **drift gate**: the
    store is shared with the worker and the web console writes to it, so a push of
    ``sql_targets.json`` can revert a console edit exactly as a deploy can. It is asked scoped to
    the files being pushed — a question about files this run does not carry is one it cannot
    answer. And it has a question of its own: a push brings a file and no code, so the node's own
    reader is asked first whether it can read it (:func:`_gate_what_the_node_reads`).
    """
    from dbabrain.lib import deploy_selection
    from dbabrain.lib.data_files import DataFileError

    if args.merge_worker:
        print("ERROR: --merge and --type are different operations. --merge pulls the worker's own "
              "config back before rebuilding everything; --type ships named files one way. Run "
              "the full deploy with --merge first if the bot has registered something.",
              file=sys.stderr)
        return 2
    try:
        selected = deploy_selection.select_push_files(
            tool_root=DBABRAIN_ROOT, push_type=args.push_type, names=args.file_names,
            # Explicit, so the tree being read and the manifest deciding what may leave it are
            # never two different trees.
            data_dir=DBABRAIN_ROOT / "data")
    except (deploy_selection.PushSelectionError, DataFileError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    # Catalogued config is `data/<name>.json`; `data/ssh_keys/<key>` is estate material with no
    # store record, so it is not part of the drift question.
    config_names = [Path(item.relative).name for item in selected
                    if item.relative.startswith("data/") and item.relative.count("/") == 1]
    if config_names:
        _gate_config_records(DBABRAIN_ROOT / "data", config_names, report_only=args.dry_run)
    # The host before the drift gate: the node is asked between the gate's answer and what it writes. A plan with no
    # passphrase reaches no host - resolve_password() would sit waiting for a password it may never be given.
    # The node's place - its folder, its container - is config.json's word, so a plan has it whether or not it logs in: it named the
    # first node's folder whatever --node said, while the push itself went to the right one.
    host = password = ""
    place = _resolve_host(args) if not args.dry_run or args.host or getattr(args, "node", None) or default_worker_host() else ""
    if not args.dry_run or (config_names and (args.password or args.key or args.key_base64 or _secret_key_from_env())):
        host = place
        password = resolve_password(args.password, host=host, user=args.user,
                                    key_base64=args.key_base64, key=args.key,
                                    password_ref=worker_login(host)[1] or default_worker_password_ref())
    asked: dict[str, bytes] = {}
    if config_names:
        def ask_the_node(landing: dict[str, bytes]) -> None:
            asked.update({name: landing[name] if name in landing else (DBABRAIN_ROOT / "data" / name).read_bytes()
                          for name in config_names})
            _gate_what_the_node_reads(args, asked, host=host, password=password, adopted=bool(landing))

        _gate_config_drift(args, files=config_names, report_only=args.dry_run, before_writing=ask_the_node)
        if DEFAULT_ENCRYPTED_SECRET.name in config_names and not args.dry_run:
            _refresh_encrypted_secret_store(key=args.key, key_base64=args.key_base64)
        elif DEFAULT_ENCRYPTED_SECRET.name in config_names:
            resolved = (resolve_cli_key(args.key, args.key_base64) if (args.key or args.key_base64)
                        else _secret_key_from_env())
            if resolved:
                _refuse_a_refresh_that_would_drop_refs(resolved, report_only=True)
    else:
        print("No data/*.json in this push, so the store/data drift gate does not apply to it.")

    if args.dry_run:
        deploy_ops.push_selected(host="", user="", password="", remote_dir=args.remote_dir,
                                 files=selected, dry_run=True)
        return 0
    # The secret store is sealed anew above; no version holds a model of it.
    changed = sorted(name for name, content in asked.items() if name != DEFAULT_ENCRYPTED_SECRET.name
                     and (DBABRAIN_ROOT / "data" / name).read_bytes() != content)
    if changed:
        print(f"ERROR: {', '.join(changed)} changed since the node was asked about it - somebody else is writing this "
              "master's data/. No file was uploaded; push again.", file=sys.stderr)
        return 2
    deploy_ops.push_selected(host=host, user=args.user, password=password, port=args.port,
                             remote_dir=args.remote_dir, files=selected, dry_run=False)
    return 0


def _request_types_command(args) -> int:
    """The static types of every common.cli request and answer, rendered from the reference.

    Master-side tooling, like ``bump-version``: the two files are part of the source tree, so the
    command that writes them runs where the source is. Without ``--write`` it only says whether they
    are current - the guard in ``tests/control/test_cli_types_match_the_reference.py`` asks the same question.
    It reads the packaged copy of the reference (R18 holds the three copies equal), so the answer
    does not depend on the directory it is run from.
    """
    from dbabrain.lib import request_types, shared_objects

    package = Path(__file__).resolve().parents[1]
    reference = shared_objects.load(package / "common" / "catalogue")
    targets = {
        package / "lib" / "cli_types.py": request_types.render(reference),
        package / "transport" / "common_cli.pyi": request_types.render_transport_stub(reference),
        # The run-time half (2.2): every object a strict pydantic model.
        package / "lib" / "models.py": request_types.render_models(reference),
    }
    stale = [path for path, text in targets.items()
             if not path.exists() or path.read_text(encoding="utf-8") != text]
    for path in stale:
        if args.write:
            path.write_text(targets[path], encoding="utf-8", newline="\n")
            print(f"wrote {path.relative_to(package.parent)}")
        else:
            print(f"stale: {path.relative_to(package.parent)} - run request-types --write")
    if not stale:
        print("request types are current")
    return 1 if stale and not args.write else 0


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    bump = sub.add_parser("bump-version", help="Bump dbabrain/lib/version.py __version__.")
    bump.add_argument("--part", choices=["major", "minor", "patch"], default="patch")
    bump.add_argument("--set", dest="set_to", default=None, help="Set the version explicitly.")
    bump.add_argument("--dry-run", action="store_true")

    types = sub.add_parser(
        "request-types",
        help="Check that lib/cli_types.py and transport/common_cli.pyi match the reference; "
             "--write rewrites them.")
    types.add_argument("--write", action="store_true",
                       help="Rewrite the two generated files from the reference.")

    lock = sub.add_parser(
        "lockdown",
        help="Stop every destructive step - prune, delete, restore over a database, SQL that writes - "
             "while an attack is looked at. Backups, the scrub and alerts keep running.")
    lock.add_argument("action", choices=["on", "off", "status"])
    lock.add_argument("--reason", default="", help="on: why. Required.")
    lock.add_argument("--note", default="", help="off: why it is safe to. Required.")
    lock.add_argument("--by", default="", help="Who; default this login.")
    lock.add_argument("--config", default=None, help="config.json of the node whose store holds it.")
    lock.add_argument("--key-base64", dest="key_base64", default=None,
                      help="Base64 secret passphrase, for a store whose password is in the secret store.")
    lock.add_argument("--key", default=None, help="Secret passphrase (plaintext alternative).")
    lock.add_argument("--confirm", default="", help="on / off: 'yes', when not at a terminal.")

    build = sub.add_parser("build-image", help="Build the image + deploy bundle locally.")
    build.add_argument("--platform", default="linux/amd64")
    build.add_argument("--no-cache", action="store_true")
    build.add_argument("--skip-build", action="store_true")
    # The drift gate opens the runtime store, which on this tree is PostgreSQL behind a secret.
    # Without these, build-image could only check drift when the passphrase happened to be in the
    # environment — and would quietly skip the check when it was not.
    build.add_argument("--key-base64", dest="key_base64", default=None,
                       help="Base64 secret passphrase, for the config-drift check.")
    build.add_argument("--key", default=None,
                       help="Secret passphrase (plaintext alternative to --key-base64).")
    _add_drift_argument(build)

    copy = sub.add_parser("copy", help="Copy the deploy bundle to the worker over SFTP.")
    _add_target(copy)
    copy.add_argument("--remote-dir", default=DEFAULT_REMOTE_DIR)

    start = sub.add_parser("start-daemon", help="Load the image and (re)start the worker daemon.")
    _add_target(start)
    start.add_argument("--remote-dir", default=DEFAULT_REMOTE_DIR)
    start.add_argument("--container", default=DEFAULT_CONTAINER)
    start.add_argument("--node-role", default="worker", choices=["master", "worker"])

    dc = sub.add_parser("deploy-code",
                        help="Ship the code only: build the image here, load it on the worker, point its "
                             "compose file at it, run upgrade-config and sync-config in it, start. The "
                             "worker keeps its own data/, assets/ and config.json. A plan unless --apply.")
    _add_target(dc)
    dc.add_argument("--remote-dir", default=DEFAULT_REMOTE_DIR)
    dc.add_argument("--container", default=DEFAULT_CONTAINER)
    dc.add_argument("--platform", default="linux/amd64")
    dc.add_argument("--skip-build", action="store_true", help="Use the image already built here.")
    dc.add_argument("--image-tar", default=None,
                    help="An image tar built elsewhere (docker save of dbabrain:<this version>) - no Docker here.")
    dc.add_argument("--image-id", default="",
                    help="With --image-tar: the image id it was built with (sha256:...); the worker's load is held to it.")
    dc.add_argument("--apply", action="store_true",
                    help="Do it. Without it the worker is read and the plan printed; nothing is built or changed.")
    dc.add_argument("--rolling", action="store_true",
                    help="Both nodes of a host, one after the other, with no stop of what runs: the node that "
                         "stands by first; the new container held to its list (image, version, unlocked, "
                         "reporting, health path, command layer) before the scheduler lease moves to it; the old "
                         "holder's runs left to end; then the second container. Any line not met stops it there "
                         "and says so; run again, it goes on from what it reads. Takes no --node.")
    dc.add_argument("--apply-store-steps", action="store_true",
                    help="Take the store's steps the new version asks for (db store-steps) before the container is "
                         "stopped. Without it a step left stops the deploy there, the old container still running.")

    dep = sub.add_parser("deploy", help="build-image -> copy -> start-daemon in one shot.")
    _add_target(dep)
    dep.add_argument("--remote-dir", default=DEFAULT_REMOTE_DIR)
    dep.add_argument("--container", default=DEFAULT_CONTAINER)
    dep.add_argument("--node-role", default="worker", choices=["master", "worker"])
    dep.add_argument("--platform", default="linux/amd64")
    dep.add_argument("--no-cache", action="store_true")
    dep.add_argument("--skip-build", action="store_true")
    _add_drift_argument(dep)
    # Default changed on 2026-08-11: the master is the source of truth, and a deploy ships it.
    #
    # It was the other way round from 2.24.00, after a deploy destroyed config registered through
    # the bot. That merge also made the
    # master un-editable for the fields the worker owns: `metrics.metric_overrides` is
    # worker-owned, so editing a severity map on the master and deploying silently restored the
    # worker's copy — over the master's file, before the build, so the edit was lost on both
    # sides. Making a deliberate master-side change required knowing that and working around it.
    #
    # The old failure is now the operator's to avoid by passing --merge; the new one is not
    # avoidable at all. deploy() prints what will be overwritten either way.
    dep.add_argument("--merge", dest="merge_worker", action="store_true",
                     help="Merge worker-added config (SQL tasks/targets, Telegram groups/users, "
                          "docker db connections) and .sql scripts back into the master BEFORE "
                          "building. Use it when the bot has registered things on the worker since "
                          "the last deploy. Without it the deploy is master -> worker and DELETES "
                          "anything registered through the bot since the last deploy.")
    dep.add_argument("--no-merge-worker", dest="merge_worker", action="store_false",
                     help="Deprecated no-op kept so existing runbook lines keep working; this is "
                          "now the default.")
    dep.set_defaults(merge_worker=False)
    # The fast path. A config edit or a new .sql needs neither an image nor a restart — data/ and
    # assets/ are bind mounts on the worker and the scheduler re-reads its commands every scan —
    # so `deploy --type ...` uploads exactly what is named and stops there. Same command as the
    # full deploy on purpose: the operator's question is "ship this", and the answer should not be
    # a different verb depending on what "this" is.
    dep.add_argument("--type", dest="push_type", default=None,
                     help="Push only part of the tree instead of building and restarting: "
                          "'config' (the catalogued data/*.json), 'assets', a subtree such as "
                          "'assets/tasks' (backslashes are fine), 'data/ssh_keys', or 'config.json' "
                          "(the tool root's, alone; read at the worker's next unlock).")
    # --file_name too: it is what the runbook line says, and an operator who typed the underscore
    # form should not get 'unrecognized arguments' for a spelling.
    dep.add_argument("--file-name", "--file_name", dest="file_names", action="append", default=[],
                     metavar="NAME",
                     help="With --type, push only the files matching NAME: a filename, a path "
                          "under the type, or a glob ('sql_targets.json', 'oracle/*.sql'). "
                          "Repeatable. A NAME that matches nothing is an error, never an empty "
                          "push reported as success.")
    dep.add_argument("--dry-run", dest="dry_run", action="store_true",
                     help="With --type, list what would be uploaded, ask the node whether it reads the "
                          "data/*.json among it (with --key-base64), and change nothing.")
    dep.add_argument("--push-when-not-asked", dest="push_when_not_asked", action="store_true",
                     help="With --type, push although the node could not be asked whether its version reads the "
                          "files - its container is stopped or gone. A node that answers no still gets nothing.")

    pull = sub.add_parser(
        "pull-node-config",
        help="Carry back what a LOCAL node registered (bot/console) into this master's data/.")
    pull.add_argument("--from", dest="from_node_path", required=True, metavar="PATH",
                      help="The node's data/ directory, e.g. V:/Projects/dbabrain_soak_20260909/data")
    pull.add_argument("--merge-secrets", action="store_true",
                      help="Also union the node's encrypted secret store. Needs --key/--key-base64; "
                           "a ref differing on both sides refuses and writes nothing.")
    pull.add_argument("--key-base64", dest="key_base64", default=None,
                      help="Base64 secret passphrase, for --merge-secrets.")
    pull.add_argument("--key", default=None, help="Secret passphrase (plaintext alternative).")
    pull.add_argument("--dry-run", action="store_true",
                      help="Report what would be carried back and write nothing.")

    exp = sub.add_parser(
        "export-public",
        help="Write the filtered public tree: what dba-brain receives, and nothing else.")
    exp.add_argument("target", help="Directory to write. Must be empty.")
    exp.add_argument("--plan-only", action="store_true",
                     help="Report what would be written and change nothing.")
    exp.add_argument("--force", action="store_true",
                     help="Empty the target first. Without it a non-empty target is refused.")
    exp.add_argument("--allow-binary", action="append", default=[], metavar="PATH",
                     help="Ship one non-text file, by repo-relative path. Repeatable.")
    exp.add_argument("--allow-inside-git", action="store_true",
                     help="Write into a repository that has a remote. Refused by default: a public "
                          "tree in a checkout that can push is one command from an early release. "
                          "Use it deliberately when updating a repository that is already public.")
    exp.add_argument("--skip-scan", action="store_true",
                     help="Do not run check-identifiers over the result. For debugging only.")

    inv = sub.add_parser("inventory-health", help="Build health overlay on the worker, fetch, merge canonical JSON.")
    _add_target(inv)
    inv.add_argument("--container", default=DEFAULT_CONTAINER)
    inv.add_argument("--days", type=int, default=2)
    inv.add_argument("--date", default=None)
    inv.add_argument("--inventory", default=str(inventory_ops.DEFAULT_INVENTORY))
    inv.add_argument("--snapshot-dir", default=str(inventory_ops.DEFAULT_SNAPSHOT_DIR))
    inv.add_argument("--container-runtime", default=inventory_ops.DEFAULT_CONTAINER_RUNTIME)
    inv.add_argument("--host-runtime", default=inventory_ops.DEFAULT_HOST_RUNTIME)
    inv.add_argument("--dry-run", action="store_true")

    enc = sub.add_parser("encrypt-secret-text",
                         help="Encrypt the plaintext secret source (dbabrain/secrets/secret_text.json) into "
                              "the committed dbabrain/data/encrypted_secret_text.json store.")
    enc.add_argument("--source", default=str(DEFAULT_PLAINTEXT_SECRET),
                     help=f"Plaintext secrets JSON (default {DEFAULT_PLAINTEXT_SECRET}).")
    enc.add_argument("--dest", default=str(DEFAULT_ENCRYPTED_SECRET),
                     help=f"Encrypted output JSON (default {DEFAULT_ENCRYPTED_SECRET}).")
    enc.add_argument("--key", default=None, help="Encryption passphrase (plaintext alternative to --key-base64).")
    enc.add_argument("--key-base64", "--key_base64", dest="key_base64", default=None,
                     help="Base64-encoded UTF-8 encryption passphrase. Defaults to the built-in project key.")

    # `inventory-summary` and `inventory-workflow` were here until 0.24.0 - each did a job another
    # command does (rules R43): the summary is `common.cli inventory-summary`, the workflow is the
    # worker's `reports.cli inventory-workflow`, run here with `worker-run`.

    ws = sub.add_parser("worker-status",
                        help="Check the worker daemon: container up?, version, and per-app last-run "
                             "status/due + metric freshness (read-only).")
    _add_target(ws)
    ws.add_argument("--container", default=DEFAULT_CONTAINER)
    ws.add_argument("--remote-dir", default=DEFAULT_REMOTE_DIR,
                    help="Worker bundle dir (host). Reports are read from <remote-dir>/runtime/reports.")
    ws.add_argument("--json", dest="as_json", action="store_true", help="Emit the in-container status as JSON.")
    ws.add_argument("--no-metrics", dest="no_metrics", action="store_true", help="Skip the metric-freshness section.")

    wr = sub.add_parser("worker-run",
                        help="Run an arbitrary command inside the worker container, e.g. "
                             "worker-run --key-base64 K -- python -m dbabrain.reports.cli inventory-workflow --days 7 --beauty 1")
    _add_target(wr)
    wr.add_argument("--container", default=DEFAULT_CONTAINER)
    wr.add_argument("--on-host", dest="on_host", action="store_true",
                    help="Run on the worker HOST, not in the container (compose, docker pull, "
                         "bind mounts). One quoted argument is run as a shell line.")
    wr.add_argument("--sudo", action="store_true",
                    help="With --on-host: run under sudo, fed the SSH password.")
    wr.add_argument("cmd", nargs=argparse.REMAINDER,
                    help="The command to run in the worker container (put it after `--`).")

    rp = sub.add_parser("rotate-passphrase",
                        help="Change the secret store's passphrase on the master and every worker node: the "
                             "nodes stopped, the runtime store's envelopes re-sealed as new rows (the old retired), "
                             "every secret store sealed again, the nodes started and unlocked. Stopped half way, the "
                             "same command goes on from there. A plan unless --apply.")
    _add_target(rp)
    rp.add_argument("--new-key-base64", dest="new_key_base64", default=None,
                    help="The NEW passphrase, base64 (prompted when left out). --key / --key-base64 is the old one.")
    rp.add_argument("--remote-dir", default=DEFAULT_REMOTE_DIR)
    rp.add_argument("--container", default=DEFAULT_CONTAINER)
    rp.add_argument("--apply", action="store_true", help="Do it. Without it every store is read and the plan printed.")

    sw = sub.add_parser("seal-worker",
                        help="Move the worker's files from clear to its sealed tree, once: seal every "
                             "file in a one-off container and prove each, move the clear tree to archive/ for the "
                             "operator to delete, switch the compose file, start and unlock. A plan unless --apply.")
    _add_target(sw)
    sw.add_argument("--recovery-recipient", dest="recovery_recipients", action="append", default=[],
                    help="An age1... public key whose private half the operator keeps off every machine; required "
                         "with --apply, may be given more than once.")
    sw.add_argument("--remote-dir", default=DEFAULT_REMOTE_DIR)
    sw.add_argument("--container", default=DEFAULT_CONTAINER)
    sw.add_argument("--apply", action="store_true", help="Do it. Without it the worker is read and the plan printed.")

    nc = sub.add_parser("node-compose",
                        help="Write the compose file of one worker node from the runtime compose file and the "
                             "fields its worker[] entry states (container, web_publish, unlock_dir, network, "
                             "network_external, network_subnet) - for two containers on one host. "
                             "Printed, or written to --output; nothing is sent to a host or started.")
    nc.add_argument("--node", required=True, help="The worker[] entry of config.json, by node_id.")
    nc.add_argument("--template", default=str(DBABRAIN_ROOT / "docker-compose.runtime.yml"),
                    help="The runtime compose file the node's file is written from.")
    nc.add_argument("--output", default=None, help="Where to write it (default: printed).")

    pc = sub.add_parser("proxy-compose",
                        help="Write the reverse proxy of one host - haproxy.cfg and its docker-compose.yml - from "
                             "the host's worker_proxy[] entry, its nodes' web_address and web.proxy_address of "
                             "webhost_config.json: one address in front of two nodes' consoles, sent to the node "
                             "that holds the scheduler lease. Printed, or written into --output-dir; "
                             "nothing is sent to a host or started.")
    pc.add_argument("--host", required=True, help="The host whose proxy this is (worker_proxy[].host).")
    pc.add_argument("--output-dir", default=None,
                    help="The folder to write haproxy.cfg and docker-compose.yml into (default: printed).")

    sh = sub.add_parser("scheduler-handover",
                        help="On an estate of two nodes: move the scheduler lease between them without "
                             "a stop. Runs db.cli scheduler-handover in the container of the node reached (--host). "
                             "deploy-code does this by itself before it stops a node that schedules.")
    _add_target(sh)
    sh.add_argument("--container", default=DEFAULT_CONTAINER)
    sh.add_argument("--away", action="store_true",
                    help="The node reached gives the lease to the one other node that is reporting.")
    sh.add_argument("--take", action="store_true", help="The node reached takes the lease.")
    sh.add_argument("--to-node", dest="to_node", default="",
                    help="The node identity that takes the lease, as db.cli scheduler-status lists it.")
    sh.add_argument("--cancel", action="store_true", help="Withdraw an ask not yet taken.")
    sh.add_argument("--wait", action="store_true",
                    help="With --away: follow the lease until it has moved and the node reached has no run in "
                         "flight (up to its handover_wait_seconds).")

    wu = sub.add_parser("unlock-worker",
                        help="Hand the worker's daemon its passphrase: it starts locked after every start, restart "
                             "or reboot and runs nothing until then. Written into its tmpfs unlock file "
                             "through docker exec, read once and removed by the daemon.")
    _add_target(wu)
    wu.add_argument("--container", default=DEFAULT_CONTAINER)
    wu.add_argument("--force", action="store_true",
                    help="Write it even when the daemon already says unlocked (a container just recreated).")
    wu.add_argument("--wait-seconds", type=int, default=90,
                    help="How long to wait for the daemon to take it; a file not taken is removed again.")

    cr = sub.add_parser("capture-reports",
                        help="Copy the worker's published report pages down over its web host, signed in as a console "
                             "account (its password from the secret store, WEB_CONSOLE_<USERNAME>): the source "
                             "build-showcase reads (data/showcase.json). A link outside the report root is never "
                             "fetched; a capture folder already holding files is moved to runtime/archive/ first.")
    cr.add_argument("--username", required=True, help="The console account to sign in as.")
    cr.add_argument("--url", default=None,
                    help="The web host, http://host:port (default: the first worker in config.json on this node's "
                         "web host port).")
    cr.add_argument("--output", default=None, help="Where to write the pages (default runtime/reports_capture).")
    cr.add_argument("--key-base64", dest="key_base64", default=None, help="Base64 secret passphrase.")
    cr.add_argument("--key", default=None, help="Secret passphrase (prefer --key-base64 or DBABRAIN_SECRET_KEY).")

    wp = sub.add_parser("worker-prune",
                        help="The worker holds one dbabrain: list (or with --apply remove) every other dbabrain "
                             "image and what deploys left behind (pre_deploy_*, image tars, config_upgrade/). "
                             "Refuses when the container is not running. deploy and deploy-code end with it.")
    _add_target(wp)
    wp.add_argument("--remote-dir", default=DEFAULT_REMOTE_DIR)
    wp.add_argument("--container", default=DEFAULT_CONTAINER)
    wp.add_argument("--apply", action="store_true", help="Remove. Without it the worker is read and the list printed.")

    from dbabrain.control import worker_data as _wd
    pp = sub.add_parser("worker-pull-data-config",
                        help="Copy updated data/ config files from the worker back to the master.")
    _add_target(pp)
    pp.add_argument("--from-worker-path", dest="from_worker_path", default=_wd.DEFAULT_WORKER_DATA_PATH,
                    help=f"Worker data dir on the host (default {_wd.DEFAULT_WORKER_DATA_PATH}).")
    pp.add_argument("--to-master-path", dest="to_master_path", default=_wd.DEFAULT_MASTER_DATA_PATH,
                    help="Master data dir to copy into (default the repo's data/).")
    pp.add_argument("--files", nargs="+", default=None,
                    help="Specific file names to pull (default: the docker-db connection registry).")
    pp.add_argument("--all-json", dest="all_json", action="store_true",
                    help="Pull every *.json in the worker data dir (excludes the secret store).")
    pp.add_argument("--include-secrets", dest="include_secrets", action="store_true",
                    help="Also pull the encrypted secret store (off by default). On its own this "
                         "OVERWRITES the master's store with the worker's — see --merge-secrets.")
    pp.add_argument("--merge-secrets", dest="merge_secrets", action="store_true",
                    help="Merge the worker's secret store into the master's instead of overwriting "
                         "it, then synchronize the merged refs into the master's plaintext source: "
                         "master-only refs are kept, and a ref whose value differs between stores "
                         "is reported as a conflict and nothing is written. "
                         "Needs --key/--key-base64 to decrypt both stores.")
    pp.add_argument("--plaintext-secret-path", dest="plaintext_secret_path",
                    default=_wd.DEFAULT_PLAINTEXT_SECRET_PATH,
                    help="Plaintext secret source synchronized by --merge-secrets "
                         f"(default {_wd.DEFAULT_PLAINTEXT_SECRET_PATH}).")
    pp.add_argument("--overwrite", action="store_true", help="Overwrite files that already exist on the master.")
    pp.add_argument("--writeback-config", dest="writeback_config", action="store_true",
                    help="Preset: pull the worker-owned config files (sql_commands.json, sql_targets.json, "
                         "app_commands.json) with overwrite so the master picks up runtime edits.")
    pp.add_argument("--include-sql", dest="include_sql", action="store_true",
                    help="Also mirror the worker's sql/ tree (*.sql task scripts) back to the master.")
    pp.add_argument("--root-config", dest="root_config", nargs="?", default=None,
                    const=_wd.DEFAULT_WORKER_ROOT_CONFIG_COPY, metavar="TO_PATH",
                    help="Pull only the worker's tool-root config.json (opened here on a sealed worker - "
                         "give --key-base64), to TO_PATH (default "
                         f"{_wd.DEFAULT_WORKER_ROOT_CONFIG_COPY}); never onto the master's own config.json.")
    pp.add_argument("--dry-run", action="store_true", help="Print what would be copied without copying.")

    cc = sub.add_parser("worker-config-compare",
                        help="Is every data/*.json the same on the master and the worker? Reads both, changes nothing.")
    _add_target(cc)
    cc.add_argument("--from-worker-path", dest="from_worker_path", default=_wd.DEFAULT_WORKER_DATA_PATH,
                    help=f"Worker data dir on the host (default {_wd.DEFAULT_WORKER_DATA_PATH}).")
    cc.add_argument("--master-path", dest="master_path", default=_wd.DEFAULT_MASTER_DATA_PATH,
                    help="Master data dir (default the repo's data/).")
    cc.add_argument("--files", nargs="+", default=None,
                    help="Only these file names (default: every file the manifest lets travel, the secret store left out).")

    wc = sub.add_parser("worker-create-db-docker",
                        help="Build a lab database on the worker's host (common.cli create-db-docker "
                             "over SSH) and register it here; the worker has it after the next deploy.")
    _add_target(wc)
    # Both kept only to answer an old command line: the build no longer runs in the worker
    # container, and the record is written here, so there is nothing to run in and nothing to pull.
    wc.add_argument("--container", default=DEFAULT_CONTAINER, help=argparse.SUPPRESS)
    wc.add_argument("--name", required=True)
    wc.add_argument("--engine", required=True)
    wc.add_argument("--version", required=True)
    wc.add_argument("--mode", default="single")
    wc.add_argument("--replicas", type=int, default=None)
    wc.add_argument("--host-port", dest="host_port", type=int, default=None,
                    help="Default: the engine's own port (postgres 5432, mysql 3306, mssql 1433).")
    wc.add_argument("--password-ref", "--password-env", dest="password_env", default=None,
                    help="Secret ref for the password. Default: <NAME>_PASSWORD.")
    wc.add_argument("--password-text", dest="password_text", default=None,
                    help="Password value to store under --password-ref in the encrypted secret "
                         "store before provisioning (visible in the process list while it runs).")
    wc.add_argument("--containers-dir", dest="containers_dir", default=None)
    wc.add_argument("--network-subnet", dest="network_subnet", default=None,
                    help="CIDR for the lab's compose network. Default: a /24 derived from --name "
                         "inside 172.30.0.0/16, so it can never land on a range the estate routes.")
    wc.add_argument("--worker-host", dest="worker_host", default=None,
                    help="The address to record, when clients reach the worker by another one "
                         "than --host. Default: --host.")
    wc.add_argument("--install-docker", dest="install_docker", action="store_true",
                    help="Prepare the host first: install Docker if missing, put the SSH user in the "
                         "docker group and give it the containers folder (sudo, with the SSH password).")
    wc.add_argument("--overwrite-secret", dest="overwrite_secret", action="store_true",
                    help="Replace a different value already stored under the password ref.")
    wc.add_argument("--force", action="store_true")
    wc.add_argument("--dry-run", action="store_true")
    wc.add_argument("--no-register", dest="register", action="store_false")
    wc.add_argument("--pull-config", dest="pull_config", action="store_true", help=argparse.SUPPRESS)

    return parser.parse_args(argv)


def _export_public_command(args) -> int:
    """``export-public`` — produce the tree that becomes `dba-brain`.

    The last gate before something becomes permanent, so it is loud and it refuses easily. Two
    things it will not do: write over a non-empty directory, because an export written over a
    previous run ships whatever survived from it; and finish quietly on a tree that still names a
    real host, because the identifier scan runs against the **copy** rather than against the source
    it came from.
    """
    from pathlib import Path

    from dbabrain.control import export_public
    from dbabrain.lib.paths import TOOL_ROOT

    root = Path(TOOL_ROOT)
    target = Path(args.target).expanduser().resolve()

    unplanned = export_public.unplanned_paths(root)
    if unplanned:
        print(
            "These top-level paths are in neither PUBLIC_PATHS nor PRIVATE_PATHS, so nobody has "
            "decided about them. They will NOT be exported:",
            file=sys.stderr,
        )
        for name in unplanned:
            print(f"  {name}", file=sys.stderr)
        print("Add each to dbabrain/lib/distribution.py.", file=sys.stderr)
        print("", file=sys.stderr)

    print("reading the tree: what ships, what stays, what is not committed ...")
    try:
        if args.plan_only:
            plan = export_public.build_plan(root, allow_binaries=frozenset(args.allow_binary))
        else:
            plan = export_public.export(
                root, target, allow_binaries=frozenset(args.allow_binary), force=args.force,
                allow_inside_git=args.allow_inside_git,
            )
    except export_public.ExportError as exc:
        print("export refused:", file=sys.stderr)
        print(str(exc), file=sys.stderr)
        return 1

    verb = "would write" if args.plan_only else "wrote"
    where = "" if args.plan_only else f" to {target}"
    print(f"{verb} {plan.file_count} file(s){where}")
    print(f"  packages left behind: {', '.join(sorted(plan.skipped_packages)) or 'none'}")
    print(f"  component docs left behind: {len(plan.skipped_docs)}")
    print(f"  tests for those packages left behind: {len(plan.skipped_tests)}")

    # Uncommitted files are the export's sharpest edge. It copies the working tree, so anything
    # another session happens to be part-way through goes out with whatever change is exported
    # next — which is how five half-written modules reached the public repository on 2026-08-24,
    # caught only by a duplicate-definition guard in CI. A file nobody has committed is a file
    # nobody has said is finished. Loud, and not fatal: shipping a work in progress on purpose is
    # the operator's call to make, not this command's.
    if plan.uncommitted:
        print("")
        print(f"  !! {len(plan.uncommitted)} file(s) in this copy are NOT COMMITTED in the source:")
        for relative in plan.uncommitted[:15]:
            print(f"       {relative}")
        if len(plan.uncommitted) > 15:
            print(f"       ... and {len(plan.uncommitted) - 15} more")
        print("     Commit them, or stash them, before publishing this tree. If another session is")
        print("     mid-edit, what ships is whatever they had saved at this instant.")

    if args.plan_only or args.skip_scan:
        return 0

    # No inventory means no search terms, and the scanner refuses rather than reporting a tree
    # clean on the strength of having looked for nothing. That refusal is right, and in the public
    # tree it is also the *normal* case — there are no real instances there to derive terms from.
    # Since `control` started shipping in v0.3.2, a reader running this in their own checkout met
    # it as a traceback after a successful copy, which reads as a failed export. It is neither a
    # pass nor a failure: the check did not run, and saying so is the honest report.
    print("\nreading the copy for a real name (it takes minutes) ...")
    try:
        outcome = export_public.scan_exported_tree(target)
    except export_public.ScanRefused as exc:
        print("")
        print(f"identifier scan SKIPPED: {exc}")
        print(
            "The copy is written. Nothing has been verified about it - run the scan from a "
            "checkout whose data/db_instances.json names the machines you need kept out."
        )
        return 0
    print("")
    print(
        f"identifier scan of the exported tree: {outcome['hits']} hit(s) in "
        f"{outcome['files_with_findings']} file(s)"
    )
    if outcome["hits"]:
        for item in outcome["files"][:20]:
            total = item["certain"] + item["likely"]
            print(f"  {total:4}  {item['file']}   {', '.join(item['terms'][:4])}")
        export_public.discard(target)
        print("", file=sys.stderr)
        print(
            "This tree names real machines and must not be published.",
            file=sys.stderr,
        )
        print(f"{target} was removed: a refused tree must not be left on disk.", file=sys.stderr)
        return 1
    print("clean - no configured identifier appears in the exported tree.")
    _print_review_tier(outcome)
    return 0


def _print_review_tier(outcome: dict) -> None:
    """Say what the scan matched but did not refuse over.

    `review` is the tier for a configured name that is also an ordinary word - this estate has
    databases whose names are English nouns - and it is excluded from `hits` on purpose, because a
    gate that refuses over the word "inventory" in `inventory_report.py` is a gate people route
    around. It was excluded from the *printout* too, which is different and was wrong: on
    2026-09-05 a customer database name shipped in the published package while this line said
    "clean", and the scan had matched it all along.

    So it prints, and it does not refuse: a number and the files, for a person to read once.
    """
    unknown = outcome.get("unrecognised_addresses") or {}
    if unknown:
        print(f"  plus {len(unknown)} address(es) no configuration names - the category the "
              "inventory-derived half cannot find, so nothing else will report them:")
        for literal, files in list(unknown.items())[:10]:
            print(f"    {literal}  ({len(files)} file(s), e.g. {files[0]})")
        if len(unknown) > 10:
            print(f"    ... and {len(unknown) - 10} more")
    review = int(outcome.get("review") or 0)
    if not review:
        return
    files = outcome.get("review_only_files") or []
    print(f"  plus {review} review-tier match(es) in {len(files)} file(s) - configured names that "
          "are also ordinary words. Not a refusal; read them once:")
    for name in files[:10]:
        print(f"    {name}")
    if len(files) > 10:
        print(f"    ... and {len(files) - 10} more")


def main(argv=None) -> int:
    line_by_line()
    try:
        return _run(parse_args(argv if argv is not None else sys.argv[1:]))
    except config_gate.ConfigDriftAbort as exc:
        # A refusal, not a crash: the operator is being told what to decide, and a traceback
        # would bury the three words that matter under a stack.
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 3


def _lockdown_command(args) -> int:
    """``lockdown on|off|status``: the state is in the runtime store, so every node sees it.
    Turning it on or off asks one typed yes at a terminal, or takes ``--confirm yes``."""
    import getpass
    import json as _json

    from dbabrain.db.lockdown_store import LockdownStore
    from dbabrain.lib.config import load_config
    from dbabrain.lib.secret_text import resolve_cli_key

    key = resolve_cli_key(getattr(args, "key", None), getattr(args, "key_base64", None)) or _secret_key_from_env()
    store = LockdownStore.from_config(load_config(args.config), key=key)
    if args.action == "status":
        print(_json.dumps({"lockdown": store.active()}, indent=1, default=str))
        return 0
    by = args.by or getpass.getuser()
    if args.action == "on" and not args.reason.strip():
        print("ERROR: lockdown on needs --reason.", file=sys.stderr)
        return 2
    if args.action == "off" and not args.note.strip():
        print("ERROR: lockdown off needs --note: why it is safe to delete again.", file=sys.stderr)
        return 2
    answer = args.confirm.strip().lower()
    if not answer and sys.stdin.isatty():
        answer = input(f"Type yes to turn the lockdown {args.action}: ").strip().lower()
    if answer != "yes":
        print("Not confirmed; nothing changed.", file=sys.stderr)
        return 1
    if args.action == "on":
        result = store.engage(reason=args.reason, by=by)
        print(_json.dumps({"lockdown": result}, indent=1, default=str))
        return 0
    ended = store.release(by=by, note=args.note)
    print(_json.dumps({"released": ended}, indent=1, default=str))
    return 0


def _capture_reports_command(args) -> int:
    """The worker's pages, signed in; the password decrypted here and never shown."""
    import json as _json

    from dbabrain.control import capture_reports
    from dbabrain.lib import data_sources
    from dbabrain.lib.secret_text import resolve_cli_key

    try:
        key = resolve_cli_key(args.key, args.key_base64) or _secret_key_from_env()
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if not key:
        print("ERROR: no passphrase. Pass --key-base64 or set DBABRAIN_SECRET_KEY.", file=sys.stderr)
        return 2
    name = capture_reports.secret_name(args.username)
    password = data_sources.load_secret_text(key=key).get(name) or ""
    if not password:
        print(f"ERROR: the secret store holds no {name}: the copy webhost user-add and user-password keep of a password. "
              "Set the account's again with webhost user-password.",
              file=sys.stderr)
        return 2
    endpoints = data_sources.webhost_endpoints()
    url = args.url
    if not url:
        host = default_worker_host()
        if not host:
            print("ERROR: no --url and no worker in config.json.", file=sys.stderr)
            return 2
        url = f"http://{host}:{endpoints['port']}"
    try:
        answer = capture_reports.capture(
            base_url=url, reports_mount=endpoints["reports_mount"], console_mount=endpoints["console_mount"],
            username=args.username, password=password,
            output=Path(args.output) if args.output else capture_reports.DEFAULT_OUTPUT)
    except capture_reports.CaptureError as exc:
        print(_json.dumps({"success": False, "operation": "capture-reports", "error": str(exc)}, indent=1))
        return 1
    answer.pop("written", None)
    print(_json.dumps(answer, indent=1))
    return 0 if not answer["failed"] else 1


def _run(args) -> int:

    if args.command == "export-public":
        return _export_public_command(args)

    if args.command == "pull-node-config":
        return _pull_node_config_command(args)

    if args.command == "bump-version":
        version_ops.bump_version(part=args.part, set_to=args.set_to, dry_run=args.dry_run)
        return 0
    if args.command == "request-types":
        return _request_types_command(args)
    if args.command == "lockdown":
        return _lockdown_command(args)
    if args.command == "capture-reports":
        return _capture_reports_command(args)
    if args.command == "build-image":
        # Before the bundle is staged, not after: the bundle is a copy of data/, so a check that
        # ran later would be checking something already committed to.
        _gate_config_records(DBABRAIN_ROOT / "data")
        _gate_config_drift(args)
        deploy_ops.build_image(platform=args.platform, no_cache=args.no_cache, skip_build=args.skip_build)
        return 0
    if args.command == "encrypt-secret-text":
        try:
            key = resolve_cli_key(args.key, args.key_base64)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        key = key or _secret_key_from_env()
        if not key:
            # Refuse rather than guess. Encrypting with the wrong passphrase produces a
            # store that decrypts nowhere, and the round-trip check inside
            # encrypt_secret_text_file cannot catch it — it verifies against the same key.
            print("ERROR: no passphrase. Pass --key/--key-base64 or set DBABRAIN_SECRET_KEY.",
                  file=sys.stderr)
            return 2
        try:
            count = encrypt_secret_text_file(args.source, args.dest, key)
        except Exception as exc:  # noqa: BLE001 - CLI failure path.
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        print(f"Encrypted {count} secrets -> {args.dest}")
        return 0

    if args.command == "node-compose":
        from dbabrain.control import node_compose

        nodes = worker_nodes()
        node = next((n for n in nodes if n.node_id == args.node), None)
        if node is None:
            print(f"ERROR: --node {args.node}: config.json names no such worker node. It names: "
                  f"{', '.join(n.node_id for n in nodes) or 'none'}.", file=sys.stderr)
            return 2
        proxies = worker_proxies()
        found = node_compose.collisions(nodes, proxies)
        if found:
            print("ERROR: config.json (worker[]): " + "; ".join(found) + ".", file=sys.stderr)
            return 2
        template = Path(args.template)
        if not template.is_file():
            print(f"ERROR: {template} is not a file: a node's compose file is written from the runtime compose "
                  "file (--template).", file=sys.stderr)
            return 2
        text = node_compose.render(template.read_text(encoding="utf-8"), node,
                                   behind_proxy=any(proxy.host == node.host for proxy in proxies))
        if args.output:
            Path(args.output).write_bytes(text.replace("\r\n", "\n").encode("utf-8"))
            print(f"node {node.node_id}: compose file written to {args.output} - it goes to "
                  f"{node.remote_dir}/docker-compose.yml on {node.host}; nothing was sent or started.")
        else:
            _print_file(text)
        return 0

    if args.command == "proxy-compose":
        from dbabrain.control import node_compose, proxy_compose

        proxies = worker_proxies()
        on_host = [proxy for proxy in proxies if proxy.host == args.host]
        if len(on_host) != 1:
            print(f"ERROR: --host {args.host}: config.json states {len(on_host)} proxies for that host "
                  f"(worker_proxy[]); a host has one. It states one for: "
                  f"{', '.join(proxy.host for proxy in proxies) or 'no host'}.", file=sys.stderr)
            return 2
        nodes = worker_nodes()
        found = node_compose.collisions(nodes, proxies)
        if found:
            print("ERROR: config.json (worker[], worker_proxy[]): " + "; ".join(found) + ".", file=sys.stderr)
            return 2
        proxy, fronted = on_host[0], [node for node in nodes if node.host == args.host]
        address = web_proxy_address()
        files = {proxy_compose.CONFIG_FILE: proxy_compose.render_config(proxy, fronted, address),
                 proxy_compose.COMPOSE_FILE: proxy_compose.render_compose(proxy, fronted, address)}
        if args.output_dir:
            folder = Path(args.output_dir)
            if not folder.is_dir():
                print(f"ERROR: {folder} is not a folder: the proxy's two files are written into one that exists "
                      "(--output-dir).", file=sys.stderr)
                return 2
            for name, text in files.items():
                (folder / name).write_bytes(text.replace("\r\n", "\n").encode("utf-8"))
            print(f"the proxy of {proxy.host}: {', '.join(files)} written to {folder} - they go to "
                  f"{proxy.remote_dir}/ on {proxy.host}; nothing was sent or started.")
        else:
            for name, text in files.items():
                _print_file(f"# ----- {name} -----\n{text}")
        return 0

    if args.command == "deploy" and args.push_type:
        # It resolves the host and the password itself: a --dry-run must not need either.
        return _push_command(args)
    if args.command == "deploy" and (args.dry_run or args.file_names or args.push_when_not_asked):
        # Both belong to --type. Ignoring them would turn "let me see the plan first" into a
        # full build, upload and container restart, which is the one misreading that costs
        # something.
        stray = "--dry-run" if args.dry_run else "--file-name" if args.file_names else "--push-when-not-asked"
        print(f"ERROR: {stray} applies to a push; add --type (config, assets, assets/tasks, "
              "data/ssh_keys). A full deploy has no plan mode.", file=sys.stderr)
        return 2

    # remaining commands need the worker host + password. The password is taken from
    # --password, else decrypted from the secret store via the worker password_ref +
    # --key/--key-base64, else prompted.
    if args.command == "rotate-passphrase":     # it reaches every node, each with its own login
        return _rotate_passphrase_command(args)
    host = _resolve_host(args)
    password = resolve_password(args.password, host=host, user=args.user,
                                key_base64=args.key_base64, key=args.key,
                                password_ref=worker_login(host)[1] or default_worker_password_ref())

    if args.command == "copy":
        deploy_ops.copy_bundle(host=host, user=args.user, password=password, port=args.port,
                               remote_dir=args.remote_dir)
    elif args.command == "start-daemon":
        deploy_ops.start_daemon(host=host, user=args.user, password=password, port=args.port,
                                remote_dir=args.remote_dir, container=args.container,
                                key_base64=args.key_base64, key=args.key, node_role=args.node_role)
    elif args.command == "deploy-code":
        from dbabrain.control import deploy_code as deploy_code_ops
        # A plan reads who schedules in the running container; a passphrase given is used for
        # that read, none is asked for.
        secret_key = (deploy_ops._daemon_secret_key(args.key_base64, args.key) if args.apply
                      else _own_passphrase(args))
        if args.rolling:
            deploy_code_ops.deploy_code_rolling(
                host=host, user=args.user, password=password, port=args.port, secret_key=secret_key,
                nodes=args.rolling_nodes, apply=args.apply, skip_build=args.skip_build, platform=args.platform,
                image_tar=args.image_tar, image_id=args.image_id)
            return 0
        deploy_code_ops.deploy_code(host=host, user=args.user, password=password, port=args.port,
                                    secret_key=secret_key, remote_dir=args.remote_dir,
                                    container=args.container, apply=args.apply,
                                    skip_build=args.skip_build, platform=args.platform,
                                    image_tar=args.image_tar, image_id=args.image_id,
                                    apply_store_steps=args.apply_store_steps,
                                    other_nodes=getattr(args, "other_nodes", ()))
    elif args.command == "deploy":
        # Refresh the encrypted secret store from the plaintext source, then deploy. So
        # `deploy --key-base64 ...` ships the latest secrets without a separate encrypt step.
        _gate_config_records(DBABRAIN_ROOT / "data")
        _gate_config_drift(args)
        _refresh_encrypted_secret_store(key=args.key, key_base64=args.key_base64)
        deploy_ops.deploy(host=host, user=args.user, password=password, port=args.port,
                          remote_dir=args.remote_dir, container=args.container,
                          key_base64=args.key_base64, key=args.key, node_role=args.node_role,
                          platform=args.platform, no_cache=args.no_cache, skip_build=args.skip_build,
                          merge_worker=args.merge_worker)
    elif args.command == "inventory-health":
        inventory_ops.run_inventory_health(host=host, user=args.user, password=password, port=args.port,
                                           container=args.container, days=args.days, date=args.date,
                                           container_runtime=args.container_runtime, host_runtime=args.host_runtime,
                                           inventory=args.inventory, snapshot_dir=args.snapshot_dir,
                                           dry_run=args.dry_run)
    elif args.command == "worker-status":
        return worker_status_ops.run_worker_status(host=host, user=args.user, password=password, port=args.port,
                                                   container=args.container, remote_dir=args.remote_dir,
                                                   as_json=args.as_json, no_metrics=args.no_metrics,
                                                   key_base64=args.key_base64, key=args.key)
    elif args.command == "worker-run":
        return worker_exec_ops.run_worker_command(host=host, user=args.user, password=password, port=args.port,
                                                  container=args.container, command=args.cmd,
                                                  on_host=args.on_host, sudo=args.sudo,
                                                  secret_key=_own_passphrase(args))
    elif args.command == "seal-worker":
        from dbabrain.control import seal_worker
        secret_key = deploy_ops._daemon_secret_key(args.key_base64, args.key) if args.apply else ""
        return seal_worker.seal_worker(host=host, user=args.user, password=password, port=args.port,
                                       secret_key=secret_key, recovery_recipients=args.recovery_recipients,
                                       remote_dir=args.remote_dir, container=args.container, apply=args.apply)
    elif args.command == "scheduler-handover":
        from dbabrain.control import scheduler_handover
        from dbabrain.control._support import ssh_connect
        # Given, never asked for: with the daemon's broker listening the command in the container needs none.
        secret_key = _own_passphrase(args)
        client = ssh_connect(host, args.user, password, args.port)
        try:
            return scheduler_handover.run_handover(
                client=client, container=args.container, secret_key=secret_key, to_node=args.to_node,
                away=args.away, take=args.take, cancel=args.cancel, wait=args.wait, asked_by=f"control on {host}")
        finally:
            client.close()
    elif args.command == "unlock-worker":
        from dbabrain.control import worker_unlock
        from dbabrain.control._support import ssh_connect
        secret_key = deploy_ops._daemon_secret_key(args.key_base64, args.key)
        client = ssh_connect(host, args.user, password, args.port)
        try:
            return worker_unlock.unlock_worker(client, container=args.container, secret_key=secret_key,
                                               force=args.force, wait_seconds=args.wait_seconds)
        finally:
            client.close()
    elif args.command == "worker-prune":
        from dbabrain.control.worker_prune import prune_worker
        from dbabrain.control._support import ssh_connect
        client = ssh_connect(host, args.user, password, args.port)
        try:
            return prune_worker(client, remote_dir=args.remote_dir, container=args.container, apply=args.apply,
                                keep_running=tuple(other[1] for other in getattr(args, "other_nodes", ())))
        finally:
            client.close()
    elif args.command == "worker-config-compare":
        from dbabrain.control import worker_data
        return worker_data.compare_data_config(
            host=host, user=args.user, password=password, port=args.port,
            from_worker_path=args.from_worker_path, master_path=args.master_path, files=args.files,
            secret_key=_own_passphrase(args) or None)
    elif args.command == "worker-pull-data-config":
        from dbabrain.control import worker_data
        if args.root_config:
            return worker_data.pull_root_config(
                host=host, user=args.user, password=password, port=args.port,
                from_worker_path=args.from_worker_path, to_path=args.root_config,
                secret_key=_own_passphrase(args) or None,
                overwrite=args.overwrite, dry_run=args.dry_run)
        files = args.files
        all_json = args.all_json
        overwrite = args.overwrite
        if args.writeback_config:
            # Preset: pull exactly the worker-owned config files, overwriting the master copy.
            files = list(files or []) + [f for f in worker_data.WORKER_OWNED_CONFIG_FILES if f not in (files or [])]
            all_json = False
            overwrite = True
        # Merging a store means reading it: without the passphrase the master cannot decrypt its
        # own file, so say that up front instead of failing halfway through the pull.
        include_secrets = args.include_secrets or args.merge_secrets
        secret_key = _own_passphrase(args) if args.merge_secrets else None
        if args.merge_secrets and not secret_key:
            print("ERROR: --merge-secrets needs the passphrase, which opens both stores: DBABRAIN_SECRET_KEY, or --key-base64.",
                  file=sys.stderr)
            return 2
        try:
            rc = worker_data.pull_data_config(
                host=host, user=args.user, password=password, port=args.port,
                from_worker_path=args.from_worker_path, to_master_path=args.to_master_path,
                files=files, all_json=all_json, include_secrets=include_secrets,
                merge_secrets=args.merge_secrets, secret_key=secret_key,
                plaintext_secret_path=args.plaintext_secret_path,
                overwrite=overwrite, dry_run=args.dry_run)
        except worker_data.SecretMergeConflict as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 3
        if rc == 0 and args.include_sql:
            print("\n=== worker-pull-sql-tree ===", flush=True)
            rc = worker_data.pull_sql_tree(
                host=host, user=args.user, password=password, port=args.port,
                overwrite=overwrite or args.writeback_config, dry_run=args.dry_run)
        return rc
    elif args.command == "worker-create-db-docker":
        from dbabrain.control import worker_data
        if args.pull_config:
            print("Note: --pull-config has nothing to pull since 0.24.0 - the record is written "
                  "here, on this node.", flush=True)
        return worker_data.create_db_docker_on_worker(
            host=host, user=args.user, password=password, port=args.port,
            name=args.name, engine=args.engine, version=args.version, mode=args.mode,
            replicas=args.replicas, host_port=args.host_port, password_ref=args.password_env,
            password_text=args.password_text, containers_dir=args.containers_dir,
            network_subnet=args.network_subnet, worker_host=args.worker_host,
            install_docker=args.install_docker, overwrite_secret=args.overwrite_secret,
            force=args.force, dry_run=args.dry_run, register=args.register,
            key=args.key, key_base64=args.key_base64)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
