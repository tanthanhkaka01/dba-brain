r"""Registering one database to monitor, as a single operation.

Until 2026-09-10 this took **four hand-edits and a plaintext password on disk**, and it was the
first real thing a new user had to do:

1. add an object to ``data/db_instances.json`` — eight fields, three of which fail in ways that do
   not name themselves;
2. add a matching group to ``data/users.json``, keyed on the same ``server_id``;
3. write the password into ``secrets/secret_text.json`` **in the clear**;
4. run ``encrypt-secret`` to turn that into ``data/encrypted_secret_text.json``, and remember to
   delete the plaintext.

Four files for one idea, with the identity (``server_id``) repeated in two of them and the
credential name repeated in three. Nothing checked that they agreed, and the failure mode of
getting it wrong is a target that resolves to no credential — reported, eventually, by
``check-credentials``, which is a different command run at a different time.

**The password never touches the disk unencrypted here.** Step 3 above is the one that cannot be
undone by deleting a file afterwards: a plaintext secret that existed for ten seconds is a
plaintext secret that is in the editor's undo history, the shell's history, and whatever backed the
directory up in between. This reads the encrypted store, adds the entry, and writes the store back.
"""

from __future__ import annotations

from dbabrain.lib import errors
import json
from pathlib import Path
from typing import Any

from dbabrain.lib import data_sources
from dbabrain.lib import field_names
from dbabrain.lib import instance_fields
from dbabrain.lib import login_addresses
from dbabrain.lib import secret_text as _secret_text
from dbabrain.lib import sql_access as _sql_access
from dbabrain.lib import stated_facts
from dbabrain.lib.file_lock import FileLock
from dbabrain.lib.json_io import atomic_write_text

#: Fields every target needs, whatever the engine. Anything else is optional and passed through, so
#: a field this module has never heard of still reaches `db_instances.json` rather than being
#: silently dropped — the inventory grows faster than any allow-list of keys would.
REQUIRED_FIELDS: tuple[str, ...] = ("server_id", "db_type", "ip")

#: What a REGISTRATION states besides those (0.39.0): the inventory reference marks both
#: required of every record, and this command wrote records without them. Nothing can stand in for
#: either - which site a machine belongs to and whether it is production are known to its owner,
#: not derivable from an ip - and a restore onto a target whose record states no environment is
#: refused, so a record written without one is a target no restore can use. A ``keep_default``
#: request writes no inventory field, so it carries neither.
REGISTRATION_FIELDS: tuple[str, ...] = ("site", "environment")

#: What each engine listens on when the caller does not say. Stated rather than defaulted to 1433
#: for everything, because a wrong port fails as a timeout, which reads as "the host is down".
#: ``host`` is absent on purpose - it has nothing to connect to, and its port stays ``None``.
DEFAULT_PORTS: dict[str, int] = {
    "sqlserver": 1433, "oracle": 1521, "postgresql": 5432, "postgres": 5432, "mysql": 3306,
}

#: A machine with no database on it, re-exported from the module that owns the config vocabulary.
#: It was defined here first and moved to `lib.sql_access` on 2026-09-14, when `check-credentials`
#: turned out to be recognising a host by a different test (`if not db_type`) and reporting four
#: correct records as broken. One name, one place, three readers.
#:
#: It was also left out of this command's help text, which listed the four engines, and that cost
#: every host-only record in this estate a hand-edit: the command could always take one, and
#: nothing said so where anybody was looking.
HOST_ONLY_DB_TYPE = _sql_access.HOST_ONLY_DB_TYPE

#: Engines whose connection takes a real database name. SQL Server is absent because collection
#: always connects to `master` and the metric SQL does its own USE; Oracle because it connects by
#: service and ignores the database entirely.
_DATABASE_IS_NAMED: frozenset[str] = frozenset({"postgresql", "mysql"})

#: What to name when the target is the instance rather than one database on it.
_NEUTRAL_DATABASE: dict[str, str] = {"postgresql": "postgres", "mysql": "information_schema"}


#: The command's help, beside the behaviour it describes.
USAGE = """usage: python -m dbabrain.common.cli instance-add <json>|@<file>|- [--key-base64 ...]

Registers ONE database to monitor: the inventory record, its credential, and the secret behind it.
Replaces four hand-edits (db_instances.json, users.json, secrets/secret_text.json, encrypt-secret)
with one call, and the password never reaches the disk in the clear.

  server_id      required. Its name everywhere - reports, alerts, commands
  db_type        required. sqlserver | oracle | postgresql | mysql | host
  ip             required
  site           required. The site or company the machine belongs to (a short code)
  environment    required. prod | uat | test | dev, or the estate's own label. A restore
                 onto a target whose record states none is refused, and nothing guesses it:
                 only the machine's owner knows whether it is production
  port           optional. Defaults per engine (1433 / 1521 / 5432 / 3306); none for host
  database_name  REQUIRED for postgresql and mysql - the database to connect to. Use
                 "postgres" / "information_schema" to monitor the instance itself. Absent,
                 this command refuses the record, and one written by hand without it is
                 refused at every connection (rules R50) - nothing is taken in its place.
                 SQL Server does not take one (collection connects to master); Oracle
                 connects BY service
  major_version  state it: it selects which SQL a metric runs. SQL Server 10 = 2008 /
                 2008 R2, 11 = 2012, 12 = 2014, 13 = 2016, 14 = 2017, 15 = 2019, 16 = 2022,
                 17 = 2025; PostgreSQL its major (18 for 18.6). A metric whose SQL differs
                 by version does not run on a target that states none - it is not
                 guessed, and the answer warns

Each engine's own fields (2.2, rules R59) - describe-object db_instance gives every field's
required_by, and an active record with a gap is refused with every gap named:

  os, platform, owner   every record: what the machine runs, windows | linux, who answers for it
  server_name    SQL Server and host: the machine's own name as it answers
  instance_name  SQL Server (MSSQLSERVER for the default) and Oracle (its SID; sid when they differ)
  service_name   Oracle: the service a connection asks for
  oracle_home    Oracle on the host itself (no container_name): the home whose sqlplus, rman and
                 imp a restore runs - an SSH login reads no profile
  pg_data_dir    PostgreSQL: the data directory a restore rebuilds
  pg_bin_dir     PostgreSQL on the host itself: the binaries that run its cluster
  a login        every engine: username (+ password or password_ref), its default credential

The login - a record that names none has none:

  username       the login. On a terminal its password is asked for, not shown, when the request states
                 neither of these; with nobody to ask, the request states one of them:
    password       stored straight into the ENCRYPTED store; never written in clear
    password_ref   the name of a secret that already exists
  credential_name  optional; derived from server_id + db_type when absent. It is written to the
                 record as default_credential_name - a reference, never the login itself

Changing what is there:

  replace        overwrite an existing server_id instead of refusing
  keep_default   add this login BESIDE a registered server's default, which stays its
                 default: users.json and the secret are written, db_instances.json is not.
                 Needs the server already registered (db_type and ip as on its record), a
                 username, and a credential_name other than the default's; no inventory
                 field - so no site and no environment. With replace, a login of that name
                 is overwritten

Anything else in the object is passed through to the inventory record, so service_name,
platform, cmd_access and note all reach it unchanged. service_name is a LABEL on SQL Server,
not a database. An older spelling (enabled, env, ord, database, db_name) is accepted and
written under the standard name.

db_type "host" is a machine with NO database - an application server, a hypervisor, a VM that
only needs OS metrics. It takes no port, no username and no database credential; give it a
platform (windows | linux) and a cmd_access block, and give it an OS login with

  python -m dbabrain.common.cli remote-credential-add ...

which is the command that writes users.json remote_credentials. Registering a host here and
stopping is a target that collects nothing - the record exists and nothing can log in to it.
"""


class InstanceAdminError(errors.DbaBrainError, RuntimeError):
    """The target cannot be registered as asked."""

    kind = errors.KIND_REQUEST


def _read(path: Path, root_key: str) -> dict[str, Any]:
    if not path.exists():
        return {root_key: []}
    try:
        data = json.loads(path.read_bytes().decode("utf-8-sig"))
    except ValueError as exc:
        raise InstanceAdminError(f"{path.name} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise InstanceAdminError(f"{path.name} is not a JSON object.")
    data.setdefault(root_key, [])
    return data


def _as_written(path: Path, data: dict[str, Any]) -> str:
    """``data`` as ``path`` will hold it. Made for every file of a registration before the first one is written: half of a
    character in the request (a lone ``\\ud800``) is what no file can hold, and it was found with the secret and the login
    stored and the record that names them not."""
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise InstanceAdminError(
            f"a value of the request holds {ascii(text[exc.start])}, which is half of a character - {path.name} cannot "
            "hold it. Nothing was written.") from None
    return text


def _default_credential_name(server_id: str, db_type: str) -> str:
    """A credential name derived from the target, so the two cannot disagree.

    Shouty and underscored because that is how every ref in a real estate reads, and because the
    same string is used as the secret ref — a lowercase one beside nine uppercase ones is the kind
    of difference that survives review and fails at connect time.
    """
    engine = {"postgres": "PG", "postgresql": "PG", "sqlserver": "MSSQL",
              "oracle": "ORA", "mysql": "MYSQL"}.get(str(db_type).lower(), "DB")
    slug = "".join(char if char.isalnum() else "_" for char in str(server_id)).strip("_").upper()
    while "__" in slug:
        slug = slug.replace("__", "_")
    return f"{engine}_{slug}_MONITOR"


def add_instance(request: dict[str, Any] | None = None, *,
                 data_dir: str | Path | None = None,
                 key: str | None = None) -> dict[str, Any]:
    """Register one target: inventory, credential and secret, in one operation.

    Request fields: ``server_id``, ``db_type``, ``ip`` are required, and a registration also states
    ``site`` and ``environment`` (:data:`REGISTRATION_FIELDS`); ``port``, ``major_version``,
    ``service_name``, ``active``, ``note`` and anything else are passed through to the inventory
    record, under the standard names (``lib.field_names``) whatever spelling the request used.
    ``username`` plus either ``password`` or ``password_ref`` supply the login; ``credential_name``
    is derived from the target when it is not given. ``replace`` allows writing over an existing
    ``server_id``: what the request names is written, what it does not name is kept (:func:`_kept_from`).
    ``keep_default`` adds the login beside a registered server's default instead
    (:func:`_add_beside_default`).
    """
    payload, _renamed, conflicts = field_names.standardize(dict(request or {}), "db_instance")
    if conflicts:
        raise InstanceAdminError(
            "the request names one field twice with different values: " + "; ".join(
                f"{item['standard']} = {item['values']}" for item in conflicts))
    root = Path(data_dir) if data_dir else data_sources.DEFAULT_DATA_DIR

    # Judged from the request alone (rules R09), and every missing field named in one refusal: a
    # registration refused for its ip and then again for its site is two round trips for one form.
    registering = not payload.get("keep_default")
    wanted = REQUIRED_FIELDS + (REGISTRATION_FIELDS if registering else ())
    missing = [name for name in wanted if not str(payload.get(name) or "").strip()]
    if missing:
        raise InstanceAdminError(
            f"missing required field(s): {', '.join(missing)}. A target needs at least a "
            "server_id (its name everywhere), a db_type and an ip"
            + (", and its record states the site it belongs to and its environment (prod, uat, "
               "test, dev or the estate's own label) - a restore onto a target with no environment "
               "is refused, and only the machine's owner knows whether it is production"
               if registering else "") + ". Nothing was written.")

    server_id = str(payload["server_id"]).strip()
    db_type = str(payload["db_type"]).strip().lower()
    username = str(payload.get("username") or "").strip()
    password = payload.get("password")
    password_ref = str(payload.get("password_ref") or "").strip()
    credential_name = str(payload.get("credential_name") or "").strip() or \
        _default_credential_name(server_id, db_type)

    if password is not None and password_ref:
        raise InstanceAdminError(
            "give either password (stored encrypted here) or password_ref (a secret that already "
            "exists), not both - two answers to 'which secret' is how the wrong one gets used.")
    if username and password is None and not password_ref:
        raise InstanceAdminError(
            f"username {username!r} was given with no password and no password_ref, so the target "
            "would resolve to no credential. Run it on a terminal, where the password is asked for, or pass password to store one, "
            "or password_ref to point at a secret that already exists.")
    # A database login on a machine with no database is a credential nothing will ever read, and
    # it looks configured. The OS login such a host actually needs is a different file and a
    # different command, so say which rather than writing the wrong one.
    if db_type == HOST_ONLY_DB_TYPE and username:
        raise InstanceAdminError(
            f"db_type 'host' is a machine with no database, so the database login {username!r} "
            "would be stored where nothing reads it. Register the host without a username, then "
            "give it an OS login with 'remote-credential-add', which writes users.json "
            "remote_credentials and the cmd_access block that names it.")
    # Before anything is written, because the refusal says nothing was: until 0.26.0 it was raised
    # after users.json already held the new login, a credential with no secret behind it.
    if username and password is not None and not key:
        raise InstanceAdminError(
            "a password was given but no passphrase is available to encrypt it. Export "
            "DBABRAIN_SECRET_KEY, or pass --key-base64. Nothing was written.")

    served = _served(root)
    if payload.get("keep_default"):
        return _add_beside_default(
            payload, root, server_id=server_id, db_type=db_type, username=username,
            password=password, password_ref=password_ref, key=key, served=served)

    # Every engine but SQL Server connects to a NAMED database. Until 2.2 the target builder took
    # `service_name or instance_name or server_name or server_id` in its place - so a label, or
    # the record's own name, was handed to the server as a database (`database "DBOPS-STORE" does
    # not exist`, which names the label and not the mistake). Nothing is taken in its place: a
    # record without it is refused here and at every connection (rules R50), and this sentence
    # says so - it said "falls back to the server_id" after that was no longer true. Oracle is
    # exempt: it connects BY service and ignores the database.
    if db_type in _DATABASE_IS_NAMED and not str(payload.get("database_name") or "").strip():
        label = str(payload.get("service_name") or "").strip()
        # The values that are NOT used are quoted, so a reader who expected one of them sees it named.
        not_used = (f"not service_name {label!r}, " if label else "") + f"not the server_id {server_id!r}"
        raise InstanceAdminError(
            f"a {db_type} target needs the database to connect to - give database_name; nothing is "
            f"taken in its place ({not_used}). Use database_name "
            f"\"{_NEUTRAL_DATABASE[db_type]}\" to monitor the instance itself, or name the database this "
            "target is actually about. Nothing was written.")

    instances_path = data_sources.db_instances_path(root)
    instances = _read(instances_path, "db_instances")
    existing = [item for item in instances["db_instances"]
                if isinstance(item, dict) and str(item.get("server_id")) == server_id]
    if existing and not payload.get("replace"):
        raise InstanceAdminError(
            f"{server_id} is already in {instances_path.name}. Pass replace to overwrite it - a "
            "silent overwrite of a target somebody else added is not something to guess at.")

    record: dict[str, Any] = {
        key_name: value for key_name, value in payload.items()
        if key_name not in {"username", "password", "password_ref", "credential_name",
                            "replace", "verify", "role", "keep_default"}
    }
    record["server_id"] = server_id
    record["db_type"] = db_type
    kept, said_of_replacing = _kept_from(existing[0], record) if existing else ({}, [])
    record = {**kept, **{name: value for name, value in record.items() if not existing or value is not None}}
    wrong = instance_fields.misnamed(record)
    if wrong:
        # Not repeated: what does not fit a name is somebody's text.
        raise InstanceAdminError("; ".join(f"{name} is a name - {may_be}" for name, may_be in wrong) + ". Nothing was written.")
    record.setdefault("port", DEFAULT_PORTS.get(db_type, 0) or None)
    record.setdefault("active", True)
    # A record that would leave a fact to a default is refused before anything is written (rules
    # R50): the loaders refuse it where it is used, so writing it would register a target that
    # never runs. An inactive one runs nothing, and is held to it when switched on.
    if username:
        record["default_credential_name"] = credential_name
    if record.get("active") is not False:
        gaps = stated_facts.instance_gaps(record)
        if gaps:
            raise InstanceAdminError(f"{stated_facts.sentence(gaps)} Nothing was written.")
        # Each engine's own fields (2.2; rules R59): every one its engine requires, named together - the
        # reference's db_instance.required_by is the same table. cmd_access is remote-credential-add's, which writes
        # it with the OS login it names, so it is said in the answer instead.
        unstated = instance_fields.gaps(record, leave_out=("cmd_access",))
        if unstated:
            raise InstanceAdminError(f"{instance_fields.sentence(server_id, unstated)} Give each in the request - "
                                     "describe-object db_instance says what each engine needs. Nothing was written.")

    instances["db_instances"] = [item for item in instances["db_instances"]
                                 if not (isinstance(item, dict)
                                         and str(item.get("server_id")) == server_id)]
    instances["db_instances"].append(record)

    written: list[str] = [instances_path.name]
    secret_written = ""
    instances_text = _as_written(instances_path, instances)

    if username:
        users_path, users, _ = _with_credential(root, server_id, db_type, {
            "credential_name": credential_name,
            "username": username,
            "password_ref": password_ref or credential_name,
            "role": str(payload.get("role") or "monitor"),
        })
        users_text = _as_written(users_path, users)
        # The secret first: a store that will not open with this passphrase refuses here, and the
        # refusal says nothing was written - until 0.26.0 users.json already held the login by then.
        # It is the last thing that may refuse: both files are ready as they will be written.
        if password is not None:
            secret_written = _store_secret(root, credential_name, str(password), str(key))
            written.append(Path(secret_written).name)
        atomic_write_text(users_path, users_text)
        written.append(users_path.name)

    # The inventory is written last, so a failure encrypting the password does not leave a target
    # registered with a credential that has no value behind it - the exact half-configured state
    # `check-credentials` exists to find, arrived at by the command meant to prevent it.
    atomic_write_text(instances_path, instances_text)

    return {
        "server_id": server_id,
        "db_type": db_type,
        "port": record.get("port"),
        "credential_name": credential_name if username else "",
        "password_ref": (password_ref or credential_name) if username else "",
        "password_stored_encrypted": bool(password is not None),
        "replaced": bool(existing),
        "logins_at_new_address": login_addresses.at_new_addresses(
            served, _served(root), typed=[credential_name] if password is not None else []),
        "files_written": written,
        "next": [
            "dbabrain check-credentials",
            # 1.5.0: this said `dbabrain common.cli run-sql '{"target": ...}'` - no such command,
            # and run-sql takes a connection, never a server_id (R09): the first step a new install was
            # told to take after adding a server failed twice. check-secret signs in with the login just
            # stored, by its ref, on the host the inventory names.
            # It named the ref in single-quoted JSON with double quotes inside, which PowerShell 5.1
            # hands over without them - the first command after adding a server failed on the shell the guide uses.
            # '{}' signs in with every stored login, this one among them, and reads the same on every shell.
            "dbabrain common check-secret '{}'",
            "dbabrain metrics collect --dry-run",
        ],
        "warnings": said_of_replacing + _unstated_version(db_type, record) + _unstated_access(record),
    }


def _kept_from(old: dict[str, Any], named: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """What a record written over an older one keeps of it, and the sentences that say so.

    Until 2.10 ``replace`` wrote the request alone, and the answer said nothing: a server re-registered to change its address lost
    its ``cmd_access``, so its host was read no more; its ``metrics`` block, so every alert somebody had lowered was back; and
    ``active: false``, so a server that was switched off was asked again. A field the request does not name is kept; one it states as
    null is taken off. An entry that becomes another engine's keeps nothing: its fields were the other engine's."""
    missing = sorted(name for name in old if name not in named)
    if not missing:
        return {}, []
    was, becomes = str(old.get("db_type") or ""), str(named.get("db_type") or "")
    if was != becomes:
        return {}, [f"the record was a {was} server's and is a {becomes} one's now: its {', '.join(missing)} went with it - name in the "
                    "request what still holds"]
    kept = {name: old[name] for name in missing}
    # What a new record would hold as well is no news: its port, and that it is active.
    worth_saying = [name for name in missing if old[name] != {"active": True, "port": DEFAULT_PORTS.get(was)}.get(name, object())]
    if not worth_saying:
        return kept, []
    off = " active stays false: the server is still switched off." if old.get("active") is False and "active" in kept else ""
    return kept, [
        f"kept from the record that was there, because the request does not name it: {', '.join(worth_saying)}. Name a field to "
        f"change it, or state it as null to take it off.{off}"]


def _served(root: Path) -> login_addresses.Served:
    """Where each stored password is sent, by the two files as they are now."""
    return login_addresses.served(_read(data_sources.db_instances_path(root), "db_instances"),
                                  _read(data_sources.users_path(root), "database_credentials"))


def _unstated_access(record: dict[str, Any]) -> list[str]:
    """A record whose engine requires cmd_access and states none: instance-add leaves it to
    remote-credential-add, which writes it with the login it names - said now, not found by check-objects later."""
    if record.get("active") is False or instance_fields.term("cmd_access", record) != instance_fields.REQUIRED \
            or instance_fields.stated(record.get("cmd_access")):
        return []
    return [f"cmd_access is required on a {instance_fields.engine(record)} record and is not stated yet: give the "
            "host its OS login with remote-credential-add, which writes the cmd_access that names it."]


def _unstated_version(db_type: str, record: dict[str, Any]) -> list[str]:
    """What a record without ``major_version`` will not collect: a metric whose SQL differs by version
    is not guessed for it, so it is said here, at the moment the record is written, not found later in a scan."""
    if db_type in ("", "host") or record.get("major_version") or record.get(f"{db_type}_major_version"):
        return []
    return [f"major_version is not stated: the metrics whose SQL differs by {db_type} version will not run on this "
            f"target until it is (e.g. major_version 18 for PostgreSQL 18.6) - add it with replace."]


def _with_credential(root: Path, server_id: str, db_type: str,
                     credential: dict[str, Any]) -> tuple[Path, dict[str, Any], bool]:
    """``users.json`` with ``credential`` put into its server's group - in memory, not yet written.

    Returns the path, the document, and whether a login of that name was already there.
    """
    users_path = data_sources.users_path(root)
    users = _read(users_path, "database_credentials")
    users.setdefault("database_credentials", [])
    # The credential is replaced INSIDE its group, never the group itself. A server
    # legitimately carries more than one database login - a monitor account and a DBA
    # account, or `sys` beside an application user - and four of this estate's do. Replacing
    # the group to add one silently deleted the others, which is only visible later as a
    # target that resolves to the wrong login or to none. Measured, standing a node up one
    # `instance-add` at a time: 38 groups on the master came back as 34.
    group = next((item for item in users["database_credentials"]
                  if isinstance(item, dict) and str(item.get("server_id")) == server_id), None)
    if group is None:
        group = {"server_id": server_id, "db_type": db_type, "credentials": []}
        users["database_credentials"].append(group)
    else:
        group["db_type"] = db_type
    name = str(credential["credential_name"])
    before = list(group.get("credentials") or [])
    group["credentials"] = [item for item in before
                            if str(item.get("credential_name") or "") != name]
    had_it = len(group["credentials"]) != len(before)
    group["credentials"].append(credential)
    return users_path, users, had_it


#: What a ``keep_default`` request may carry: the login, and the three fields that say which
#: registered server it is for. Anything else is an inventory field, and this path writes none.
_BESIDE_DEFAULT_FIELDS: frozenset[str] = frozenset({
    "server_id", "db_type", "ip", "username", "password", "password_ref", "credential_name",
    "role", "replace", "keep_default",
})


def _add_beside_default(payload: dict[str, Any], root: Path, *, server_id: str, db_type: str,
                        username: str, password: Any, password_ref: str,
                        key: str | None, served: login_addresses.Served) -> dict[str, Any]:
    """A second database login on a registered server, its default left as it is.

    Until 0.26.0 the only way to write one was to register the server again with the new login -
    which moved its ``default_credential_name`` - and then again with the old one to move it back
    (ten such logins on one estate, copied between nodes by hand). Every
    refusal here is a request that would otherwise write something other than what it says.
    """
    instances_path = data_sources.db_instances_path(root)
    instances = _read(instances_path, "db_instances")
    record = next((item for item in instances["db_instances"]
                   if isinstance(item, dict) and str(item.get("server_id")) == server_id), None)
    if record is None:
        raise InstanceAdminError(
            f"keep_default adds a login beside a registered server's default, and {server_id} is "
            f"not in {instances_path.name}. Register it first, without keep_default.")
    # db_type and ip are required of every instance-add request; here they must name the record,
    # so a login meant for one server is not filed under another one's server_id.
    stated = {"db_type": db_type, "ip": str(payload.get("ip") or "").strip()}
    on_record = {"db_type": str(record.get("db_type") or "").strip().lower(),
                 "ip": str(record.get("ip") or "").strip()}
    differing = [f"{name} {stated[name]!r} (the record says {on_record[name]!r})"
                 for name in stated if stated[name] != on_record[name]]
    if differing:
        raise InstanceAdminError(
            f"keep_default: the request does not describe {server_id} as registered - "
            + "; ".join(differing) + ". Nothing was written.")
    extra = sorted(name for name in payload if name not in _BESIDE_DEFAULT_FIELDS)
    if extra:
        raise InstanceAdminError(
            "keep_default writes no inventory field, so these would be ignored: "
            + ", ".join(extra) + ". Change the record with replace, without keep_default.")
    if not username:
        raise InstanceAdminError(
            "keep_default adds a login, and the request names none: give username, with password "
            "or password_ref.")
    credential_name = str(payload.get("credential_name") or "").strip()
    default_name = str(record.get("default_credential_name") or "").strip()
    # The derived name is the one a server's default login is given, so deriving it here would
    # write the new login over the default this request asks to keep.
    if not credential_name:
        raise InstanceAdminError(
            f"keep_default needs a credential_name: the derived one "
            f"({_default_credential_name(server_id, db_type)}) is the name a default login gets.")
    if credential_name == default_name:
        raise InstanceAdminError(
            f"{credential_name} is {server_id}'s default login, which keep_default leaves as it is. "
            "To change the default, run without keep_default, with replace.")

    users_path, users, had_it = _with_credential(root, server_id, db_type, {
        "credential_name": credential_name,
        "username": username,
        "password_ref": password_ref or credential_name,
        "role": str(payload.get("role") or "monitor"),
    })
    if had_it and not payload.get("replace"):
        raise InstanceAdminError(
            f"{server_id} already has a login named {credential_name}. Pass replace to overwrite "
            "it - a silent overwrite of a login somebody else added is not something to guess at.")

    written: list[str] = []
    users_text = _as_written(users_path, users)
    if password is not None:
        written.append(Path(_store_secret(root, credential_name, str(password), str(key))).name)
    atomic_write_text(users_path, users_text)
    written.append(users_path.name)
    return {
        "server_id": server_id,
        "db_type": db_type,
        "port": record.get("port"),
        "credential_name": credential_name,
        "password_ref": password_ref or credential_name,
        "password_stored_encrypted": password is not None,
        "replaced": had_it,
        "logins_at_new_address": login_addresses.at_new_addresses(
            served, _served(root), typed=[credential_name] if password is not None else []),
        "files_written": written,
        "next": [
            "dbabrain check-credentials",
            f"dbabrain common check-secret '{{\"refs\": [\"{password_ref or credential_name}\"]}}'",
        ],
    }


def _store_secret(root: Path, ref: str, value: str, key: str) -> str:
    """Add one secret to the encrypted store, without the value ever reaching the disk in clear.

    Read, add, write back. `encrypt-secret` exists for the bulk case - a whole
    `secrets/secret_text.json` - and this is the single-entry one, which is what registering a
    target needs. Doing it through the bulk path would mean writing that plaintext file first.
    """
    path = data_sources.secret_text_path(root)
    # Under the store's lock, as every other writer of it. This one was left
    # out: it read, added and wrote back with nothing between it and a console password change or a
    # rotation, and whichever wrote second kept only its own change.
    with FileLock(path):
        existing: dict[str, str] = {}
        if path.exists():
            try:
                existing = dict(_secret_text.load_secret_text_file(path, key=key))
            except Exception as exc:  # noqa: BLE001 - a wrong passphrase must say so, not overwrite.
                raise InstanceAdminError(
                    f"the existing secret store at {path.name} could not be opened with this "
                    f"passphrase ({exc}). Nothing was written - overwriting it would lose every "
                    "secret already in it.") from exc
        existing[ref] = value
        blob = _secret_text.encrypt_secret_text(existing, key)
        # The store's own writer: a store this creates is private, as every other way of making one.
        _secret_text.write_secret_file(path, json.dumps(blob, ensure_ascii=False, indent=2) + "\n")
    return str(path)
