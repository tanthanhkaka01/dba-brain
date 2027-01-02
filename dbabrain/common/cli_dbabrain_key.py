"""``key-request`` / ``key-renew`` / ``key-status`` - plumbing only (1.0.0).

:mod:`dbabrain.common.dbabrain_key_admin` does the work, :mod:`dbabrain.lib.response` shapes the
answer. These are what a person types, not what a scheduler sends: ``key-status`` bare is ``{}``;
``key-request`` states dbabrain.dev's address (``{"server": "https://..."}``, 2.3 - no default).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dbabrain.lib import response

KEY_REQUEST_USAGE = """\
Usage: dbabrain key-request '<json>'|@file|-        (also: python -m dbabrain.common.cli key-request)

Get this node a dbabrain key from dbabrain.dev (free, an email sign-in): a code and a link are
printed; open the link, sign in with your email, approve - the key is stored in this node's
encrypted secret store as DBABRAIN_KEY. A key lasts 14 days; your account's earlier key stops
working. The key links this node to dbabrain.dev (`dbabrain mcp connect`) and nothing else; then
`dbabrain mcp register` gives the node its registration certificate, which reports (the metric
alerts included), backup / restore, SRE, the MCP tools marked destructive and the assistant need.
Metrics, SLA checks, SQL tasks and the web console need neither. A local `dbabrain mcp serve` or
`call` runs as mcp_tools.json's local_user_id (null as shipped: every local call is refused).

  {"server": "https://mcp.dbabrain.dev", // REQUIRED: dbabrain.dev's address, an https origin - there
                                         // is no default (2.3); the key must name it as its signed srv
   "node": "prod-worker-1",              // how the key names this machine (shown, never trusted)
   "wait": true}                         // wait for the approval with no terminal (worker-run)

The key carries dbabrain.dev's address, signed (srv): `mcp connect` links there and nowhere else, and
a key naming another address than "server" is refused - nothing stored.

The code and the link go to stderr as soon as dbabrain.dev gives them; the command then waits for the
approval, up to 10 minutes - read stderr while it runs. With no console on stdin (a scheduler, an agent,
a pipe) it refuses unless "wait": true says someone reads that output.

Needs DBABRAIN_SECRET_KEY (the store's passphrase). Answers data: {ref, store, replaced, key, state}.
The key is kept in the encrypted store, and in secrets/secret_text.json only where that file is the
store's source (a master: it holds secrets; init's file holds none). key-renew is the same command: a new key, the earlier one replaced.
"""

KEY_STATUS_USAGE = """\
Usage: dbabrain key-status ['<json>'|@file|-]       (also: python -m dbabrain.common.cli key-status)

This node's dbabrain key: offline (the signature, the term - 14 days, no grace) and, when it holds
one, dbabrain.dev's answer about it (revoked or replaced ends it at once) - asked at the address the
key names, signed (srv); a key without one is not asked about. Since 2.3 the key only links the node
to dbabrain.dev (mcp connect): the premium features are the node's registration certificate's
(`dbabrain mcp register`), kept in the node's runtime store with dbabrain.dev's signed word on it,
which the scheduler's watch and the `dbabrain mcp` commands ask for - not this command.

  {}                                     // ask dbabrain.dev too
  {"online": false}                      // offline only

Needs DBABRAIN_SECRET_KEY. Answers data: {standing, online, features, how_to_get}.
"""


def run(operation: str, argv: list[str], *, read_request: Any) -> int:
    usage = KEY_STATUS_USAGE if operation == "key-status" else KEY_REQUEST_USAGE
    if argv and argv[0] in {"-h", "--help"}:
        print(usage)
        return 0
    if len(argv) > 1:
        return response.emit(response.fail(operation, f"{operation} takes one JSON payload; got {len(argv)} arguments."))
    if argv:
        request, code = read_request(argv[0], usage)
        if request is None:
            return code
    else:
        request = {}

    from dbabrain.common import dbabrain_key_admin as admin
    from dbabrain.common.confirm import stdin_is_a_console
    from dbabrain.lib import hidden_input, secret_text
    from dbabrain.lib.paths import resolve_data_dir, resolve_tool_root

    # Resolved now, not at import: DBABRAIN_HOME / DBABRAIN_DATA_DIR as this process states them.
    tool_root = resolve_tool_root()
    data_dir = resolve_data_dir(tool_root=tool_root)
    try:
        if operation == "key-status":
            data = admin.key_status(data_dir, online=request.get("online", True) is not False)
            standing = data["standing"]
            message = f"dbabrain key: {standing['state']} - {standing['reason']}"
            if data["how_to_get"]:
                message += f"; {data['how_to_get']}"
            if not any(data["features"].values()):
                # 1.5.0: every feature false read as "nothing works yet" on a new install - the
                # monitoring does not need a key, and a reader who skips it should know what still runs.
                message += f" - without one, {admin.RUNS_WITHOUT_A_KEY} run as usual"
            # 2.3: the key no longer opens reports or backups - said, so nobody renews a key to get them back. Said as
            # where they are decided, never as missing: common reads no store (R04), so it cannot know the certificate's
            # state, and a registered node read "need the certificate" as a fault.
            message += ("; the key only links this node to dbabrain.dev - reports, backups, SRE and the assistant are "
                        "opened by the node's registration certificate (its state: `dbabrain db "
                        "ops-status`; a new one: `dbabrain mcp register`)")
            return response.emit(response.ok(operation, message=message, data=data))
        if not str(request.get("server") or "").strip():
            # 2.3: dbabrain.dev's address is never a constant of the code - a key-request states where it asks, and
            # the key it gets must name that address, signed.
            return response.emit(response.fail(
                operation, "key-request states dbabrain.dev's address: {\"server\": \"https://...\"} - there is no "
                           "default; nothing was asked"))
        if not request.get("wait") and not stdin_is_a_console():
            # A sign-in nobody is looking at expires in ten minutes - a scheduler or a pipe would wait
            # for no one (what `mcp connect --wait-for-link` learnt). Said, not waited out. Not
            # `sys.stdin.isatty()`: Windows answers it true for a null stdin.
            return response.emit(response.fail(
                operation, "a person must open a link and approve: run it on a terminal, or say \"wait\": true "
                           "when someone reads this command's stderr (the link is printed there at once, then "
                           "it waits up to 10 minutes)"))
        hidden_input.first_passphrase_again(data_dir, secret_text.resolve_key())
        data = admin.request_key(data_dir, server=str(request["server"]), node=str(request.get("node") or ""),
                                 plaintext_store=Path(tool_root) / "secrets" / "secret_text.json")
    except Exception as exc:  # noqa: BLE001 - reported as JSON, like every command here.
        return response.emit(response.fail(operation, str(exc)))
    key = data["key"]
    return response.emit(response.ok(
        operation,
        message=(f"{'replaced the' if data['replaced'] else 'stored a'} dbabrain key for {key['email']} as "
                 f"{data['ref']}, valid until {key['expires_at']}"),
        data=data))
