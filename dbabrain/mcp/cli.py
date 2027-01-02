"""``dbabrain mcp`` - dbabrain as an MCP server for Claude Desktop and Claude Code (0.38.0, way 1).

    dbabrain mcp serve  [--home DIR]          speak MCP over stdio (what Claude starts)
    dbabrain mcp tools  [--home DIR] [--json] the tools this node offers, and their hints
    dbabrain mcp docs   [--out FILE]          the tools this VERSION ships, as JSON for the docs
                                              (dbabrain.dev's /mcp/docs/ is built from it) - the
                                              shipped catalogue, not this node's settings
    dbabrain mcp connect [--home DIR] [--relink]
                                              this machine as YOUR node of dbabrain.dev: claude.ai
                                              on the web and the phone reach this dbabrain
    dbabrain mcp register REQUEST [--home DIR]
                                              register this linked node (its node_id) and its admin (the
                                              linked account) with dbabrain.dev - first of all; run it
                                              again to rotate the node's certificate (2.3)
    dbabrain mcp user-set | user-remove | user-list | role-set | role-remove | role-list
                 | tie | untie | invite | invite-revoke | invite-list | requests
                 | signing-key-add | signing-key-rotate | signing-key-revoke | signing-key-list
                                              the node's MCP users, kept in its store; each change checked
                                              as a whole set and said on Telegram (docs/16, 2.3)
    dbabrain mcp call   TOOL REQUEST [--home DIR]
                                              one tool without Claude: REQUEST is the tool's arguments,
                                              inline JSON, @file or - ; for a command tool
                                              {"request": {...}}
    dbabrain mcp signer-init REQUEST | signer-login [--new-app] | signer-rotate REQUEST | signer-rotate --activate
                 | signer-show | signer-serve   [--signer DIR]
                                              on a person's OWN machine, which needs no node: their signing key, their
                                              sign-in, and the stdio server Claude starts there - it lists the node's
                                              tools and signs each call that changes something (mcp/signer.py). REQUEST
                                              is {"user_id", "node_id", "server", "label", "expires_at",
                                              "deadline_seconds", "lock_wait_seconds", "timeout_seconds"} -
                                              signer-rotate's is {"expires_at"}; the folder is --signer or
                                              DBABRAIN_SIGNER_HOME

``--home`` is the tool root (``DBABRAIN_HOME``): Claude starts the server from a folder of its own,
so the config names the root - in Claude's config as ``"env": {"DBABRAIN_HOME": "D:/dbabrain"}``.
The secret key is NEVER in Claude's config: the server reads ``DBABRAIN_SECRET_KEY`` from the user's
own environment, as every dbabrain command does. ``serve`` needs the ``mcp`` extra
and says which ``pip install`` adds it when it is missing. See ``docs/16_mcp_app.md``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from dbabrain.lib.packaging import install_hint


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dbabrain mcp", description=__doc__.split("\n\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (("serve", "speak MCP over stdio - what Claude Desktop / Claude Code start"),
                       ("tools", "the tools this node offers, and the hints the client shows"),
                       ("docs", "the tools this version ships, as JSON for the docs (not this node's settings)"),
                       ("connect", "link this machine to your dbabrain.dev account and keep it connected"),
                       ("call", "run one tool without Claude")):
        command = sub.add_parser(name, help=text)
        if name == "docs":
            # No --home: the document is the version's, the same on every machine (server.catalogue_document).
            command.add_argument("--out", help="write the JSON to this file (UTF-8) instead of stdout")
            continue
        command.add_argument("--home", help="the tool root (DBABRAIN_HOME); default: the usual resolution")
        if name == "tools":
            command.add_argument("--json", action="store_true", help="the list as JSON")
        if name == "serve":
            command.add_argument("--http", action="store_true",
                                 help="Streamable HTTP on /mcp instead of stdio (way 2's origin); the bearer "
                                      "token is read from DBABRAIN_MCP_HTTP_TOKEN")
            command.add_argument("--bind", default="127.0.0.1", help="the address to listen on (--http)")
            command.add_argument("--port", type=int, default=8000, help="the port (--http)")
            command.add_argument("--allowed-host", action="append", default=[],
                                 help="a Host header the tunnel delivers, e.g. mcp-origin.dbabrain.dev (--http)")
        if name == "connect":
            # No --server (2.3): the link goes where the node's dbabrain key says (its signed srv), and the relay where
            # the server record dbabrain.dev signed for the token says - never a typed address.
            command.add_argument("--relink", action="store_true", help="link again (a new token)")
            command.add_argument("--wait-for-link", action="store_true",
                                 help="as a service: never start a link; wait until a token is stored "
                                      "(by a `connect` run by hand) and set a refused one aside")
        if name == "call":
            command.add_argument("tool")
            # 1.5.0: the help said only "JSON", and a new install's walk passed the command's own request
            # ({"server_id": ...}) and met "request.server_id: required". The wrapping is what an MCP client sends.
            command.add_argument("arguments", help="the tool's arguments as an MCP client sends them - for a command "
                                                   "tool {\"request\": {...}}, e.g. '{\"request\": {}}' for "
                                                   "list-targets; read-store takes its fields flat, '{\"view\": \"schema\"}', "
                                                   "or wrapped the same way: JSON, @file or -")
    # The node's MCP users (2.3): register, user-set ... each sets `users_command`.
    from dbabrain.mcp import users_cli

    users_cli.add_arguments(sub)
    # For --help only: main hands these to the signer before this parser is built.
    from dbabrain.mcp import signer

    signer.add_arguments(sub)
    return parser


def _node(home: str | None) -> Any:
    if home:
        # Set before anything resolves the root: the commands a tool runs are child processes, and
        # they find the tool root by this variable too.
        os.environ["DBABRAIN_HOME"] = str(Path(home).resolve())
    from dbabrain.lib.paths import resolve_data_dir, resolve_tool_root
    from dbabrain.mcp.server import load_node

    root = resolve_tool_root(home=os.environ.get("DBABRAIN_HOME") or None)
    os.environ.setdefault("DBABRAIN_HOME", str(root))
    return load_node(tool_root=root, data_dir=resolve_data_dir(tool_root=root))


def _ready(node: Any, users: Any) -> str:
    """'' when the relay may start; else why (no registration, no relay): the node knows the account it was linked
    for, that account is an admin of its users (``check_linked_admin``), and its registration holds whole - asked of
    dbabrain.dev first (``relay.keep_status``), so a node started by hand needs no scheduler to have reached it; a try
    that fails is said, and the signed answer kept before is read against the contact window as it is. Asked by
    ``connect_node`` only after the link: a node is linked before it registers."""
    from dbabrain.lib.mcp_users import McpUsersError
    from dbabrain.mcp import relay

    try:
        linked = relay.stored_account(node)
    except Exception as exc:  # noqa: BLE001 - the store: said
        return f"this node's registration cannot be read from its store ({type(exc).__name__}: {exc})."
    if not linked:
        return "this node does not know the account it was linked for - run `dbabrain mcp connect --relink`."
    try:
        users.check_linked_admin(linked)
    except McpUsersError as exc:
        return f"{exc}. Register the node and its admin first: `dbabrain mcp register \"@admin.json\"`."
    except Exception as exc:  # noqa: BLE001 - the store: said
        return f"this node's users cannot be read ({type(exc).__name__}: {exc})."
    try:
        relay.keep_status(node)
    except Exception as exc:  # noqa: BLE001 - said; the kept signed answer is judged below as it is
        print(f"dbabrain mcp connect: dbabrain.dev's status was not refreshed ({exc})", file=sys.stderr)
    why = relay.registration_why(node)
    return f"this node's registration does not hold - {why}." if why else ""


def stacks_on_signal() -> bool:
    """``kill -USR1 <pid>`` writes every thread's stack to this process's stderr, and the process goes on (2.3).

    The worker's relay once spun with its loop held for hours: alive, at full CPU, answering nothing, saying nothing -
    and the container has no py-spy or gdb to ask it where. ``faulthandler`` writes from its own C handler, so the
    dump comes even while Python code spins and never yields. True when it is set; False on a system with no SIGUSR1
    (Windows), where there is nothing to register."""
    import faulthandler
    import signal

    usr1 = getattr(signal, "SIGUSR1", None)
    if usr1 is None or not hasattr(faulthandler, "register"):
        return False
    faulthandler.register(usr1, file=sys.stderr, all_threads=True)
    return True


def _arguments(text: str) -> dict[str, Any]:
    if text == "-":
        raw = sys.stdin.read()
    elif text.startswith("@"):
        raw = Path(text[1:]).read_text(encoding="utf-8-sig")
    else:
        raw = text
    value = json.loads(raw or "{}")
    if not isinstance(value, dict):
        raise SystemExit("the arguments are one JSON object.")
    return value


def _answer_stream() -> None:
    """``call`` and ``tools`` print answers that hold any character - a job's ✅, a Vietnamese name. On Windows
    stdout is the ANSI code page: redirected to a file, ``mcp call store_query`` died with ``UnicodeEncodeError``
    on the first ✅ in a job's message. Piped or redirected, the answer leaves as UTF-8, as common.cli's does; a
    console keeps its own code page and shows ``?`` for what it cannot draw instead of a traceback. ``serve`` is
    not touched: its stdout is the SDK's JSON-RPC stream."""
    if not hasattr(sys.stdout, "reconfigure"):
        return
    if sys.stdout.isatty():
        sys.stdout.reconfigure(errors="replace")
    else:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0].startswith("signer-"):
        # Before the parser: it brings the users' commands and with them the store, and a person's own machine may have
        # neither a node nor a database driver.
        from dbabrain.mcp import signer

        if argv[0] != "signer-serve":
            _answer_stream()
        return signer.main(argv)
    args = _parser().parse_args(argv)
    if args.command == "docs":
        from dbabrain.mcp.server import catalogue_document

        text = json.dumps(catalogue_document(), ensure_ascii=False, indent=1) + "\n"
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8", newline="\n")
            print(f"wrote {args.out}", file=sys.stderr)
        else:
            _answer_stream()
            sys.stdout.write(text)
        return 0
    try:
        node = _node(args.home)
    except Exception as exc:  # noqa: BLE001 - a node that cannot be read is a sentence, exit 2 - never a traceback
        print(f"dbabrain mcp: this node cannot be read - {exc}", file=sys.stderr)
        return 2
    if getattr(args, "users_command", None):
        from dbabrain.mcp import users_cli

        _answer_stream()
        return users_cli.run(args, node)
    if args.command == "connect":
        # 1.0.0: linking this node to dbabrain.dev's connector needs a dbabrain key.
        from dbabrain.lib import dbabrain_key

        refused = dbabrain_key.said_at_the_door(
            dbabrain_key.link_gate_here(data_dir=getattr(node, "data_dir", None)), app="dbabrain mcp")
        if refused is not None:
            return refused
    elif args.command == "serve":
        # Since 1.1 the server starts with no key: the tools that only read answer, a tool marked destructive
        # says how to get one (server.call_tool decides per call). Said once here, on stderr, so a stdio
        # client's stream stays clean.
        decision = node.key_decision()
        if decision.sentence:
            print(f"dbabrain mcp: {decision.level.upper()}: {decision.sentence}"
                  + ("" if decision.allowed else " - until then the tools that only read answer."), file=sys.stderr)
    lost = node.settings.switching_off_nothing() if args.command in ("serve", "connect", "tools") else []
    if lost:
        print(f"dbabrain mcp: WARNING: mcp_tools.json switches off {', '.join(lost)} (disabled_tools), and this version has no "
              "tool, command or former name of a tool called that: nothing is switched off by it.", file=sys.stderr)
    if args.command in ("tools", "call"):
        _answer_stream()
    if args.command == "tools":
        from dbabrain.mcp.server import tool_list

        tools = tool_list(node)
        if args.json:
            print(json.dumps(tools, ensure_ascii=False, indent=1))
        else:
            for tool in tools:
                mark = "DESTRUCTIVE" if tool["destructive"] else ("read-only" if tool["read_only"] else "changes")
                # The door is the node's registration certificate since 2.3, not the key - said as such (the
                # answer's field keeps its name `needs_key`: what an agent reads does not change).
                door = "needs certificate" if tool["needs_key"] else "no certificate"
                print(f"{tool['name']:<34} {mark:<11} {door:<17} {tool['description'].splitlines()[0][:90]}")
            print(f"\n{len(tools)} tool(s); switched off: {', '.join(node.settings.disabled_tools) or 'none'}"
                  + ("" if node.settings.enabled else " - the server is OFF (enabled false)"))
        return 0
    if args.command == "connect":
        if args.relink and args.wait_for_link:
            print("dbabrain mcp connect: --relink starts a link and --wait-for-link never does - one of them.",
                  file=sys.stderr)
            return 2
        try:
            from dbabrain.mcp.relay import RelayError, connect_node
        except ImportError as exc:
            print(f"dbabrain mcp connect needs the MCP extra: {install_hint('mcp')} ({exc})", file=sys.stderr)
            return 2
        users = node.users()
        stacks_on_signal()
        try:
            connect_node(node, relink=args.relink, wait_for_link=args.wait_for_link,
                         accounts_of=users.accounts_of, redeem_invite=users.redeem_invite,
                         pending_invites=users.pending_invites, accounts_answered=users.accounts_answered,
                         ready=lambda: _ready(node, users))
        except ImportError as exc:
            print(f"dbabrain mcp connect needs the MCP extra: {install_hint('mcp')} ({exc})", file=sys.stderr)
            return 2
        except RelayError as exc:
            # A link that expired or a token refused is a sentence, not a traceback (an unapproved
            # code once ended a link in eleven lines of stack).
            print(f"dbabrain mcp connect: {exc}", file=sys.stderr)
            return 1
        except KeyboardInterrupt:
            return 0
        return 0
    if args.command == "call":
        from dbabrain.mcp.server import call_tool

        text = call_tool(node, args.tool, _arguments(args.arguments))
        print(text)
        # A refused call exited 0, so a script went on as if it had run. The answer is the same text; the exit
        # says whether it held (1 when the tool answered success false).
        try:
            answer = json.loads(text)
        except ValueError:
            return 0
        return 1 if isinstance(answer, dict) and answer.get("success") is False else 0
    try:
        from dbabrain.mcp.server import build_server

        server = build_server(node)
    except ImportError as exc:
        print(f"dbabrain mcp serve needs the MCP SDK: {install_hint('mcp')} ({exc})", file=sys.stderr)
        return 2
    if not node.settings.enabled:
        print("dbabrain mcp: enabled is false in data/mcp_tools.json - no tool is offered.", file=sys.stderr)
    if args.http:
        import uvicorn

        from dbabrain.mcp.server import HTTP_TOKEN_ENV, McpToolError, http_app

        try:
            app = http_app(node, token=os.environ.get(HTTP_TOKEN_ENV, ""), allowed_hosts=args.allowed_host)
        except McpToolError as exc:
            # A token too short, or a node at `signed`: the sentence, not a traceback.
            print(f"dbabrain mcp serve --http: {exc}", file=sys.stderr)
            return 2
        uvicorn.run(app, host=args.bind, port=args.port, log_level="warning")
        return 0
    server.run("stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
