"""Which ``db_instances.json`` fields each engine states - one table (2.2; rules R59).

The rule: *oracle_home is a field of the instance; the fields are required for each db type;
shared_config_objects.json is common, the standard, and designed so the automated tests catch it.*
Until then the reference's ``db_instance`` required six fields of every record and nothing of any
engine; what an engine needed was a short list in :mod:`dbabrain.lib.stated_facts` (a port, an Oracle
service, a PostgreSQL database) and, for the machine's own facts, whatever a restore entry restated in
its ``env`` - ``ORACLE_HOME``, ``ORACLE_SID``, ``PGDATA``, ``PG_BIN_DIR``, ``PGPORT`` - once per entry
onto one target. An ``imp`` onto Oracle on the host itself found ``sqlplus`` nowhere: nothing had asked
for the home it runs from.

So every field of the record says, for each engine, one of four terms (:data:`TERMS`). The table is
here, where ``instance-add`` and the restore plan read it, and in the reference
(``data/shared_config_objects.json``, ``db_instance``: ``required_by_key``, ``required_by_terms`` and
each field's ``required_by``), where ``check-objects`` holds every active record to it.
``tests/lib/test_each_instance_field_states_what_each_engine_needs.py`` holds the two to one table,
every field to every engine and every term to the four - a field added to one and not the other, or an
engine left out of a field, fails the suite.

Pure: no file, no import from ``dbabrain`` but ``lib``.
"""

from __future__ import annotations

import re
from typing import Any

#: The key whose value picks the column. ``postgres`` and an empty db_type are spellings of the two below.
KEY = "db_type"
DB_TYPES = ("sqlserver", "postgresql", "oracle", "mysql", "host")
_SPELLINGS = {"postgres": "postgresql", "": "host"}

REQUIRED = "required"
ON_HOST = "required_on_host"
OPTIONAL = "optional"
NOT_USED = "not_used"

#: Each term, in the words the reference prints.
TERMS = {
    REQUIRED: "stated on every active record of this engine - present, not null, not empty",
    ON_HOST: "stated when the engine runs on the host itself - the record names no container_name; "
             "an engine in a container leaves it out",
    OPTIONAL: "may be stated; nothing is refused without it",
    NOT_USED: "nothing reads it for this engine - stated, it is a violation, so a value nobody acts on "
              "never looks configured",
}

#: An inactive record runs nothing, and is held to the table when it is switched on (as R50).
SKIP_WHEN = {"field": "active", "equals": False}


def _every(term: str) -> dict[str, str]:
    return {db_type: term for db_type in DB_TYPES}


def _engines(term: str, *, host: str = NOT_USED) -> dict[str, str]:
    """``term`` for every engine, ``host`` for a machine with no database."""
    return {**{db_type: term for db_type in DB_TYPES if db_type != "host"}, "host": host}


def _only(**terms: str) -> dict[str, str]:
    """The engines named, each its term; every other one ``not_used``."""
    return {db_type: terms.get(db_type, NOT_USED) for db_type in DB_TYPES}


#: field -> {db_type: term}. Every field of the reference's db_instance, every engine of DB_TYPES.
TABLE: dict[str, dict[str, str]] = {
    # Who and where - every record.
    "server_id": _every(REQUIRED),
    "site": _every(REQUIRED),
    "environment": _every(REQUIRED),
    # The system or service the machine is part of: a label the SLA page groups by, read as it
    # is stated and never inferred, so no record is refused without it and none for stating it.
    "system": _every(OPTIONAL),
    "ip": _every(REQUIRED),
    "db_type": _every(REQUIRED),
    "active": _every(REQUIRED),
    # The machine - every record: what it runs, which dialect its shell speaks, who answers for it.
    "os": _every(REQUIRED),
    "platform": _every(REQUIRED),
    "owner": _every(REQUIRED),
    # A host is a machine dbabrain reaches for its OS: nothing else is done with it. An engine's record
    # reaches its host when it states one - its OS metrics are usually its host record's.
    "cmd_access": _engines(OPTIONAL, host=REQUIRED),
    # The machine's name as it reports it: SQL Server's @@SERVERNAME labels its rows; a host has no
    # other name.
    "server_name": {"sqlserver": REQUIRED, "postgresql": OPTIONAL, "oracle": OPTIONAL, "mysql": OPTIONAL,
                    "host": REQUIRED},
    # The engine.
    "port": _engines(REQUIRED),
    "major_version": _engines(REQUIRED),
    "default_credential_name": _engines(REQUIRED),
    # SQL Server: the instance (MSSQLSERVER for the default one). Oracle: the SID the instance runs as.
    "instance_name": {"sqlserver": REQUIRED, "postgresql": OPTIONAL, "oracle": REQUIRED, "mysql": OPTIONAL,
                      "host": OPTIONAL},
    "sid": _only(oracle=OPTIONAL),
    # Oracle connects by service; SQL Server and a host carry it as a label.
    "service_name": {"sqlserver": OPTIONAL, "postgresql": OPTIONAL, "oracle": REQUIRED, "mysql": OPTIONAL,
                     "host": OPTIONAL},
    # PostgreSQL and MySQL connect to a named database.
    "database_name": {"sqlserver": OPTIONAL, "postgresql": REQUIRED, "oracle": OPTIONAL, "mysql": REQUIRED,
                      "host": NOT_USED},
    "database_names": _every(OPTIONAL),
    # The engine's own folders on the machine: an SSH command reads no profile, so the home whose sqlplus,
    # rman and imp run - and PostgreSQL's binaries - are the instance's word, never looked for.
    "oracle_home": _only(oracle=ON_HOST),
    "pg_bin_dir": _only(postgresql=ON_HOST),
    "pg_data_dir": _only(postgresql=REQUIRED),
    "container_name": _engines(OPTIONAL),
    "sql_access": _engines(OPTIONAL),
    "sqlserver_driver": _only(sqlserver=OPTIONAL),
    "sqlserver_tls_verify": _only(sqlserver=OPTIONAL),
    "sqlserver_encrypt": _only(sqlserver=OPTIONAL),
    # What runs against it, and how a person reads it.
    "metrics": _every(OPTIONAL),
    "report_policy": _every(OPTIONAL),
    "reports": _every(OPTIONAL),
    "status_os": _every(OPTIONAL),
    "status_db": _every(OPTIONAL),
    "status_connect": _every(OPTIONAL),
    "target_id": _every(OPTIONAL),
    "sort_order": _every(OPTIONAL),
    "db_instance_name": _every(OPTIONAL),
    "note": _every(OPTIONAL),
}

#: An older spelling the readers still take, counted as the field it stands for.
LEGACY = {"db_name": "database_name", "database": "database_name", "credential_name": "default_credential_name",
          "sqlserver_major_version": "major_version", "env": "environment", "enabled": "active", "ord": "sort_order"}


def engine(record: dict[str, Any]) -> str:
    """The record's column of :data:`TABLE` - ``""`` for a db_type the table does not know."""
    raw = str(record.get(KEY) or "").strip().lower()
    db_type = _SPELLINGS.get(raw, raw)
    return db_type if db_type in DB_TYPES else ""


def stated(value: Any) -> bool:
    """A value is stated when it is there and says something: ``false`` and ``0`` do, null, ``""``,
    ``[]`` and ``{}`` do not."""
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return bool(value)
    return True


def value_of(record: dict[str, Any], field: str) -> Any:
    """``field`` as the readers take it: the standard name, else an older spelling of it."""
    if field in record:
        return record[field]
    for old, new in LEGACY.items():
        if new == field and old in record:
            return record[old]
    return None


def on_host(record: dict[str, Any]) -> bool:
    """The engine runs on the machine itself: the record names no container."""
    return not stated(record.get("container_name"))


def skipped(record: dict[str, Any]) -> bool:
    """An inactive record is not held to the table (:data:`SKIP_WHEN`)."""
    return value_of(record, SKIP_WHEN["field"]) is SKIP_WHEN["equals"]


def term(field: str, record: dict[str, Any]) -> str:
    """What ``field`` is for this record's engine; ``""`` when the field or the engine is not in the table."""
    column = engine(record)
    return TABLE.get(field, {}).get(column, "") if column else ""


def gaps(record: dict[str, Any], *, leave_out: tuple[str, ...] = ()) -> list[dict[str, str]]:
    """Every way ``record`` leaves the table: ``missing`` a field its engine requires, ``value`` a field
    its engine does not use. ``leave_out`` names fields another command writes (``instance-add`` leaves
    ``cmd_access`` to ``remote-credential-add``). An inactive record and an unknown db_type have none here
    - the db_type's own check names the second."""
    column = engine(record)
    if not column or skipped(record):
        return []
    found: list[dict[str, str]] = []
    for field, terms in TABLE.items():
        if field in leave_out:
            continue
        wanted = terms[column]
        value = value_of(record, field)
        if wanted == REQUIRED or (wanted == ON_HOST and on_host(record)):
            if not stated(value):
                where = " on the host itself (no container_name)" if wanted == ON_HOST else ""
                found.append({"kind": "missing", "field": field,
                              "detail": f"a {column} record states {field}{where} - {TERMS[wanted]}"})
        elif wanted == NOT_USED and stated(value):
            found.append({"kind": "value", "field": field,
                          "detail": f"{field} is not used by a {column} record - {TERMS[NOT_USED]}"})
    return found


def sentence(server_id: str, found: list[dict[str, str]]) -> str:
    """One line naming every gap of one record."""
    missing = [item["field"] for item in found if item["kind"] == "missing"]
    unused = [item["field"] for item in found if item["kind"] == "value"]
    parts = []
    if missing:
        parts.append(f"states no {', '.join(missing)}")
    if unused:
        parts.append(f"states {', '.join(unused)}, which its engine does not use")
    return f"{server_id}: " + "; ".join(parts) + " (db_instance.required_by, rules R59)."


#: A restore entry's env key that restated its target machine's own fact, and the instance field that holds it
#: since 2.2. A restore reads the target instance; an entry still stating one is refused in its run, and
#: ``upgrade-config`` (step ``instance-facts``) moves it onto the instance.
ENTRY_ENV_FACTS = {"ORACLE_HOME": "oracle_home", "ORACLE_SID": "instance_name", "PGDATA": "pg_data_dir",
                   "PG_BIN_DIR": "pg_bin_dir", "PGPORT": "port"}


#: What a server may be called. ``list-targets`` answers these names as the node's own words, unmarked, and every
#: conversation starts there: a whole sentence taken for a ``server_id`` was read as one of them (2.9).
_SERVER_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
NAMES_HELD = ("instance_name", "server_name", "service_name")
#: ``ip`` holds an address or a host's name, and the listing answers it beside them.
_ADDRESS = re.compile(r"[A-Za-z0-9.:_%-]{1,253}")
_NAME_MOST = 128
_NOT_IN_A_NAME = frozenset("<>\"'`")


def misnamed(record: dict[str, Any]) -> list[tuple[str, str]]:
    """``(field, what it may be)`` of each name in ``record`` that is no name. Asked where a record is written and by
    ``check-objects``; a reader does not refuse for it, or a node would lose the server at an upgrade."""
    found = []
    if not _SERVER_ID.fullmatch(str(record.get("server_id") or "")):
        found.append(("server_id", "letters, digits, '.', '_' and '-', at most 64"))
    if str(record.get("ip") or "") and not _ADDRESS.fullmatch(str(record["ip"])):
        found.append(("ip", "an address or a host's name: letters, digits, '.', ':', '_', '-' and '%', at most 253"))
    for name in NAMES_HELD:
        value = str(record.get(name) or "")
        if len(value) > _NAME_MOST or (value and not value.isprintable()) or _NOT_IN_A_NAME & set(value):
            found.append((name, f"one line of at most {_NAME_MOST} characters, with no quote, backtick, '<' or '>'"))
    return found


def entry_env_facts(entry: dict[str, Any]) -> list[str]:
    """The env keys of one restore entry that restate its target machine's facts (:data:`ENTRY_ENV_FACTS`)."""
    env = entry.get("env") if isinstance(entry.get("env"), dict) else {}
    return [name for name in ENTRY_ENV_FACTS if name in env]


def oracle_sid(record: dict[str, Any]) -> str:
    """The SID an Oracle instance runs as: ``sid`` when it differs from ``instance_name``, else ``instance_name``."""
    return str(record.get("sid") or record.get("instance_name") or "").strip()


def move_entry_facts(restores: dict[str, Any], instances: dict[str, Any]) -> tuple[list[dict], list[dict]]:
    """Every restore entry's :data:`ENTRY_ENV_FACTS` moved onto its target instance, in place: a value the
    instance does not state is written there, one it states alike is only taken off the entry, one that differs
    is a conflict and nothing of that entry moves. ``(changes, conflicts)``, each ``{where, field, ...}``."""
    block = restores.get("backup_restore", restores) if isinstance(restores, dict) else {}
    records = {str(item.get("server_id")): item for item in (instances.get("db_instances") or [])
               if isinstance(item, dict)}
    changes: list[dict] = []
    conflicts: list[dict] = []
    for entry in (block or {}).get("restores") or []:
        if not isinstance(entry, dict) or not entry_env_facts(entry):
            continue
        where = f"restores[{entry.get('restore_id')}]"
        target_id = str(entry.get("target_server_id") or entry.get("server_id") or "")
        target = records.get(target_id)
        if target is None:
            conflicts.append({"where": where, "field": "target_server_id",
                              "detail": f"{target_id!r} is not in db_instances.json - nothing to move the env onto"})
            continue
        env = entry["env"]
        planned: list[tuple[str, str, Any]] = []
        clash = []
        for key in entry_env_facts(entry):
            field = ENTRY_ENV_FACTS[key]
            value = env[key]
            if key == "ORACLE_SID":
                have = oracle_sid(target)
                field = "instance_name" if not have else "sid"
                if have and have.lower() == str(value).strip().lower():
                    planned.append((key, "", None))
                    continue
                if have:
                    clash.append((key, have, value))
                    continue
            elif key == "PGPORT":
                have = target.get("port")
                if str(have or "").strip() == str(value).strip():
                    planned.append((key, "", None))
                else:
                    clash.append((key, have, value))
                continue
            else:
                have = target.get(field)
                if stated(have) and str(have).strip() != str(value).strip():
                    clash.append((key, have, value))
                    continue
                if stated(have):
                    planned.append((key, "", None))
                    continue
            planned.append((key, field, value))
        if clash:
            conflicts.extend({"where": where, "field": f"env.{key}",
                              "detail": f"the entry says {value!r}, its target {target_id} says {have!r}"}
                             for key, have, value in clash)
            continue
        for key, field, value in planned:
            if field:
                target[field] = value
            del env[key]
            changes.append({"where": where, "field": f"env.{key}",
                            "moved_to": f"db_instances.json:{target_id}.{field}" if field else "",
                            "detail": "moved onto the target instance" if field else "the target already states it"})
    return changes, conflicts


__all__ = ["DB_TYPES", "ENTRY_ENV_FACTS", "entry_env_facts", "move_entry_facts", "oracle_sid", "KEY", "LEGACY", "NOT_USED", "ON_HOST", "OPTIONAL", "REQUIRED", "SKIP_WHEN", "TABLE",
           "TERMS", "engine", "gaps", "on_host", "sentence", "skipped", "stated", "term", "value_of"]
