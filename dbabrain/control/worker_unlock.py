"""Hand the worker's daemon its passphrase without leaving it anywhere (1.0.0).

The worker's container used to be started with ``DBABRAIN_SECRET_KEY`` in its environment, and
Docker keeps that in the container's configuration: ``docker inspect`` showed it to the ``docker``
group, and ``config.v2.json`` held it in clear on the host's disk. Now the container names an unlock
file (``DBABRAIN_UNLOCK_FILE``) on a ``tmpfs`` and its daemon starts locked
(``dbabrain.jobs.unlock``); this module is the master's half:

- :func:`unlock_worker` - writes the passphrase into that file through ``docker exec -i``, from a
  script on stdin, and waits for the daemon to take it, check it and say ``unlocked``. A file the
  daemon does not take in time is removed again: a passphrase at rest is what this replaces.
- :func:`keyed_exec_script` - one command in the container with the passphrase in *its*
  environment only, handed over on stdin (the daemon's broker, ``jobs.secret_broker``, removes even
  that). ``docker exec`` no longer finds the key in the container's configuration, and
  ``worker-status`` used to put it on the host's argv (``--key_base64 <value>``), where ``ps``
  showed it to every login.

The passphrase is **not in the script**. Over SSH a script is a file in the login's home for as long
as it runs (``remote_exec.run_script``): 0600 and removed after, but on the host's disk, in its
blocks once deleted, and left behind by a session that drops (2.0.0). So each
script here starts by reading one line from its stdin - :func:`key_stdin`, the passphrase
base64-encoded - into an unexported shell variable, and hands it on with ``printf``, a builtin: on
no argv, in no file but the unlock file, in no environment on the host.
"""

from __future__ import annotations

import base64
import json
import re
import shlex
import time
from typing import Any, Callable

from dbabrain.control import host_swap
from dbabrain.lib.secret_text import UNLOCK_FILE_ENV_VAR

#: Where the worker's daemon waits for its passphrase: the host's ``/run`` is a ``tmpfs``, so a
#: reboot empties it, and the same path inside the container. ``deploy-code`` writes these into
#: the worker's compose file; the daemon reads the file's path from ``DBABRAIN_UNLOCK_FILE``.
UNLOCK_DIR = "/run/dbabrain"
UNLOCK_FILE = f"{UNLOCK_DIR}/unlock"
#: Where the unlocked daemon's secret broker listens (2.0.0, ``dbabrain.jobs.secret_broker``): on the
#: same tmpfs, gone with a reboot; ``deploy-code`` names it in the compose file.
SECRET_SOCKET = f"{UNLOCK_DIR}/broker.sock"

#: How long the master waits for the daemon to take the file. It looks every two seconds, and
#: checking the passphrase costs the store's key derivation (~0.3 s); a fresh container also has
#: to start Python first.
UNLOCK_WAIT_SECONDS = 90


#: The host shell's variable the passphrase is read into: not exported, so no command the script
#: starts inherits it; ``printf`` (a builtin) is the only thing that ever sees it.
KEY_VARIABLE = "__dbabrain_k"

#: The script line that takes the passphrase off stdin. A script with nothing on its stdin stops here
#: (exit 4) instead of handing an empty key on.
READ_KEY_LINE = f'IFS= read -r {KEY_VARIABLE} && [ -n "${KEY_VARIABLE}" ] || exit 4'

_PASS_KEY = f"printf '%s\\n' \"${KEY_VARIABLE}\""

#: The variable a node's compose file reads its pinned address through (``control.node_compose``:
#: ``ipv4_address: ${DBABRAIN_NODE_ADDRESS-<address>}``). Unset - every ``up`` - the address is the node's
#: own. Every one-off run of the service sets it to nothing and takes an address of the network's
#: choosing: run beside the node's container with the node's address, Docker refuses to start it
#: (*Address already in use* - found on two real containers), and the checks a deploy makes before it
#: stops anything could never run on a node behind the proxy.
NODE_ADDRESS_VARIABLE = "DBABRAIN_NODE_ADDRESS"


def named_exactly(container: str) -> str:
    """``docker ps``'s filter for one container, quoted for the shell. Docker takes ``name=`` as a pattern found
    anywhere: ``name=dbabrain`` is also ``dbabrain_b`` and ``dbabrain_proxy`` beside it, so a node whose container
    was gone would have been said to run (the estate's two nodes)."""
    return "--filter " + shlex.quote(f"name=^/?{re.escape(container)}$")


def key_stdin(secret_key: str) -> str:
    """What a script of this module reads on its stdin: the passphrase, base64, one line.

    Encoded so a passphrase holding a newline, a quote or a ``$`` is one line of plain letters."""
    return base64.b64encode(secret_key.encode("utf-8")).decode("ascii") + "\n"


def keyed_exec_script(container: str, command: list[str], *, header: str = "") -> str:
    """A script that runs *command* in *container* with the passphrase in that command's environment.

    Run it with :func:`key_stdin` as its stdin. Inside the container ``sh -c`` reads the encoded key
    first; the command gets the rest (nothing). Its exit code is the script's.
    """
    quoted = " ".join(shlex.quote(token) for token in command)
    # With the daemon's broker listening (2.0.0) the command asks it, and the passphrase read here is
    # dropped unused: it reaches no environment in the container at all.
    inner = ('IFS= read -r k; if [ -n "${DBABRAIN_SECRET_SOCKET:-}" ] && [ -S "$DBABRAIN_SECRET_SOCKET" ]; '
             'then unset k; exec "$@"; fi; '
             'DBABRAIN_SECRET_KEY="$(printf %s "$k" | base64 -d)"; unset k; '
             'export DBABRAIN_SECRET_KEY; exec "$@"')
    return (f"# {header or 'dbabrain: a command in the container'}\n"
            f"{READ_KEY_LINE}\n"
            f"{_PASS_KEY} | docker exec -i {shlex.quote(container)} sh -c {shlex.quote(inner)} sh {quoted}\n")


def keyed_compose_run(service: str, args: str, *, sealed: bool = False, options: str = "") -> str:
    """``docker compose run --rm`` of a dbabrain command, the passphrase handed on its stdin.

    One line of a script that has run :data:`READ_KEY_LINE` first. ``-e DBABRAIN_SECRET_KEY`` would
    put it in that container's configuration on disk while it runs - the exposure the unlock file
    removes from the daemon's container. On a *sealed* worker (2.0.0) the container's memory folders
    are empty: the command runs through ``dbabrain.jobs.sealed_node``, which opens the tree first and
    seals what the command wrote.
    """
    program = "python -m dbabrain.jobs.sealed_node dbabrain" if sealed else "dbabrain"
    inner = ('IFS= read -r k; DBABRAIN_SECRET_KEY="$(printf %s "$k" | base64 -d)"; unset k; '
             f'export DBABRAIN_SECRET_KEY; exec {program} "$@"')
    return (f"{_PASS_KEY} | "
            f"{NODE_ADDRESS_VARIABLE}= "
            f"docker compose run --rm --no-deps -T {options + ' ' if options else ''}{shlex.quote(service)} "
            f"sh -c {shlex.quote(inner)} sh {args}")


def unlock_write_script(container: str) -> str:
    """Write the passphrase (read on stdin, :func:`key_stdin`) into the container's unlock file:
    0600, renamed into place whole."""
    inner = (f'f="${UNLOCK_FILE_ENV_VAR}"; [ -n "$f" ] || exit 3; umask 077; mkdir -p "$(dirname "$f")"; '
             'cat > "$f.new" && mv -f "$f.new" "$f"')
    return ("# dbabrain: unlock the worker's daemon\n"
            f"{READ_KEY_LINE}\n"
            f"printf %s \"${KEY_VARIABLE}\" | base64 -d | "
            f"docker exec -i {shlex.quote(container)} sh -c {shlex.quote(inner)}\n")


def _in_container(container: str, inner: str) -> str:
    return f"docker exec {shlex.quote(container)} sh -c {shlex.quote(inner)}"


def read_state(client: Any, container: str) -> dict:
    """The daemon's lock state, as it wrote it; ``{"configured": False}`` for a container that is
    not unlocked through a file, ``{"error": ...}`` when the container cannot be asked."""
    inner = (f'f="${UNLOCK_FILE_ENV_VAR}"; [ -n "$f" ] || exit 3; '
             'printf "%s\\n" "$f"; [ -e "$f" ] && echo pending || echo none; cat "$f.state" 2>/dev/null || true')
    result = client.run(_in_container(container, inner))
    if result.exit_code == 3:
        return {"configured": False}
    if not result.ok:
        return {"configured": None, "error": (result.stderr or result.stdout).strip()[:300]}
    lines = result.stdout.splitlines()
    state: dict = {}
    if len(lines) > 2:
        try:
            state = json.loads(lines[2])
        except ValueError:
            state = {}
    return {"configured": True, "unlock_file": lines[0] if lines else "",
            "file_waiting": len(lines) > 1 and lines[1] == "pending", **state}


def describe(state: dict) -> str:
    """One line for ``worker-status`` and ``unlock-worker``."""
    if state.get("configured") is False:
        return f"not unlocked through a file (no {UNLOCK_FILE_ENV_VAR}): the passphrase is given another way"
    if state.get("configured") is None:
        return f"cannot be read: {state.get('error', '')}"
    name = state.get("state") or "unknown"
    line = f"{name} (since {state.get('at', '?')})"
    if state.get("reason") and name != "unlocked":
        line += f" - {state['reason']}"
    if state.get("error"):
        line += f": {state['error']}"
    return line


def unlock_worker(client: Any, *, container: str, secret_key: str, force: bool = False,
                  wait_seconds: int = UNLOCK_WAIT_SECONDS,
                  sleep: Callable[[float], None] = time.sleep,
                  say: Callable[[str], None] = print) -> int:
    """Hand the daemon in *container* its passphrase; 0 once it says ``unlocked``.

    A daemon that already says ``unlocked`` is left alone unless *force* (a file it will not read
    would sit there): a container just recreated may still show its predecessor's state, which is
    what *force* is for, and what ``deploy-code`` passes.

    A host that swaps to an encrypted device gets no passphrase (``control.host_swap``), forced or not: every
    way to unlock a worker comes through here.
    """
    if not secret_key:
        say("ERROR: no passphrase to hand over (--key / --key-base64).")
        return 2
    before = read_state(client, container)
    if before.get("configured") is not True:
        say(f"lock: {describe(before)}")
        return 2 if before.get("configured") is False else 1
    if before.get("state") == "unlocked" and not force:
        say(f"lock: {describe(before)} - nothing written.")
        return 0
    refused = host_swap.refusal(client.run(host_swap.listing_command()).stdout)
    if refused:
        say(f"{refused} The daemon stays locked; nothing was written.")
        return 1
    result = client.run_script(unlock_write_script(container), stdin=key_stdin(secret_key))
    if not result.ok:
        say(f"ERROR: writing the unlock file failed (exit {result.exit_code}): "
            f"{(result.stderr or result.stdout).strip()[:300]}")
        return 1
    deadline = time.monotonic() + max(1, int(wait_seconds))
    seen = before
    while time.monotonic() < deadline:
        sleep(2)
        seen = read_state(client, container)
        moved = {k: seen.get(k) for k in ("state", "at", "pid", "error")} != \
                {k: before.get(k) for k in ("state", "at", "pid", "error")}
        if seen.get("file_waiting") or not moved:
            continue
        if seen.get("state") == "unlocked":
            say(f"lock: {describe(seen)}")
            return 0
        if seen.get("state") == "locked" and seen.get("error"):
            say(f"ERROR: the daemon refused the passphrase - {describe(seen)}")
            return 1
    # Not taken: take it back. A passphrase left in the file is a secret at rest.
    client.run(_in_container(container, f'rm -f "${UNLOCK_FILE_ENV_VAR}" "${UNLOCK_FILE_ENV_VAR}.new"'))
    say(f"ERROR: the daemon did not take the passphrase within {wait_seconds} s; the file was removed. "
        f"lock: {describe(seen)}")
    return 1
