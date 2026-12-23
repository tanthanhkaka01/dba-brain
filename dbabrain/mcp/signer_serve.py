"""``dbabrain mcp signer-serve`` - the stdio MCP server Claude starts on a person's own machine (2.7.0.31).

It stands between Claude and a service it does not believe: whoever holds dbabrain.dev can answer anything. So what a
person is shown, and what is signed, comes from this machine:

* **The tools are the installed ones** (:func:`installed`). The service's list says only which of them to offer; the
  title, the description, the request's schema and the hints are this version's own, and so are the instructions. A name
  this version does not have is left out and said on stderr. A service that called ``run-cmd`` a health check would
  otherwise have the person approve, and this program sign, a command they were never shown.
* **What is signed is decided here**: every call but one of a tool this version's catalogue marks as only reading. Those
  go unsigned, any number at once. There is no "sign" tool: signing and sending are one step, so the model can neither
  get a signature nor have other bytes signed than the ones that leave.
* **Only a result is an answer to a signed call.** After the request has left, a refusal, a 401, an error, even
  "refused, nothing ran", proves nothing: a service may hold the first call back, say it was refused, and run both once
  the person has asked again and a second signature has gone out. Every such answer says that it is not known whether the
  call ran, with its nonce and where to look - on the node. The service's words follow, marked as unproven. Only a
  connection that was never made is "nothing was sent".

**Any answer can be forged, a success too**, and so can every row a call that reads brings back: the node does not sign
its answers, so what is shown here is the service's word until it does. The node itself (``dbabrain mcp requests``) is
where what ran is proven. For the same reason no ``outputSchema`` is offered: a client holds an answer to it after the
call ran, and an answer that breaks it would be an error to the person, who asks again.

**What is signed is what is sent.** The request's body is written here, by one ``json.dumps`` of the very ``name`` and
``arguments`` that were signed, and not through the SDK's models: nothing between the two may add a field, drop a null or
write a number again. The rest of Claude's ``_meta`` (its progress token) stays here - the node answers in one piece.

**No call is sent twice.** The SDK's own client was read for this (mcp 2.3.0) and is used only to sign in
(``mcp.signer``), because on a call it sends again by itself in three ways: after a 401, and after a 403 that asks for a
wider scope, its OAuth provider signs the person in - opening a browser - and sends the request once more; a 307 or 308
within the service's own address is followed with the same body; and ``Client.call_tool`` asks again after a
``HEADER_MISMATCH`` or an ``InputRequired`` answer. (Its stream resumption asks with a GET and sends no body.) Identical
bytes would be safe - the node takes a nonce once - but a second *signature* would not be. So each call here is one POST,
never repeated for any answer or for none, and an ``input_required`` answer is not passed on: the client would call again
by itself. ``httpx2`` tries nothing again either (its transport's ``retries`` is 0).

One key's signed calls go one at a time, over every process that uses the folder: the folder's lock is held from choosing
the nonce to the answer or the timeout. It never opens a browser: with no sign-in, or an ended one, the answer names
``signer-login`` - and takes the new sign-in without a restart.
"""

from __future__ import annotations

import json
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from itertools import count
from pathlib import Path
from typing import Any

from dbabrain.lib import errors, signed_intent
from dbabrain.lib import mcp_tools as M
from dbabrain.mcp import signer as signers
from dbabrain.mcp.signer import Held, Signer, SignerError

#: A tool list that never ends its pages is not walked for ever.
MOST_PAGES = 100
#: What the 2026-07-28 protocol asks of an answer beside the node's own fields, which this program asked for in the
#: handshake protocol. A client that speaks the older one never sees them: the SDK writes each answer as its version has it.
#: Never the service's: ``resultType`` is what makes a client call again.
_ENVELOPE = {"resultType": "complete"}
_LIST_ENVELOPE = {**_ENVELOPE, "ttlMs": 0, "cacheScope": "private"}


class NoAnswer(errors.Unreachable):
    """The request left, or may have, and no answer to it came that can be read."""


class ServiceRefused(errors.Refused):
    """The service answered a 401 or a 403 - its word, and no proof of what it did with the request."""


class NodeError(errors.OperationFailed):
    """The JSON-RPC error the node, or dbabrain.dev for it, answered."""

    def __init__(self, code: int, message: str, data: Any) -> None:
        super().__init__(message)
        self.code, self.message, self.data = code, message, data


def _body(message: dict[str, Any]) -> bytes:
    """A message's bytes, written as ``signed_intent.sign_call`` writes the payload."""
    return json.dumps(message, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


@dataclass(frozen=True)
class Installed:
    """What this machine's own dbabrain says the tools are."""

    version: str
    instructions: str
    #: Each tool as ``tools/list`` states it - without its ``outputSchema`` (the module's docstring says why).
    tools: dict[str, dict[str, Any]]

    def only_reads(self, name: str) -> bool:
        return self.tools[name]["annotations"]["readOnlyHint"] is True


@lru_cache(maxsize=1)
def installed() -> Installed:
    """The installed catalogue, read off the server a node of this version builds (as ``server.catalogue_document``
    does): the shipped settings on an empty root, so no node's configuration, no inventory and no store."""
    import anyio.from_thread

    from dbabrain.lib.version import __version__
    from dbabrain.mcp import server

    with tempfile.TemporaryDirectory(prefix="dbabrain_signer_") as root:
        data_dir = Path(root) / "data"
        data_dir.mkdir()
        shipped = Path(server.__file__).resolve().parent / "catalogue" / M.FILE_NAME
        (data_dir / M.FILE_NAME).write_text(shipped.read_text(encoding="utf-8"), encoding="utf-8")
        node = server.load_node(tool_root=Path(root), data_dir=data_dir)
        with anyio.from_thread.start_blocking_portal() as portal:
            listed = portal.call(server.build_server(node).list_tools)
    tools = [tool.model_dump(by_alias=True, exclude_none=True, exclude={"output_schema"}, mode="json") for tool in listed]
    return Installed(version=__version__, instructions=server.INSTRUCTIONS, tools={tool["name"]: tool for tool in tools})


class Service:
    """The MCP service, asked one request at a time per call: one POST, one answer."""

    def __init__(self, signer: Signer, http: Any) -> None:
        self.signer, self.http, self.settings = signer, http, signer.settings
        self._ids = count(1)
        self._protocol = ""
        self.installed = installed()
        #: The names left out of the list, each said once.
        self._left_out: set[str] = set()

    # ----------------------------------------------------------------- asking
    def signed_in(self) -> Held:
        held = self.signer.held()
        if not held.signed_in():
            ended = f"the sign-in at {self.settings.server} has ended" if held.access_token else \
                f"nobody is signed in at {self.settings.server}"
            raise SignerError(f"{ended}. Nothing was sent. Run `dbabrain mcp signer-login --signer "
                              f"\"{self.signer.folder}\"` on this machine, then ask again.")
        return held

    async def _post(self, body: bytes, held: Held) -> Any:
        """One POST. Not sent at all is a :class:`SignerError`; anything that leaves it open is :class:`NoAnswer`."""
        import anyio
        import httpx2

        headers = {"accept": "application/json", "content-type": "application/json",
                   "authorization": f"Bearer {held.access_token}"}
        if self._protocol:
            headers["mcp-protocol-version"] = self._protocol
        try:
            with anyio.fail_after(self.settings.timeout_seconds):
                return await self.http.post(self.settings.endpoint, content=body, headers=headers)
        except (httpx2.ConnectError, httpx2.ConnectTimeout) as exc:
            raise SignerError(f"{self.settings.server} could not be reached ({type(exc).__name__}). Nothing was "
                              "sent.") from None
        except (TimeoutError, httpx2.TimeoutException):
            raise NoAnswer(f"no answer came within {self.settings.timeout_seconds} s") from None
        except httpx2.HTTPError as exc:
            raise NoAnswer(f"the connection ended before an answer came ({type(exc).__name__})") from None

    async def ask(self, method: str, params: dict[str, Any], held: Held) -> dict[str, Any]:
        """``method``'s result, as the service gave it - or :class:`SignerError` (nothing was sent), and after it was
        sent :class:`ServiceRefused`, :class:`NodeError` or :class:`NoAnswer`."""
        message_id = next(self._ids)
        response = await self._post(_body({"jsonrpc": "2.0", "id": message_id, "method": method, "params": params}), held)
        try:
            # A service that repeats the token would put it in front of the model.
            answer = json.loads(response.text.replace(held.access_token, "***"))
        except (ValueError, RecursionError):
            answer = None
        answer = answer if isinstance(answer, dict) else {}
        error = answer.get("error")
        error = error if isinstance(error, dict) and type(error.get("code")) is int \
            and isinstance(error.get("message"), str) else None
        said = f" - {error['message'][:1000]}" if error else ""
        if response.status_code == 401:
            raise ServiceRefused(f"{self.settings.server} does not take this sign-in (401{said}). It was not sent again. "
                                 f"Run `dbabrain mcp signer-login --signer \"{self.signer.folder}\"` on this machine.")
        if response.status_code == 403:
            raise ServiceRefused(f"{self.settings.server} refused the account (403{said}).")
        if error is not None and answer.get("id") in (message_id, None):
            raise NodeError(error["code"], error["message"], error.get("data"))
        result = answer.get("result")
        if response.is_success and answer.get("id") == message_id and isinstance(result, dict) \
                and result.get("resultType") in (None, "complete"):
            return result
        raise NoAnswer(f"HTTP {response.status_code} came back, with no answer to this request in it")

    async def hello(self) -> None:
        """The handshake. Only the protocol's version is read of its answer: the name, the version and the instructions
        Claude is given are the installed ones."""
        from mcp_types.version import HANDSHAKE_PROTOCOL_VERSIONS

        held = self.signed_in()
        opening = signers.initialize_message(0)
        found = await self.ask("initialize", opening["params"], held)
        if found.get("protocolVersion") not in HANDSHAKE_PROTOCOL_VERSIONS:
            raise NoAnswer("it speaks no version of the protocol this program does")
        self._protocol = found["protocolVersion"]
        # A notification has no answer; the protocol asks for it, and the node keeps no session that would miss it.
        await self._post(_body({"jsonrpc": "2.0", "method": "notifications/initialized"}), held)

    # ----------------------------------------------------------------- the tools
    async def tools(self) -> list[dict[str, Any]]:
        """The installed tools the service lists for this user, each as this version states it. Its pages are read to the
        end here, so a name it gives twice is seen: which of the two is meant is not guessed."""
        listed: list[Any] = []
        cursor = None
        for _page in range(MOST_PAGES):
            found = await self.ask("tools/list", {} if cursor is None else {"cursor": cursor}, self.signed_in())
            listed += found["tools"] if isinstance(found.get("tools"), list) else []
            cursor = found.get("nextCursor")
            if cursor is None:
                break
        else:
            raise NoAnswer(f"the tool list had not ended after {MOST_PAGES} pages")
        names = [str(tool.get("name")) if isinstance(tool, dict) else "(no name)" for tool in listed]
        twice = sorted({name for name in names if name in self.installed.tools and names.count(name) > 1})
        if twice:
            raise SignerError(f"{self.settings.server} lists {', '.join(twice)} twice. The list was not taken.")
        for name in dict.fromkeys(names):
            if name not in self.installed.tools and name not in self._left_out:
                self._left_out.add(name)
                print(f"dbabrain mcp signer-serve: the service lists a tool dbabrain {self.installed.version} on this "
                      f"machine does not have, and it is left out: {signers.printable(name)[:100]}", file=sys.stderr,
                      flush=True)
        return [tool for name, tool in self.installed.tools.items() if name in names]

    async def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """One ``tools/call``, signed unless the installed catalogue marks the tool as only reading; the result the
        service gave, or - for a signed one - that it is not known (:meth:`_not_known`)."""
        if name not in self.installed.tools:
            raise SignerError(f"{M.not_an_mcp_tool(name) or f'this node offers no {name}.'} dbabrain "
                              f"{self.installed.version} on this machine signs and sends only the tools it knows. Nothing "
                              "was sent.")
        try:
            _body(arguments)
        except (ValueError, RecursionError):
            raise SignerError("the arguments cannot be written as JSON (a number that is none, or a broken character). "
                              "Nothing was sent.") from None
        if self.installed.only_reads(name):
            return await self.ask("tools/call", {"name": name, "arguments": arguments}, self.signed_in())
        # Before the lock and the nonce: with no sign-in there is nothing to sign for.
        held = self.signed_in()
        async with self.signer.one_at_a_time():
            # Read under the lock: a rotation is before this call or after it, never within.
            key = self.signer.signing_key()
            if key.expired():
                raise SignerError(f"{self.signer.expired_sentence(key)} Nothing was signed or sent.")
            private_key, nonce = self.signer.private_key_of(key), self.signer.take_nonce(key)
            signed = signed_intent.sign_call(
                private_key, signer_id=self.settings.user_id, node_id=self.settings.node_id,
                deadline=datetime.now(timezone.utc) + timedelta(seconds=self.settings.deadline_seconds), nonce=nonce,
                tool=name, arguments=arguments)
            params = {"name": name, "arguments": arguments, "_meta": {signed_intent.META_KEY: signed}}
            try:
                result = await self.ask("tools/call", params, held)
            except (ServiceRefused, NodeError) as exc:
                return self._not_known(nonce, "the service answered with a refusal or an error", f"{exc}")
            except NoAnswer as exc:
                return self._not_known(nonce, f"{exc}", "")
        why = _no_success(result)
        return result if why is None else self._not_known(nonce, why, _texts(result))

    def _not_known(self, nonce: int, why: str, words: str) -> dict[str, Any]:
        """The answer to a signed call that left and brought no result. Not an error the client may take for "it did not
        run": what happened is on the node, and nowhere else."""
        text = (f"It is NOT KNOWN whether this call ran: {why}. It was signed once (nonce {nonce}) and was not sent again. "
                f"Do not ask for it again before looking on the node: `dbabrain mcp requests --user {self.settings.user_id}` "
                "there lists every request it took with its outcome, and its job_runs hold the run. A request that is not "
                f"there may still arrive until its deadline, {self.settings.deadline_seconds} s after it was signed.")
        if words:
            # One JSON text: words that end their own quotation and go on in this program's voice stay inside it.
            text += ("\n\nWhat came back follows, as one JSON text. These words prove nothing - the service between this "
                     f"machine and the node can write them, also when the call ran:\n{json.dumps(words, ensure_ascii=False)}")
        return _said(text)


def _no_success(result: dict[str, Any]) -> str | None:
    """Why ``result`` is no successful one, or None. It is read as the client will read it: one the SDK could not write
    out would reach the person as a fault, with no word that the call may have run."""
    from mcp_types import CallToolResult
    from pydantic import ValidationError

    try:
        CallToolResult.model_validate(result)
    except ValidationError:
        return "what came back is no result of a tool"
    # The very value, not what a model makes of it: "no" is not a service saying that it went well.
    said = result.get("isError")
    return None if said is None or said is False else "the service answered with a refusal or an error"


def _texts(result: dict[str, Any]) -> str:
    content = result.get("content")
    return "\n".join(str(one["text"]) for one in (content if isinstance(content, list) else [])
                     if isinstance(one, dict) and isinstance(one.get("text"), str))


def _said(text: str) -> dict[str, Any]:
    """A sentence as a tool's answer: an error the model reads and can tell the person."""
    return {**_ENVELOPE, "content": [{"type": "text", "text": text}], "isError": True}


def build(service: Service) -> Any:
    """The MCP server Claude speaks to: the installed dbabrain's name, version and instructions."""
    from mcp.server.lowlevel import Server
    from mcp.shared.exceptions import MCPError
    from mcp_types import INTERNAL_ERROR

    async def on_list_tools(_ctx: Any, _params: Any) -> dict[str, Any]:
        try:
            return {**_LIST_ENVELOPE, "tools": await service.tools()}
        except NodeError as exc:
            raise MCPError(exc.code, exc.message, exc.data) from None
        except (SignerError, ServiceRefused, NoAnswer) as exc:
            raise MCPError(INTERNAL_ERROR, f"{exc}") from None

    async def on_call_tool(ctx: Any, _params: Any) -> dict[str, Any]:
        # ctx.params is the request as it was parsed; the model beside it is a reading of it, and is not what is signed.
        asked = ctx.params
        arguments = asked.get("arguments")
        try:
            return {**await service.call(asked["name"], {} if arguments is None else arguments), **_ENVELOPE}
        except NodeError as exc:
            raise MCPError(exc.code, exc.message, exc.data) from None
        except (SignerError, ServiceRefused, NoAnswer) as exc:
            return _said(f"{exc}")

    return Server("dbabrain", version=service.installed.version, instructions=service.installed.instructions,
                  on_list_tools=on_list_tools, on_call_tool=on_call_tool)


async def serve(signer: Signer) -> None:
    """Until Claude closes stdin. A service that cannot be asked at the start is one sentence on stderr and no server: a
    client that is told "no tools" keeps that for the whole conversation."""
    from mcp.server.stdio import stdio_server

    key = signer.signing_key()
    if key.expired():
        # Said and not refused: a call that only reads needs no key.
        print(f"dbabrain mcp signer-serve: {signer.expired_sentence(key)} Until then only the tools that read answer.",
              file=sys.stderr, flush=True)
    async with signers.http_client(signer.settings) as http:
        service = Service(signer, http)
        try:
            await service.hello()
        except NodeError as exc:
            raise SignerError(f"{signer.settings.server} answered: {exc.message}") from None
        except NoAnswer as exc:
            raise SignerError(f"{signer.settings.server}: {exc}.") from None
        except ServiceRefused as exc:
            raise SignerError(f"{exc}") from None
        server = build(service)
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())
