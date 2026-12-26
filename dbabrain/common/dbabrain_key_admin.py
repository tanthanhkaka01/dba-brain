"""``key-request`` / ``key-renew`` / ``key-status`` - this node's dbabrain key (1.0.0).

A key comes from dbabrain.dev through a device sign-in (the one way a key is asked for; since 2.3
``dbabrain mcp connect`` itself links only by the key it holds): a code and a link are printed, the person opens the link, signs in with their email and approves, and
dbabrain.dev hands this process a signed key once (``connector/worker/src/key-issue.ts``). It goes
into the node's encrypted secret store as ``DBABRAIN_KEY`` (:data:`lib.dbabrain_key.KEY_REF`) -
and, on a master, into the plaintext source the store is made from too, or the next deploy's
``encrypt-secret`` would drop it.

The order is the point of this module:

1. **the store opens first** - a key handed over and then not storable is lost, and it has already
   replaced the account's earlier key on dbabrain.dev;
2. **the key is read before it is kept** - one this release cannot read (a signing key it does not
   know) is refused with what to do, never stored to fail every gate later;
3. **stored, read back, compared** - nothing is said done until the store gives it back.

**dbabrain.dev's address** (2.3: *a signed record, not a constant*): ``key-request`` has no address to start from,
so its request states ``server`` (an https origin; refused when missing - there is no default), and the key it
receives must name that very origin as its signed ``srv`` or nothing is stored.

``key-status`` reads the key offline (signature, term) and, when the node holds one, asks
dbabrain.dev about it (``GET /key/status``) at the address the key itself names (its ``srv``). The answer is this
call's alone - said, **never kept** (2.3; until then ``runtime/dbabrain_key_status.json`` kept it for the gate, and a
check that failed let the last answer stand): the key only links the node, and the link asks dbabrain.dev itself.

2.3: the key now decides only the link to dbabrain.dev (``dbabrain mcp connect``); the premium features are the
node's registration certificate's (``lib.node_registration``), kept with the rest of the node's registration in its
runtime store (``db.node_certificate``) - which ``common`` never reaches, so dbabrain.dev's word on the certificate
is asked by the scheduler's watch and the ``dbabrain mcp`` commands, no longer here.
"""

from __future__ import annotations

from dbabrain.lib.secret_text import resolve_key as resolve_store_key

import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from dbabrain.lib import dbabrain_key as dk
from dbabrain.lib import errors
from dbabrain.lib import secret_text as _secret_text

#: How long the person has to approve - dbabrain.dev's own expiry of a pending sign-in.
LINK_SECONDS = 600
#: What a node does with no dbabrain key (the daemon skips the rest, said once): key-status says it
#: beside "none", so a reader who skips the key knows the monitoring still runs (1.5.0).
#: The MCP tools that only read left the list - a local call runs as mcp_tools.json's local_user_id, null as
#: shipped (every local call refused), and the key has nothing to do with it; the metric alerts are reports and wait for
#: the certificate (jobs.key_gate).
RUNS_WITHOUT_A_KEY = "metrics, SLA checks, SQL tasks and the web console"


def _http(method: str, url: str, *, body: dict[str, Any] | None = None,
          bearer: str = "", timeout: float = 30) -> tuple[int, dict[str, Any]]:
    headers = {"content-type": "application/json", "user-agent": "dbabrain-node"}
    if bearer:
        headers["authorization"] = f"Bearer {bearer}"
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            return answer.status, json.loads(answer.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read() or b"{}")
        except ValueError:
            return exc.code, {}


def _passphrase() -> str:
    key = resolve_store_key() or ""
    if not key:
        raise errors.NotConfigured(
            f"the secret store's passphrase is needed ({_secret_text.SECRET_KEY_ENV_VAR}): the key is kept "
            "in the encrypted store, never in a file in clear")
    return key


def _held(data_dir: Path, key: str) -> str:
    return str(_secret_text.load_secret_text(data_dir, key=key).get(dk.KEY_REF) or "")


#: How long a machine's name may be in the request: a host's name is 63 at most, and the field is shown to people and
#: sent out of the network, so it is no place for a text.
NODE_NAME_MOST = 64


def request_key(
    data_dir: str | Path,
    *,
    server: str,
    node: str = "",
    plaintext_store: str | Path | None = None,
    http: Callable[..., tuple[int, dict[str, Any]]] = _http,
    sleep: Callable[[float], None] = time.sleep,
    say: Callable[[str], None] = lambda text: print(text, file=sys.stderr, flush=True),
    public_keys: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """The device sign-in at ``server`` (an https origin, stated by the request - never a default), then the key
    stored - see the module's order. The key must name ``server`` as its signed ``srv``."""
    try:
        server = dk.https_origin(server)
    except ValueError as exc:
        raise errors.RequestError(f"key-request states dbabrain.dev's address as \"server\", an https origin "
                                  f"(https://host) - {exc}; nothing was asked") from None
    name = str(node or socket.gethostname()).strip()
    if len(name) > NODE_NAME_MOST or not name.isprintable():
        raise errors.RequestError(f"key-request: \"node\" names this machine in one line of at most {NODE_NAME_MOST} characters; "
                                  "nothing was asked")
    data_dir = Path(data_dir)
    key = _passphrase()
    earlier = _held(data_dir, key)  # 1. the store opens (a wrong passphrase raises here)
    status, start = http("POST", f"{server}/node/link/start",
                         body={"purpose": "key", "node": name})
    if status != 200 or not start.get("device_code"):
        raise errors.Unreachable(f"{server} did not start a sign-in ({status}): {start.get('error') or start}")
    say(f"\nOpen {start['verification_uri']}\nsign in with your email, and approve the code  {start['user_code']}\n")
    deadline = time.monotonic() + int(start.get("expires_in") or LINK_SECONDS)
    interval = max(2, int(start.get("interval") or 5))
    token = ""
    while time.monotonic() < deadline:
        sleep(interval)
        status, answer = http("POST", f"{server}/node/link/poll", body={"device_code": start["device_code"]})
        if status == 200 and answer.get("dbabrain_key"):
            token = str(answer["dbabrain_key"])
            break
        if status == 200 and answer.get("node_token"):
            raise errors.OperationFailed(f"{server} answered a node link, not a key - it does not issue keys yet")
        if status not in (202, 428):
            if str(answer.get("error") or "") == "expired_token":
                # dbabrain.dev ends the code itself, often before the local deadline: said as what it is,
                # not as a refusal.
                break
            raise errors.Refused(f"the sign-in was not approved ({status}): {answer.get('error') or answer}")
    if not token:
        raise errors.Refused("the sign-in expired before it was approved - run key-request again")
    try:
        parsed = dk.parse_key(token, public_keys=public_keys)  # 2. read before it is kept
    except dk.KeyInvalid as exc:
        raise errors.Refused(
            f"dbabrain.dev gave a key this release cannot read ({exc}) - upgrade dbabrain, then run "
            "key-request again; nothing was stored") from exc
    if parsed.server != server:
        # The key's signed srv is where it links the node; one naming another address (or none) was not issued by
        # the service this request asked, or not for this release - never stored.
        raise errors.Refused(
            f"the key {server} gave names {parsed.server or 'no address'} as its dbabrain.dev (srv), not {server} - "
            "refused; nothing was stored")
    if _plaintext_is_a_source(plaintext_store):
        # The master keeps its secrets in secrets/secret_text.json and its deploy regenerates the encrypted
        # store from it: a key only in the encrypted copy would be dropped there (*the master still uses
        # secrets/secret_text.json*).
        _secret_text.set_secret_everywhere(data_dir, dk.KEY_REF, token, key=key, plaintext_store=plaintext_store)
    else:
        # Never put into init's empty file: `init` writes secrets/secret_text.json on every
        # install, and the key went into it - against AGENTS.md rule 4 and _passphrase()'s own sentence.
        _secret_text.set_secret_text(data_dir, dk.KEY_REF, token, key=key, overwrite=True)
    if _held(data_dir, key) != token:  # 3. read back
        raise errors.OperationFailed(f"the key was written but the store does not give it back as {dk.KEY_REF}")
    standing = dk.standing(token, now=now or datetime.now(timezone.utc), public_keys=public_keys)
    return {
        "ref": dk.KEY_REF, "store": str(data_dir / _secret_text.ENCRYPTED_SECRET_TEXT_FILENAME),
        "replaced": bool(earlier), "key": parsed.describe(), "state": standing.state,
    }


def _plaintext_is_a_source(plaintext_store: str | Path | None) -> bool:
    """True when the plaintext file is in use as the store's source: it holds at least one secret.

    ``init``'s file holds only its ``_notes``; a master's holds every secret its deploy re-encrypts. Not
    "already names DBABRAIN_KEY": a master whose file did not yet carry the key would lose it at the next
    deploy. An unreadable file is not a source."""
    if plaintext_store is None or not Path(plaintext_store).is_file():
        return False
    try:
        held = json.loads(Path(plaintext_store).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    return isinstance(held, dict) and any(not str(name).startswith("_") for name in held)


def key_status(
    data_dir: str | Path,
    *,
    online: bool = True,
    http: Callable[..., tuple[int, dict[str, Any]]] = _http,
    public_keys: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """The key's standing offline, dbabrain.dev's answer of this call when one came (never kept), and what the key
    may do. dbabrain.dev is asked at the key's own signed ``srv``; a key that names none, or does not read, is not
    asked about and says why. A check that fails is said under ``online.error`` and leaves the offline standing
    alone - nothing from an earlier call stands in for it."""
    data_dir = Path(data_dir)
    moment = now or datetime.now(timezone.utc)
    token = _held(data_dir, _passphrase())
    answered: dict[str, Any] | None = None
    check: dict[str, Any] = {"asked": False}
    server = ""
    if token and online:
        try:
            server = dk.link_server(dk.parse_key(token, public_keys=public_keys))
        except dk.KeyInvalid as exc:
            check["error"] = f"dbabrain.dev was not asked: {exc} - only the offline check is said"
    if server:
        check["asked"] = True
        try:
            status, answer = http("GET", f"{server}/key/status", bearer=token, timeout=15)
        except (OSError, ValueError) as exc:
            check["error"] = f"dbabrain.dev was not reached ({exc}) - only the offline check is said"
        else:
            if status == 200 and answer.get("state"):
                answered = {"kid": answer.get("kid"), "state": answer.get("state"),
                            "reason": answer.get("reason") or "", "checked_at": dk.iso_utc(moment)}
            else:
                check["error"] = (f"dbabrain.dev answered {status}: {answer.get('error') or answer} - only the "
                                  "offline check is said")
    standing = dk.standing(token, now=moment, online=answered, public_keys=public_keys)
    return {
        "standing": standing.describe(),
        "online": {**check, "answer": answered},
        # 2.3: the key decides only the link; every premium feature is the node's registration certificate's.
        "features": {dk.LINK_FEATURE: dk.may_run(standing, dk.LINK_FEATURE).allowed},
        "how_to_get": dk.HOW_TO_GET if standing.state in ("none", "invalid") else "",
    }
