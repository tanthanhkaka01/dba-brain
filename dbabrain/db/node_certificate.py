"""This node's registration with dbabrain.dev, kept in one place - and the door of every premium feature (2.3).

The node's key, with the admin's email, is what runs the premium features - backup, restore, the report pages; a
node not registered does not run them at all. The rule is ``lib.node_registration`` (``certificate_standing``,
``may_run``), pure; this module keeps what a node knows and hands it in.

**One place** (one thing kept in several disagrees with itself): everything the node holds from dbabrain.dev - the node
token, the linked account, the server record (dbabrain.dev's signed address, ``dbbu1``), the registration certificate
(which carries the contact window ``N``, dbabrain.dev's), dbabrain.dev's last signed status and, between a relink and
the registration after it, the token the node held before - is one row of
``mcp_node_registration`` in the runtime store, beside the node_id (``mcp_node_identity``), sealed with the store's
passphrase. Until 2.3 the node_id was in the store and the other five were refs of the secret file, which a deploy
re-made from the master's plaintext source and a ``--merge`` had to carry back; the store is shared by the master and
the worker, so nothing travels now. Nothing reads the old refs: a node linked before relinks (``dbabrain mcp connect
--relink``) and registers again.

* :func:`held` reads the row (``Held``: '' for what is not held); :func:`hold` writes some of its fields - one
  envelope, written only over the version it read (``state_version``), read back and compared. A passphrase change
  re-seals the row as a new one and retires the old (``db.envelope_generations``, ``db.passphrase_rotation``).
* :func:`server_here` - dbabrain.dev's address for every call the node makes to it: the server record re-verified on
  each read against the token held now; none, or one that fails, names the relink - never a default address.
* :func:`keep_status` - asks dbabrain.dev (``GET /node/status``) and keeps its signed answer, the proof of contact;
  the ask states the build this process runs (``lib.build_digest``) and what dbabrain.dev answers of it is recorded
  (``db.data_keys.record_build_answer``) - recorded only: it decides nothing.
* :func:`node_standing` / :func:`gate_here` - the gate, read whole on every call.

Never raises from the gate: a store that does not open is a reason, and the reason refuses (fail closed) - a scheduler
must not stop collecting metrics because the premium half cannot be read. Only the store the node's own
``config.json`` names is opened: ``data/``'s parent's, or the default one for the default ``data/`` - never a guess (a
test's temporary ``data/`` with no ``config.json`` beside it reads no store at all).
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from dbabrain.lib import errors
from dbabrain.lib import node_registration as nr
from dbabrain.lib import secret_text
from dbabrain.lib.dbabrain_key import Decision
from dbabrain.lib.frame_pass import sha256_hex
from dbabrain.lib.secret_text import resolve_key as resolve_store_key

TABLE = "mcp_node_registration"
#: What a passphrase change re-seals (``db.passphrase_rotation``): the id, the one envelope, one active row per node.
ID_COLUMN = "registration_id"
ENVELOPE_COLUMN = "state_envelope"
UNIQUE_COLUMNS = ("node_id",)
#: The envelope's fields - what the node holds from dbabrain.dev. A field this release does not know is refused.
#: ``previous_node_token`` is the token the node held before it was linked again, kept until its next registration is
#: stored: dbabrain.dev moves a node_id to a new token only for a request that names the token it knows the node by
#: (``mcp.relay.register_node``), so that anybody else linked with the account's key cannot take the node's place.
#: Sealed with the rest, and sent nowhere but in that one request.
FIELDS = ("node_token", "account", "server_record", "certificate", "status", "previous_node_token")
#: Fields an earlier release wrote into the envelope and this one reads past: ``contact_seconds`` was ``N`` as the
#: node's admin stated it (``dbabrain mcp contact-set``, since removed: ``N`` is dbabrain.dev's, signed into the
#: certificate). A row sealed with it is still opened - it is sealed, so nobody takes the field out by hand, and
#: refusing it would stop a registered node until it registered again - and its value is never read: ``N`` comes from
#: the certificate only. :func:`hold` leaves it out of the row's next write; a passphrase change re-seals the
#: envelope as it is, and retired rows are never rewritten.
RETIRED_FIELDS = ("contact_seconds",)
#: How often a write is tried again when another writer changed the row since it was read.
WRITE_TRIES = 3


class RegistrationNotKept(errors.OperationFailed):
    """The row could not be read or written as it must be - the reason is said, nothing is guessed."""


class NotGivenBack(RegistrationNotKept):
    """The write was committed and the store does not give the change back: said as that,
    never as "nothing was written"."""


class _ChangedMeanwhile(errors.DbaBrainError):
    """Raised inside a write's transaction so it rolls back whole - then tried again. It never leaves that loop, so
    its kind is the root's (internal): one seen anywhere else is a defect."""


@dataclass(frozen=True)
class Held:
    """What this node holds from dbabrain.dev, as the store gives it now: '' for what it does not hold."""

    node_id: str
    node_token: str = ""
    account: str = ""
    server_record: str = ""
    certificate: str = ""
    status: str = ""
    previous_node_token: str = ""

    def values(self) -> dict[str, str]:
        return {name: getattr(self, name) for name in FIELDS}


def _passphrase(key: str | None) -> str:
    passphrase = resolve_store_key(key) or ""
    if not passphrase:
        raise RegistrationNotKept(f"the store's passphrase is needed ({secret_text.SECRET_KEY_ENV_VAR}): this node's "
                                  "registration with dbabrain.dev is sealed with it")
    return passphrase


def _active(conn: Any, node_id: str) -> Any:
    return conn.execute(f"SELECT {ID_COLUMN}, {ENVELOPE_COLUMN}, state_version FROM {TABLE} "
                        "WHERE node_id = ? AND retired_at IS NULL", (node_id,)).fetchone()


def _open(row: Any, passphrase: str) -> dict[str, str]:
    try:
        opened = secret_text.decrypt_secret_text(json.loads(row[ENVELOPE_COLUMN]), passphrase)
    except Exception as exc:  # noqa: BLE001 - said: a sealed row that does not open is not "nothing held"
        raise RegistrationNotKept(f"this node's registration in the store does not open with this passphrase "
                                  f"({type(exc).__name__})") from None
    unknown = sorted(set(opened) - set(FIELDS) - set(RETIRED_FIELDS))
    if unknown:
        raise RegistrationNotKept(f"this node's registration in the store holds {', '.join(unknown)}, which this "
                                  "release does not read")
    return {name: str(opened.get(name) or "") for name in FIELDS}


def held(store: Any, *, key: str | None = None) -> Held:
    """What the store holds for this node now - read whole on every call, never from a cache. The node_id is made
    here when the store has none yet (``db.mcp_requests.node_id``). :class:`RegistrationNotKept` when the row does not
    open."""
    from dbabrain.db import mcp_requests

    node_id = mcp_requests.node_id(store)
    with store.connect() as conn:
        row = _active(conn, node_id)
    if row is None:
        return Held(node_id=node_id)
    return Held(node_id=node_id, **_open(row, _passphrase(key)))


def hold(store: Any, *, key: str | None = None, now: Any = None, **changes: str) -> Held:
    """``changes`` written into this node's row - each a field of :data:`FIELDS`, '' to hold none - sealed with the
    store's passphrase, then read back and compared. Written only over the version it read: a row another writer
    changed meanwhile is read again and the change made over it (:data:`WRITE_TRIES`), never over an older one.
    Answers what the store holds after; :class:`RegistrationNotKept` when it does not give the change back."""
    from dbabrain.db import mcp_requests
    from dbabrain.db.backend import is_unique_violation
    from dbabrain.db.store_base import utc_now_text

    unknown = sorted(set(changes) - set(FIELDS))
    if unknown:
        raise ValueError(f"no field {', '.join(unknown)} in this node's registration (fields: {', '.join(FIELDS)})")
    wanted = {name: str(value if value is not None else "") for name, value in changes.items()}
    passphrase = _passphrase(key)
    node_id = mcp_requests.node_id(store)
    for _try in range(WRITE_TRIES):
        moment = str(now) if now is not None else utc_now_text()
        try:
            with store.connect() as conn:
                row = _active(conn, node_id)
                values = {name: "" for name in FIELDS} if row is None else _open(row, passphrase)
                values.update(wanted)
                sealed = json.dumps(secret_text.encrypt_secret_text({k: v for k, v in values.items() if v},
                                                                    passphrase))
                if row is None:
                    conn.execute(f"INSERT INTO {TABLE} (node_id, {ENVELOPE_COLUMN}, state_version, created_at, "
                                 "updated_at) VALUES (?, ?, 1, ?, ?)", (node_id, sealed, moment, moment))
                else:
                    cursor = conn.execute(
                        f"UPDATE {TABLE} SET {ENVELOPE_COLUMN} = ?, state_version = state_version + 1, updated_at = ? "
                        f"WHERE {ID_COLUMN} = ? AND state_version = ? AND retired_at IS NULL",
                        (sealed, moment, row[ID_COLUMN], row["state_version"]))
                    if int(getattr(cursor, "rowcount", 0) or 0) != 1:
                        raise _ChangedMeanwhile()
        except _ChangedMeanwhile:
            continue
        except Exception as exc:
            if not is_unique_violation(exc):
                raise
            continue  # another writer made the row first: read it, and write over it
        after = held(store, key=passphrase)
        if any(getattr(after, name) != value for name, value in wanted.items()):
            raise NotGivenBack(f"{', '.join(sorted(wanted))} written into this node's registration, and the "
                                      "store does not give it back")
        return after
    raise RegistrationNotKept(f"this node's registration kept changing under this write ({WRITE_TRIES} tries) - "
                              f"{', '.join(sorted(wanted))} not written; run the command again")


# --------------------------------------------------------------------------- #
# dbabrain.dev's address, and its word on the certificate
# --------------------------------------------------------------------------- #
def server_of(record: Held, *, public_keys: Mapping[str, str] | None = None) -> str:
    """dbabrain.dev's address from what the node holds: its server record verified now against its token
    (``lib.node_registration.server_of``) - :class:`lib.node_registration.RegistrationInvalid` naming the relink when
    there is none, or it does not hold. Never a default address."""
    if not record.node_token:
        raise nr.RegistrationInvalid(f"this node is not linked to dbabrain.dev - run `dbabrain mcp connect` "
                                     f"(a node linked before 2.3: {nr.RELINK})")
    return nr.server_of(record.server_record, node_token=record.node_token, public_keys=public_keys)


def bound_keys(record: Held, *, public_keys: Mapping[str, str] | None = None) -> dict[str, str]:
    """The one signing key this node is bound to (``lib.node_registration.bound_keys``) - what its certificate,
    dbabrain.dev's status and every pass are read with. A node with no server record that holds is bound to none:
    :class:`lib.node_registration.RegistrationInvalid`, never every key of the release."""
    return nr.bound_keys(record.server_record, node_token=record.node_token, public_keys=public_keys)


def server_here(store: Any, *, key: str | None = None, public_keys: Mapping[str, str] | None = None) -> str:
    """dbabrain.dev's address for this node, read from the store and verified now (:func:`server_of`)."""
    return server_of(held(store, key=key), public_keys=public_keys)


def _get(url: str, headers: dict[str, str]) -> tuple[int, dict[str, Any]]:
    request = urllib.request.Request(url, headers={**headers, "user-agent": "dbabrain-node"}, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:  # noqa: S310 - the server record's https origin
            return answer.status, json.loads(answer.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read() or b"{}")
        except ValueError:
            return exc.code, {}


def keep_status(read: Callable[[], Held], write: Callable[..., Held], *,
                record_build: Callable[..., Any],
                get: Callable[..., tuple[int, dict[str, Any]]] | None = None,
                public_keys: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Ask dbabrain.dev - at the address its server record names - for its word on this node's certificate
    (``GET /node/status``) and keep the **signed** answer as received (``dbbs1``): only when the signature is
    dbabrain.dev's and it is about this node's token; written (``write(status=...)``, which reads back and compares).
    Its payload, or :class:`RegistrationNotKept` / :class:`lib.node_registration.RegistrationInvalid` saying why
    nothing was kept - the proof of the node's last contact (``certificate_standing``). ``read`` / ``write`` are
    :func:`held` / :func:`hold` on a store, or a node's own (``mcp.server.Node.registration`` / ``hold``).

    The ask states the build this process runs (``x-dbabrain-build`` / ``x-dbabrain-version``); a build that cannot
    be measured is said and nothing is asked - never an ask that states none. dbabrain.dev's answer about it is
    handed to ``record_build(answer, cert_id=...)`` (``db.data_keys.record_build_answer`` on a store) after the
    status is kept, and said in the payload's ``build`` - ``{stated, answer, recorded, why}``: a build answer that
    cannot be recorded never undoes the proof of contact, which is about the certificate, not the build."""
    from dbabrain.lib import build_digest

    record = read()
    server = server_of(record, public_keys=public_keys)
    try:
        stated = build_digest.running()
    except build_digest.BuildDigestError as exc:
        raise RegistrationNotKept(f"the build this process runs cannot be measured ({exc}) - dbabrain.dev was not "
                                  "asked; nothing kept") from None
    headers = {"authorization": f"Bearer {record.node_token}", "x-dbabrain-build": stated.digest,
               "x-dbabrain-version": stated.version}
    try:
        status, answer = (get or _get)(f"{server}/node/status", headers)
    except (OSError, ValueError) as exc:
        raise RegistrationNotKept(f"dbabrain.dev was not reached ({type(exc).__name__}: {exc}) - nothing kept") from None
    if status != 200:
        raise RegistrationNotKept(f"dbabrain.dev did not say this node's state ({status}: "
                                  f"{answer.get('error') or answer}) - nothing kept")
    signed = str(answer.get("signed") or "")
    try:
        payload = nr.signed_status(signed, public_keys=bound_keys(record, public_keys=public_keys))
    except nr.RegistrationInvalid as exc:
        raise RegistrationNotKept(f"dbabrain.dev's answer carries no status this node can keep ({exc}) - nothing "
                                  "kept") from None
    if payload.get("node") != sha256_hex(record.node_token):
        raise RegistrationNotKept("dbabrain.dev's signed status is for another node token - nothing kept")
    write(status=signed)
    return {**payload, "build": _record_build(answer.get("build"), stated, record_build,
                                              cert_id=str(payload.get("cert_id") or ""))}


def _record_build(answer: Any, stated: Any, record_build: Callable[..., Any], *, cert_id: str) -> dict[str, Any]:
    """dbabrain.dev's word on the build a status ask stated, recorded - or why not, said."""
    said: dict[str, Any] = {"stated": {"digest": stated.digest, "version": stated.version}, "answer": answer,
                            "recorded": False, "why": ""}
    if not isinstance(answer, Mapping):
        said["why"] = "dbabrain.dev's answer says nothing of the build (a Worker before 2.4.0)"
        return said
    if answer.get("digest") != stated.digest:
        said["why"] = (f"dbabrain.dev's answer is about build {str(answer.get('digest'))[:12]}..., not this one "
                       f"({stated.digest[:12]}...) - not recorded")
        return said
    try:
        # A row is written when the answer differs from the one recorded last (record_build answers whether it did);
        # the same answer again is recorded already.
        said["new_row"] = bool(record_build(answer, cert_id=cert_id))
    except Exception as exc:  # noqa: BLE001 - said: the build is recorded only, the contact proof stands
        said["why"] = f"not recorded ({type(exc).__name__}: {str(exc)[:200]})"
        return said
    said["recorded"] = True
    return said


# --------------------------------------------------------------------------- #
# The gate
# --------------------------------------------------------------------------- #
def config_path_of(data_dir: str | Path) -> Path | None:
    """The ``config.json`` of the node whose ``data/`` this is - beside it, or the default for the default
    ``data/``; None when neither holds (no store is opened then)."""
    from dbabrain.lib.config import DEFAULT_CONFIG_PATH
    from dbabrain.lib.paths import DEFAULT_DATA_DIR

    data = Path(data_dir).resolve()
    beside = data.parent / "config.json"
    if beside.is_file():
        return beside
    if data == Path(DEFAULT_DATA_DIR).resolve() and Path(DEFAULT_CONFIG_PATH).is_file():
        return Path(DEFAULT_CONFIG_PATH)
    return None


def open_store(data_dir: str | Path, *, key: str | None = None) -> Any:
    """The runtime store the node's ``config.json`` names - :class:`FileNotFoundError` when none names one."""
    from dbabrain.db.store import DbaBrainStore
    from dbabrain.lib.config import load_config

    path = config_path_of(data_dir)
    if path is None:
        raise FileNotFoundError(f"no config.json beside {Path(data_dir).resolve()} names this node's store")
    return DbaBrainStore.from_config(load_config(path), key=key)


def admin_level() -> int:
    """The level of an admin: the product's own line, which no node restates. Read from the shipped table alone and
    nothing else of it: a node's own ``data/mcp_tool_levels.json`` is about the calls of the MCP tools, and one that a
    new version left a tool short made this certificate *invalid* - no backup, no restore, no report."""
    from dbabrain.lib.mcp_rights import shipped_admin_level

    return shipped_admin_level()


def store_facts(data_dir: str | Path, *, key: str | None = None, store: Any = None) -> dict[str, Any]:
    """``{held, users, admin_level, data_key_ids}`` - what the node holds from dbabrain.dev, its users, the product's
    admin level (:func:`admin_level`) and the dkids its keyring holds (``db.data_keys``). Raises when they cannot be
    read - :func:`node_standing` turns that into the reason."""
    from dbabrain.db import data_keys, mcp_requests

    if store is None:
        store = open_store(data_dir, key=key)
    return {"held": held(store, key=key), "users": mcp_requests.users_and_roles(store)["users"],
            "admin_level": admin_level(),
            "data_key_ids": data_keys.dkids(store)}


def node_standing(data_dir: str | Path, *, key: str | None, now: datetime, store: Any = None,
                  public_keys: Mapping[str, str] | None = None) -> nr.CertificateStanding:
    """Where this node's certificate stands now - its row of the store (no certificate: nothing else is judged), then
    its users, then dbabrain.dev's signed status against the contact window the certificate carries. Read whole on every call: nothing of it
    is kept between two decisions."""
    try:
        facts = store_facts(data_dir, key=key, store=store)
    except Exception as exc:  # noqa: BLE001 - fail closed, with why
        return nr.CertificateStanding("invalid", f"cannot be read: this node's store did not open "
                                                 f"({type(exc).__name__}: {str(exc)[:160]})")
    record: Held = facts["held"]
    if not record.certificate.strip():
        return nr.certificate_standing("", node_id="", token_sha256="", linked_account="", admin_why="", now=now,
                                       data_key_ids=())
    try:
        public_keys = bound_keys(record, public_keys=public_keys)
    except nr.RegistrationInvalid as exc:
        # Bound to no address and no key: a certificate beside no server record is nobody's word on this node.
        return nr.CertificateStanding("invalid", f"cannot be judged: {exc}")
    try:
        # Who the certificate names as its admin - judged by certificate_standing only once its signature, node and
        # term hold, so an unsigned payload's admin decides nothing.
        admin = str(nr.signed_payload(record.certificate, public_keys=public_keys).get("admin_account") or "")
    except nr.RegistrationInvalid:
        admin = ""
    return nr.certificate_standing(
        record.certificate, node_id=record.node_id,
        token_sha256=sha256_hex(record.node_token) if record.node_token else "", linked_account=record.account,
        admin_why=nr.admin_why(facts["users"], admin, facts["admin_level"]), now=now, status=record.status,
        data_key_ids=facts["data_key_ids"], public_keys=public_keys)


def contact_seconds_here(data_dir: str | Path, *, key: str | None,
                         public_keys: Mapping[str, str] | None = None) -> int | None:
    """``N`` as dbabrain.dev signed it into this node's certificate (``lib.node_registration.contact_seconds_of`` on
    the verified payload), for the scheduler's watch to know when to ask dbabrain.dev; None when the node holds no
    certificate, or none that carries it, or it cannot be read - the gate then refuses, naming why
    (``node_standing``)."""
    try:
        record = store_facts(data_dir, key=key)["held"]
        return nr.contact_seconds_of(nr.signed_payload(record.certificate,
                                                       public_keys=bound_keys(record, public_keys=public_keys)))
    except Exception:  # noqa: BLE001 - the gate says why; the watch only does not ask
        return None


def keep_status_on(store: Any, *, key: str | None = None, get: Any = None,
                   public_keys: Mapping[str, str] | None = None) -> dict[str, Any]:
    """:func:`keep_status` on ``store`` - what the scheduler's watch runs, on the store its scan reads."""
    from dbabrain.db import data_keys

    return keep_status(lambda: held(store, key=key), lambda **changes: hold(store, key=key, **changes),
                       record_build=lambda answer, *, cert_id: data_keys.record_build_answer(store, answer,
                                                                                            cert_id=cert_id),
                       get=get, public_keys=public_keys)


def gate_here(feature: str, *, data_dir: str | Path | None = None,
              now: datetime | None = None) -> Decision:
    """May ``feature`` run on this node now - what every gated command asks first (reports, backup / restore, SRE,
    the MCP tools that change something, the assistant), so a run by hand or by the bot obeys the certificate as the
    scheduler does. The app prints the sentence (``lib.dbabrain_key.said_at_the_door``); this decides.

    Until 2.3 this was ``lib.dbabrain_key.gate_here`` and read the dbabrain key; the key now only links a node
    (``lib.dbabrain_key.link_gate_here``)."""
    from dbabrain.lib.paths import resolve_data_dir

    here = node_standing(data_dir if data_dir is not None else resolve_data_dir(), key=resolve_store_key() or None,
                         now=now or datetime.now(timezone.utc))
    return nr.may_run(here, feature)


def server_for_data_dir(data_dir: str | Path | None = None, *, key: str | None = None,
                        public_keys: Mapping[str, str] | None = None) -> str:
    """dbabrain.dev's address for the node whose ``data/`` this is (:func:`server_here`) - what an app that reaches
    dbabrain.dev outside the relay asks (the assistant's AI relay)."""
    from dbabrain.lib.paths import resolve_data_dir

    data = data_dir if data_dir is not None else resolve_data_dir()
    resolved = resolve_store_key(key) or None
    return server_here(open_store(data, key=resolved), key=resolved, public_keys=public_keys)
