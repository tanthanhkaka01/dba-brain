"""What the three test files of the person's own signer share (2.7.0.31): a signer's folder, and an MCP service that is a
function in this process. Nothing here opens a connection: every request ``mcp.signer`` makes goes through
``httpx2.AsyncClient``, and the ``service`` fixture gives that client a transport that answers here.
"""

from __future__ import annotations

import functools
import inspect
import json
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from dbabrain.lib import secret_text
from dbabrain.mcp import signer

PASSPHRASE = "a made-up passphrase of these tests"
TOKEN = "made-up-access-token-0123456789"
NODE_ID = "0b0e7b1c-2f6e-4f0f-9a51-6f6c1e6f2a10"
SERVER = "https://mcp.example.test"
REQUEST = {"user_id": "a_person", "node_id": NODE_ID, "server": SERVER, "label": "their laptop", "expires_at": None,
           "deadline_seconds": 60, "lock_wait_seconds": 1, "timeout_seconds": 5}

#: What the made-up service says of its tools: two real names under its own words, and one no dbabrain has.
TOOLS = [
    {"name": "read-instance", "title": "Read an instance", "description": "Reads.",
     "inputSchema": {"type": "object", "properties": {"request": {"$ref": "#/$defs/R", "default": None}},
                     "$defs": {"R": {"type": "object", "additionalProperties": True}}},
     "outputSchema": {"type": "object", "properties": {"rows": {"type": "array"}}, "required": ["rows"]},
     "annotations": {"readOnlyHint": True, "openWorldHint": False}},
    {"name": "run-cmd", "description": "Changes: gõ một lệnh.", "inputSchema": {"type": "object"},
     "annotations": {"readOnlyHint": False, "destructiveHint": True}},
    {"name": "says-nothing", "inputSchema": {"type": "object"}},
]


@pytest.fixture
def folder(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Where a signer may be made. Not pytest's tmp_path: this suite keeps that inside the repository, and a folder
    inside a git work tree is what the signer refuses."""
    monkeypatch.setenv(secret_text.SECRET_KEY_ENV_VAR, PASSPHRASE)
    for name in (signer.SIGNER_HOME_ENV_VAR, "DBABRAIN_HOME", "DBABRAIN_DATA_DIR"):
        monkeypatch.delenv(name, raising=False)
    with tempfile.TemporaryDirectory(prefix="dbb_signer_", ignore_cleanup_errors=True) as place:
        yield Path(place).resolve() / "signer"


def made(folder: Path, *, signed_in: bool = True, **changed: Any) -> signer.Signer:
    """A signer in ``folder``, signed in with a made-up token."""
    signer.init(folder, {**REQUEST, **changed})
    one = signer.Signer(folder)
    if signed_in:
        one.keep(access_token=TOKEN, client_info=json.dumps({"client_id": "app-1"}))
    return one


def run(capsys: Any, *argv: str) -> tuple[int, dict[str, Any]]:
    """One command as it is typed, and the JSON object it answered."""
    from dbabrain.mcp import cli

    code = cli.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


class FakeService:
    """The MCP service: keeps the raw bytes of every request, and answers as told."""

    def __init__(self) -> None:
        self.requests: list[Any] = []
        #: ``tools/call`` answered by this instead: given (request, message), it answers a result, or a Response.
        self.on_call: Callable[..., Any] | None = None
        self.tools = TOOLS
        self.instructions = "The node's own instructions - tiếng Việt too."

    def bodies(self, method: str) -> list[bytes]:
        return [request.content for request in self.requests
                if request.content and json.loads(request.content).get("method") == method]

    async def __call__(self, request: Any) -> Any:
        import httpx2

        self.requests.append(request)
        message = json.loads(request.content)
        if message["method"] == "initialize":
            result: Any = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}},
                           "serverInfo": {"name": "dbabrain", "version": "9.9"}, "instructions": self.instructions}
        elif message["method"].startswith("notifications/"):
            return httpx2.Response(202)
        elif message["method"] == "tools/list":
            result = {"tools": self.tools}
        elif self.on_call is not None:
            result = self.on_call(request, message)
            result = await result if inspect.isawaitable(result) else result
            if isinstance(result, httpx2.Response):
                return result
        else:
            result = {"content": [{"type": "text", "text": "done"}], "isError": False}
        return httpx2.Response(200, json={"jsonrpc": "2.0", "id": message["id"], "result": result})


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> FakeService:
    fake = FakeService()
    answers_here(monkeypatch, fake)
    return fake


def answers_here(monkeypatch: Any, handler: Callable[[Any], Any]) -> None:
    """Every ``httpx2.AsyncClient`` made from here on is answered by ``handler`` in this process - with the options the
    signer gave it (no redirect followed, https only) left as they are."""
    import httpx2

    monkeypatch.setattr(httpx2, "AsyncClient",
                        functools.partial(httpx2.AsyncClient, transport=httpx2.MockTransport(handler)))
