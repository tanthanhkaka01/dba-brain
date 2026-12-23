"""An instance's logins, roles and grants as SQL - PostgreSQL, Oracle and MySQL (ORD 516, E6).

``sqlserver-export-instance`` / ``-replay-instance`` / ``-verify-instance`` carry SQL Server's server level
(:mod:`dbabrain.common.sqlserver_instance`), because SQL Server's backups are per database and leave it
behind. PostgreSQL's and Oracle's physical backups carry their roles and users already, so a restore never
needed this; a *logical* copy does - a schema copied to another instance (``copy-schema``), a database moved by
dump, a lab built from scratch - and so does the question "is this instance's set of logins the one it had".
Those three commands hand a request for one of these engines here; the answer is the same report, the bundle the
same layout (``manifest.json`` + ``server/<artifact>.sql``, statements between ``GO`` lines, as SQL Server's).

**What travels, per engine** - each login with its password *hash*, never the password, so it logs in as before:

* PostgreSQL: ``roles`` (attributes, the SCRAM / MD5 verifier from ``pg_authid`` - superuser only; without it
  the roles travel with no password and the report says so), ``memberships`` (``pg_auth_members``),
  ``role_settings`` (``ALTER ROLE ... SET``). Object grants live inside each database and travel with it.
* Oracle: ``roles``, ``users`` (``DBMS_METADATA.GET_DDL``; its ``IDENTIFIED BY VALUES`` only for a login that
  may read ``SYS.USER$`` - SYS; for any other, as ``system`` on the 23ai lab, GET_DDL gives no password clause,
  and the user is created ``NO AUTHENTICATION`` - it exists, owns, is granted, and logs in once a DBA sets its
  password, which the report says for each),
  ``role_grants``, ``system_grants``, then after the databases ``object_grants`` and ``user_quotas``. Only
  accounts the database does not maintain itself (``oracle_maintained = 'N'``).
* MySQL: ``users`` (``SHOW CREATE USER`` with the hash printed as hex, ``CREATE USER IF NOT EXISTS``), then
  after the databases ``grants`` (``SHOW GRANTS`` - a table grant needs its table) and ``default_roles``.

**A login already on the target is left as it is** - not re-created, and none of the bundle's grants,
memberships or settings for it applied: the lesson of SQL Server's drill of 2026-12-02 (1.497), where the
bundle's role memberships landed on the target's own logins. Each statement names the login it is about (a
``-- principal:`` line) so the replay can tell. *Which* logins were the target's own is read once, at the first
replay onto it, and kept in the bundle (``replay_state.json``, per target): the grants of the post-database
phase come in a later call, when the logins the pre-database phase created are there too - read again then,
they looked like the target's own and every grant of theirs was left out (the MySQL lab, 2026-12-08).
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from dbabrain.common import host_ops, sql_run
from dbabrain.common.evidence import FAIL, OK, SKIP, WARN, GateReport
from dbabrain.lib import errors, sealed_tree
from dbabrain.lib.instance_bundle import (
    MANIFEST_NAME, POST_DATABASE, PRE_DATABASE, SERVER_DIR, bundle_folder, one_line, secret_prefix)
from dbabrain.lib.json_io import load_json_file
from dbabrain.lib.paths import TOOL_ROOT
from dbabrain.lib.sql_access import normalize_db_type
from dbabrain.lib.sql_text import sql_literal

__all__ = ["ENGINES", "InstancePrincipalsError", "export_principals", "replay_principals", "verify_principals"]

#: Each engine's artifacts in the order they replay, with their phase: a login before what is granted to it,
#: and what names an object (a table grant, a role's setting in one database) after the databases exist.
ENGINES: dict[str, tuple[tuple[str, str], ...]] = {
    "postgresql": (("roles", PRE_DATABASE), ("memberships", PRE_DATABASE), ("role_settings", POST_DATABASE)),
    "oracle": (("roles", PRE_DATABASE), ("users", PRE_DATABASE), ("role_grants", PRE_DATABASE),
               ("system_grants", PRE_DATABASE), ("object_grants", POST_DATABASE), ("user_quotas", POST_DATABASE)),
    "mysql": (("users", PRE_DATABASE), ("grants", POST_DATABASE), ("default_roles", POST_DATABASE)),
}
_PRINCIPAL = "-- principal: "
_GO = re.compile(r"(?m)^GO[ \t]*$")
#: MySQL's own accounts, which every server has and no bundle should carry.
_MYSQL_SYSTEM_USERS = ("mysql.sys", "mysql.session", "mysql.infoschema")
#: PostgreSQL settings whose value is a list of identifiers, written as they are - one quoted string would
#: make the whole list one element (pg_dumpall's GUC_LIST_QUOTE).
_PG_LIST_SETTINGS = {"search_path", "temp_tablespaces", "session_preload_libraries", "shared_preload_libraries",
                     "local_preload_libraries"}


class InstancePrincipalsError(errors.OperationFailed):
    """A request this module refuses: wrong engine, no bundle, unusable request."""


def engine_of(request: dict[str, Any]) -> str:
    return normalize_db_type(str((request.get("connection") or {}).get("db_type") or "sqlserver"))


def _ident(value: Any) -> str:
    return '"' + str(value).replace('"', '""') + '"'


def _mysql_account(user: Any, host: Any) -> str:
    return sql_literal(user, "mysql") + "@" + sql_literal(host, "mysql")


def _connect(request: dict[str, Any]):
    try:
        resolved = sql_run.resolve_stated_connection(request, what="this instance-metadata command")
    except sql_run.SqlRunError as exc:
        raise InstancePrincipalsError(str(exc)) from exc
    timeout = max(1, int(request.get("timeout_seconds") or 60))
    return sql_run.connect_target(resolved, timeout_seconds=timeout, autocommit=True), resolved


def _rows(cursor, sql: str, engine: str) -> list[dict[str, Any]]:
    return [{str(k).lower(): v for k, v in row.items()} for row in sql_run.query_rows(cursor, sql, db_type=engine)]


def _text(value: Any) -> str:
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", "replace")
    return "" if value is None else str(value)


def _version(cursor, engine: str) -> str:
    sql = {"postgresql": "SELECT current_setting('server_version') AS v",
           "oracle": "SELECT version_full AS v FROM product_component_version WHERE product LIKE 'Oracle%' "
                     "FETCH FIRST 1 ROWS ONLY",
           "mysql": "SELECT VERSION() AS v"}[engine]
    try:
        rows = _rows(cursor, sql, engine)
    except Exception:  # noqa: BLE001 - before 18c there is no version_full
        rows = _rows(cursor, "SELECT version AS v FROM product_component_version WHERE product LIKE 'Oracle%' "
                             "AND ROWNUM = 1", engine) if engine == "oracle" else []
    return _text(rows[0]["v"]) if rows else ""


def major_version(version: str) -> int:
    match = re.match(r"\s*(\d+)", version or "")
    return int(match.group(1)) if match else 0


# --------------------------------------------------------------------------- #
# export: each artifact a list of (principal, statement)
# --------------------------------------------------------------------------- #
def _pg_roles(cursor, notes: list[str]) -> list[tuple[str, str]]:
    base = ("SELECT r.rolname, r.rolsuper, r.rolinherit, r.rolcreaterole, r.rolcreatedb, r.rolcanlogin, "
            "r.rolreplication, r.rolbypassrls, r.rolconnlimit, r.rolvaliduntil::text AS valid_until, {pw} AS pw "
            "FROM pg_roles r {join} WHERE r.rolname !~ '^pg_' ORDER BY r.rolname")
    try:
        rows = _rows(cursor, base.format(pw="a.rolpassword", join="LEFT JOIN pg_authid a ON a.oid = r.oid"),
                     "postgresql")
    except Exception as exc:  # noqa: BLE001 - pg_authid is a superuser's
        notes.append(f"roles travel without passwords: pg_authid could not be read ({str(exc)[:160]})")
        rows = _rows(cursor, base.format(pw="NULL", join=""), "postgresql")
    out = []
    for row in rows:
        flag = {"rolsuper": "SUPERUSER", "rolinherit": "INHERIT", "rolcreaterole": "CREATEROLE",
                "rolcreatedb": "CREATEDB", "rolcanlogin": "LOGIN", "rolreplication": "REPLICATION",
                "rolbypassrls": "BYPASSRLS"}
        words = [word if row.get(col) else "NO" + word for col, word in flag.items()]
        if int(row.get("rolconnlimit") if row.get("rolconnlimit") is not None else -1) != -1:
            words.append(f"CONNECTION LIMIT {int(row['rolconnlimit'])}")
        if row.get("valid_until"):
            words.append(f"VALID UNTIL {sql_literal(row['valid_until'], 'postgresql')}")
        if row.get("pw"):
            words.append(f"PASSWORD {sql_literal(_text(row['pw']), 'postgresql')}")
        out.append((row["rolname"], f"CREATE ROLE {_ident(row['rolname'])} WITH {' '.join(words)}"))
    return out


def _pg_memberships(cursor, notes: list[str]) -> list[tuple[str, str]]:
    rows = _rows(cursor, "SELECT r.rolname AS role, m.rolname AS member, am.admin_option FROM pg_auth_members am "
                         "JOIN pg_roles r ON r.oid = am.roleid JOIN pg_roles m ON m.oid = am.member "
                         "WHERE m.rolname !~ '^pg_' ORDER BY m.rolname, r.rolname", "postgresql")
    return [(row["member"], f"GRANT {_ident(row['role'])} TO {_ident(row['member'])}"
             + (" WITH ADMIN OPTION" if row.get("admin_option") else "")) for row in rows]


def _pg_role_settings(cursor, notes: list[str]) -> list[tuple[str, str]]:
    rows = _rows(cursor, "SELECT r.rolname, d.datname, s.setconfig FROM pg_db_role_setting s "
                         "LEFT JOIN pg_roles r ON r.oid = s.setrole LEFT JOIN pg_database d ON d.oid = s.setdatabase "
                         "WHERE s.setrole <> 0 ORDER BY 1, 2", "postgresql")
    out = []
    for row in rows:
        config = row.get("setconfig") or []
        if isinstance(config, str):
            config = [item for item in config.strip("{}").split(",") if item]
        for item in config:
            name, _eq, value = str(item).strip('"').partition("=")
            shown = value if name in _PG_LIST_SETTINGS else sql_literal(value, "postgresql")
            where = f" IN DATABASE {_ident(row['datname'])}" if row.get("datname") else ""
            out.append((row["rolname"], f"ALTER ROLE {_ident(row['rolname'])}{where} SET {name} = {shown}"))
    return out


_ORA_ACCOUNTS = ("SELECT username AS name FROM dba_users WHERE oracle_maintained = 'N' UNION "
                 "SELECT role FROM dba_roles WHERE oracle_maintained = 'N'")


def _ora_roles(cursor, notes: list[str]) -> list[tuple[str, str]]:
    rows = _rows(cursor, "SELECT role FROM dba_roles WHERE oracle_maintained = 'N' ORDER BY role", "oracle")
    return [(row["role"], f"CREATE ROLE {_ident(row['role'])}") for row in rows]


def _ora_users(cursor, notes: list[str]) -> list[tuple[str, str]]:
    users = _rows(cursor, "SELECT username FROM dba_users WHERE oracle_maintained = 'N' ORDER BY username", "oracle")
    out = []
    for row in users:
        name = row["username"]
        ddl = _rows(cursor, "SELECT DBMS_LOB.SUBSTR(DBMS_METADATA.GET_DDL('USER', " + sql_literal(name, "oracle")
                    + "), 4000, 1) AS ddl FROM dual", "oracle")
        text = _text(ddl[0]["ddl"] if ddl else "").strip().rstrip(";").strip()
        if text:
            if "IDENTIFIED" not in text.upper() and "NO AUTHENTICATION" not in text.upper():
                notes.append(f"user {name} travels without its password: GET_DDL gave no verifier (only SYS reads "
                             "them); it is created NO AUTHENTICATION and logs in once a DBA sets its password")
                text = re.sub(r'^(CREATE USER "(?:[^"]|"")+")', r"\1 NO AUTHENTICATION", text, count=1)
            out.append((name, text))
    return out


def _ora_role_grants(cursor, notes: list[str]) -> list[tuple[str, str]]:
    rows = _rows(cursor, f"SELECT grantee, granted_role, admin_option FROM dba_role_privs WHERE grantee IN "
                         f"({_ORA_ACCOUNTS}) ORDER BY grantee, granted_role", "oracle")
    return [(row["grantee"], f"GRANT {_ident(row['granted_role'])} TO {_ident(row['grantee'])}"
             + (" WITH ADMIN OPTION" if row.get("admin_option") == "YES" else "")) for row in rows]


def _ora_system_grants(cursor, notes: list[str]) -> list[tuple[str, str]]:
    rows = _rows(cursor, f"SELECT grantee, privilege, admin_option FROM dba_sys_privs WHERE grantee IN "
                         f"({_ORA_ACCOUNTS}) ORDER BY grantee, privilege", "oracle")
    return [(row["grantee"], f"GRANT {row['privilege']} TO {_ident(row['grantee'])}"
             + (" WITH ADMIN OPTION" if row.get("admin_option") == "YES" else "")) for row in rows]


def _ora_object_grants(cursor, notes: list[str]) -> list[tuple[str, str]]:
    rows = _rows(cursor, f"SELECT grantee, owner, table_name, privilege, grantable, type FROM dba_tab_privs "
                         f"WHERE grantee IN ({_ORA_ACCOUNTS}) ORDER BY grantee, owner, table_name, privilege",
                 "oracle")
    out = []
    for row in rows:
        target = (f"DIRECTORY {_ident(row['table_name'])}" if row.get("type") == "DIRECTORY"
                  else f"{_ident(row['owner'])}.{_ident(row['table_name'])}")
        out.append((row["grantee"], f"GRANT {row['privilege']} ON {target} TO {_ident(row['grantee'])}"
                    + (" WITH GRANT OPTION" if row.get("grantable") == "YES" else "")))
    return out


def _ora_user_quotas(cursor, notes: list[str]) -> list[tuple[str, str]]:
    rows = _rows(cursor, "SELECT username, tablespace_name, max_bytes FROM dba_ts_quotas WHERE username IN "
                         "(SELECT username FROM dba_users WHERE oracle_maintained = 'N') ORDER BY 1, 2", "oracle")
    return [(row["username"], f"ALTER USER {_ident(row['username'])} QUOTA "
             + ("UNLIMITED" if int(row.get("max_bytes") or 0) < 0 else str(int(row["max_bytes"])))
             + f" ON {_ident(row['tablespace_name'])}") for row in rows]


def _my_accounts(cursor) -> list[dict[str, Any]]:
    excluded = ", ".join(sql_literal(name, "mysql") for name in _MYSQL_SYSTEM_USERS)
    return _rows(cursor, f"SELECT user, host FROM mysql.user WHERE user NOT IN ({excluded}) ORDER BY user, host",
                 "mysql")


_MY_DEFAULT_ROLE = re.compile(r" DEFAULT ROLE .+? (?=REQUIRE )")


def _my_users(cursor, notes: list[str]) -> list[tuple[str, str]]:
    try:
        cursor.execute("SET SESSION print_identified_with_as_hex = ON")
    except Exception:  # noqa: BLE001 - before 8.0.17: the hash is printed as it is
        notes.append("print_identified_with_as_hex is not on this server: a binary hash may not travel intact")
    out = []
    for row in _my_accounts(cursor):
        account = _mysql_account(_text(row["user"]), _text(row["host"]))
        shown = _rows(cursor, f"SHOW CREATE USER {account}", "mysql")
        text = _text(next(iter(shown[0].values()), "")) if shown else ""
        if text.startswith("CREATE USER "):
            # The default role is set after the grants (default_roles): a role named here may not exist yet.
            text = "CREATE USER IF NOT EXISTS " + _MY_DEFAULT_ROLE.sub(" ", text[len("CREATE USER "):])
            out.append((account, text))
    return out


def _my_grants(cursor, notes: list[str]) -> list[tuple[str, str]]:
    out = []
    for row in _my_accounts(cursor):
        account = _mysql_account(_text(row["user"]), _text(row["host"]))
        for grant in _rows(cursor, f"SHOW GRANTS FOR {account}", "mysql"):
            text = _text(next(iter(grant.values()), ""))
            if text and not text.startswith("GRANT USAGE ON *.* TO"):
                out.append((account, text))
    return out


def _my_default_roles(cursor, notes: list[str]) -> list[tuple[str, str]]:
    rows = _rows(cursor, "SELECT user, host, default_role_user, default_role_host FROM mysql.default_roles "
                         "ORDER BY user, host", "mysql")
    grouped: dict[str, list[str]] = {}
    for row in rows:
        account = _mysql_account(_text(row["user"]), _text(row["host"]))
        grouped.setdefault(account, []).append(_mysql_account(_text(row["default_role_user"]),
                                                              _text(row["default_role_host"])))
    return [(account, f"ALTER USER {account} DEFAULT ROLE {', '.join(roles)}") for account, roles in grouped.items()]


_EXPORTERS: dict[tuple[str, str], Callable[[Any, list[str]], list[tuple[str, str]]]] = {
    ("postgresql", "roles"): _pg_roles, ("postgresql", "memberships"): _pg_memberships,
    ("postgresql", "role_settings"): _pg_role_settings,
    ("oracle", "roles"): _ora_roles, ("oracle", "users"): _ora_users, ("oracle", "role_grants"): _ora_role_grants,
    ("oracle", "system_grants"): _ora_system_grants, ("oracle", "object_grants"): _ora_object_grants,
    ("oracle", "user_quotas"): _ora_user_quotas,
    ("mysql", "users"): _my_users, ("mysql", "grants"): _my_grants, ("mysql", "default_roles"): _my_default_roles,
}

#: The logins a target already has, in the form the statements name them.
_PRINCIPALS_SQL = {
    "postgresql": "SELECT rolname AS name FROM pg_roles",
    "oracle": "SELECT username AS name FROM dba_users UNION SELECT role FROM dba_roles",
    "mysql": "SELECT CONCAT('''', REPLACE(user, '''', ''''''), '''@''', REPLACE(host, '''', ''''''), '''') AS name "
             "FROM mysql.user",
}
#: The artifacts that create a login - a statement there about a login already on the target is the target's own.
_CREATES = {"postgresql": ("roles",), "oracle": ("roles", "users"), "mysql": ("users",)}


def render(artifact: str, engine: str, source: str, statements: list[tuple[str, str]]) -> str:
    lines = [f"-- dbabrain instance metadata: {engine} {artifact}, from {one_line(source)}",
             f"-- {len(statements)} statement(s), each after the login it is about and before a GO line.", ""]
    for principal, statement in statements:
        lines += [_PRINCIPAL + principal, statement, "GO", ""]
    return "\n".join(lines)


def parse(text: str) -> list[tuple[str, str]]:
    """``render``'s statements back: (the login it is about, the statement)."""
    out = []
    for block in _GO.split(text):
        principal, body = "", []
        for line in block.splitlines():
            if line.startswith(_PRINCIPAL):
                principal = line[len(_PRINCIPAL):].strip()
            elif not line.startswith("--"):
                body.append(line)
        statement = "\n".join(body).strip()
        if statement:
            out.append((principal, statement))
    return out


def _wanted(request: dict[str, Any], engine: str) -> list[str]:
    every = [name for name, _phase in ENGINES[engine]]
    wanted = [str(item) for item in (request.get("include") or [])]
    unknown = sorted(set(wanted) - set(every))
    if unknown:
        raise InstancePrincipalsError(f"Unknown artifact(s) for {engine}: {', '.join(unknown)}. "
                                      f"Known: {', '.join(every)}.")
    return [name for name in every if not wanted or name in wanted]


def export_principals(request: dict[str, Any], *, echo: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Read one instance's logins, roles and grants and write them as a bundle. Changes nothing on the instance."""
    engine = engine_of(request)
    if engine not in ENGINES:
        raise InstancePrincipalsError(f"instance metadata reads SQL Server, PostgreSQL, Oracle and MySQL; this "
                                      f"target is {engine or 'of no known engine'}.")
    names = _wanted(request, engine)
    report = GateReport("sqlserver-export-instance", target=str(request.get("target") or ""), echo=echo)
    connection, resolved = _connect(request)
    try:
        cursor = connection.cursor()
        version = _version(cursor, engine)
        source = str(resolved.get("server_id") or request.get("target") or resolved.get("host") or engine)
        info = {"engine": engine, "version": version, "server_id": resolved.get("server_id") or ""}
        report.note("source", info)
        report.add("instance.identity", OK, f"{engine} {version}", blocking=False, data=info)
        prefix = secret_prefix(request, resolved, engine)
        out_root = bundle_folder(request, resolved, prefix, root=TOOL_ROOT)
        server_root = out_root / SERVER_DIR
        server_root.mkdir(parents=True, exist_ok=True)
        written: dict[str, str] = {}
        failed: dict[str, str] = {}
        principals: set[str] = set()
        notes: list[str] = []
        for name in names:
            try:
                statements = _EXPORTERS[(engine, name)](cursor, notes)
            except Exception as exc:  # noqa: BLE001 - one artifact refused by a missing grant is said, not fatal
                failed[name] = str(exc).strip()[:500]
                report.add(f"export.{name}", WARN, f"NOT exported: {str(exc).strip()[:300]}", blocking=False)
                continue
            if name in _CREATES[engine]:
                principals.update(principal for principal, _statement in statements)
            path = server_root / f"{name}.sql"
            path.write_text(render(name, engine, source, statements), encoding="utf-8")
            written[name] = str(path)
            report.add(f"export.{name}", OK, f"{path.name} ({len(statements)} statement(s))", blocking=False)
        for note in notes:
            report.add("export.note", WARN, note, blocking=False)
        manifest = {
            "schema_version": 1, "engine": engine,
            "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "source": info, "source_server_id": resolved.get("server_id"),
            "artifacts": sorted(written), "artifacts_failed": dict(sorted(failed.items())),
            "phases": {name: phase for name, phase in ENGINES[engine]},
            "principals": sorted(principals), "notes": notes, "secret_refs": [],
        }
        (out_root / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                                              encoding="utf-8")
        sealed_tree.reseal_folder(out_root)
        report.note("bundle_dir", str(out_root))
        report.note("manifest", manifest)
    finally:
        connection.close()
    return host_ops._finish(report, request, [])  # noqa: SLF001


def _read_bundle(request: dict[str, Any], engine: str) -> tuple[Path, dict[str, Any]]:
    root = Path(str(request.get("bundle_dir") or ""))
    path = root / MANIFEST_NAME
    if not path.exists():
        raise InstancePrincipalsError(f"{path} not found; {root} is not an instance bundle. Run "
                                      "sqlserver-export-instance first.")
    manifest = load_json_file(path)
    if str(manifest.get("engine") or "sqlserver") != engine:
        raise InstancePrincipalsError(f"the bundle in {root} is {manifest.get('engine') or 'sqlserver'}'s and this "
                                      f"target is {engine}: logins, roles and grants do not cross engines.")
    return root, manifest


def _existing(cursor, engine: str) -> set[str]:
    return {_text(row["name"]) for row in _rows(cursor, _PRINCIPALS_SQL[engine], engine)}


_STATE = "replay_state.json"
_ORA_TABLESPACE = re.compile(r'\s*(?:DEFAULT|TEMPORARY) TABLESPACE "((?:[^"]|"")+)"')
_ORA_QUOTA_ON = re.compile(r' ON "((?:[^"]|"")+)"$')


def fit_to_tablespaces(name: str, statements: list[tuple[str, str]],
                       tablespaces: set[str]) -> tuple[list[tuple[str, str]], list[str]]:
    """An Oracle user's tablespaces as the target has them. A PDB made from the seed has no ``USERS`` (ORA-00959 on
    the 23ai lab, every user refused): a user whose tablespace is missing is created on the target's default, and a
    quota on a missing tablespace is left out - each said, never silent."""
    fitted, said = [], []
    for who, sql in statements:
        if name == "users":
            missing = [ts for ts in _ORA_TABLESPACE.findall(sql) if ts.replace('""', '"') not in tablespaces]
            if missing:
                sql = _ORA_TABLESPACE.sub(lambda m: "" if m.group(1).replace('""', '"') not in tablespaces
                                          else m.group(0), sql)
                said.append(f"{who}: tablespace {', '.join(missing)} not on the target - the target's default instead")
        elif name == "user_quotas":
            match = _ORA_QUOTA_ON.search(sql)
            if match and match.group(1).replace('""', '"') not in tablespaces:
                said.append(f"{who}: no quota on {match.group(1)} - not on the target")
                continue
        fitted.append((who, sql))
    return fitted, said


def _target_key(request: dict[str, Any]) -> str:
    """One target as its connection names it - a label alone could name two instances."""
    c = request.get("connection") or {}
    return (f"{c.get('host') or ''}:{c.get('port') or ''}/"
            f"{c.get('service_name') or c.get('database') or c.get('instance_name') or ''}").lower()


def _own_logins(root: Path, request: dict[str, Any], current: set[str], *, creates: bool, dry_run: bool,
                report: GateReport) -> set[str]:
    """The logins that were the target's own before this bundle touched it: recorded at the first replay that
    creates logins, read back by every later one."""
    path = root / _STATE
    state = load_json_file(path) if path.exists() else {}
    key = _target_key(request)
    if key in state:
        return {str(name) for name in state[key].get("existing_before") or []}
    if creates and not dry_run:
        state[key] = {"existing_before": sorted(current),
                      "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        sealed_tree.reseal_folder(root)
    elif not creates:
        report.add("replay.target_state", WARN,
                   "no earlier replay of this bundle onto this target is recorded: every login already here is "
                   "treated as the target's own, and nothing is granted to it", blocking=False)
    return set(current)


def replay_principals(request: dict[str, Any], *, echo: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Apply a bundle to a target of the same engine, in order; a login already there is left as it is."""
    engine = engine_of(request)
    if engine not in ENGINES:
        raise InstancePrincipalsError(f"instance metadata replays onto SQL Server, PostgreSQL, Oracle and MySQL; "
                                      f"this target is {engine or 'of no known engine'}.")
    root, manifest = _read_bundle(request, engine)
    phase = str(request.get("phase") or "all").strip().lower()
    if phase not in {PRE_DATABASE, POST_DATABASE, "all"}:
        raise InstancePrincipalsError(f"phase must be '{PRE_DATABASE}', '{POST_DATABASE}' or 'all'; got {phase!r}.")
    names = [name for name in _wanted(request, engine)
             if phase == "all" or dict(ENGINES[engine])[name] == phase]
    dry_run = bool(request.get("dry_run"))
    report = GateReport("sqlserver-replay-instance", target=str(request.get("target") or ""), echo=echo)
    report.note("bundle_dir", str(root))
    report.note("source", manifest.get("source"))
    report.note("phase", phase)
    report.note("dry_run", dry_run)
    connection, _resolved = _connect(request)
    try:
        cursor = connection.cursor()
        version = _version(cursor, engine)
        report.note("target_instance", {"engine": engine, "version": version})
        source_major = major_version(str((manifest.get("source") or {}).get("version") or ""))
        target_major = major_version(version)
        if target_major < source_major:
            report.add("version.direction", FAIL, f"target is {engine} {target_major}, the bundle came from "
                                                  f"{source_major}; replaying onto an older major version is refused")
            return host_ops._finish(report, request, [])  # noqa: SLF001
        report.add("version.direction", OK, f"bundle {source_major} -> target {target_major}", blocking=False)
        if not dry_run:
            from dbabrain.common import confirm

            if not confirm.require_confirmation(
                    report, request, operation=f"replay instance metadata ({phase})",
                    target=str(request.get("target") or ""),
                    effects=[f"apply {root / SERVER_DIR} to this {engine} instance",
                             "creates logins and roles and grants to them; logins already there are left alone"]):
                return host_ops._finish(report, request, [])  # noqa: SLF001
        current = _existing(cursor, engine)
        creates = any(name in _CREATES[engine] for name in names)
        own = _own_logins(root, request, current, creates=creates, dry_run=dry_run, report=report)
        tablespaces = ({_text(row["name"]) for row in _rows(cursor, "SELECT tablespace_name AS name FROM dba_tablespaces",
                                                              engine)} if engine == "oracle" else set())
        left: set[str] = set()
        results = []
        for name in names:
            path = root / SERVER_DIR / f"{name}.sql"
            if not path.exists():
                continue
            statements = parse(path.read_text(encoding="utf-8"))
            # A login is created only where it is missing; anything else lands only on a login that was not the
            # target's own - one an earlier phase of this bundle created gets its grants.
            skip = current if name in _CREATES[engine] else own
            mine = [(who, sql) for who, sql in statements if who not in skip]
            already = len(statements) - len(mine)
            left.update(who for who, _sql in statements if who in own)
            if engine == "oracle" and name in ("users", "user_quotas"):
                mine, said = fit_to_tablespaces(name, mine, tablespaces)
                if said:
                    report.add(f"replay.{name}.tablespaces", WARN, "; ".join(said)[:600], blocking=False,
                               data=said)
            if dry_run:
                results.append({"artifact": name, "status": SKIP, "reason": "dry run", "statements": len(mine)})
                report.add(f"replay.{name}", OK, f"would run {len(mine)} statement(s) from {path.name}"
                           + (f", {already} left for logins already there"
                              if already else ""), blocking=False)
                continue
            succeeded, problems = 0, []
            for who, sql in mine:
                try:
                    cursor.execute(sql)
                    succeeded += 1
                except Exception as exc:  # noqa: BLE001 - per statement, never silently dropped
                    problems.append(f"{str(exc)[:300]} | {sql.splitlines()[0][:120]}")
            outcome = {"artifact": name, "status": FAIL if problems else OK, "succeeded": succeeded,
                       "failed": len(problems), "errors": problems, "unsupported": []}
            results.append(outcome)
            report.add(f"replay.{name}", outcome["status"],
                       f"{succeeded} ok, {len(problems)} failed"
                       + (f", {already} left for logins already there"
                          if already else ""),
                       blocking=bool(problems), data=problems or None)
        if left:
            shown = sorted(left)
            report.add("replay.logins.existing", WARN,
                       f"{len(shown)} login(s) already on the target, left as they are - the bundle's create, "
                       f"grants and settings for them were not applied: {', '.join(shown[:8])}"
                       + (f" and {len(shown) - 8} more" if len(shown) > 8 else ""),
                       blocking=False, data={"logins": shown})
        report.note("results", results)
    finally:
        connection.close()
    return host_ops._finish(report, request, list(request.get("overrides") or []))  # noqa: SLF001


#: A MySQL object whose definer is no account any more fails when it runs (error 1449) - MySQL's orphan.
_MYSQL_ORPHAN_DEFINERS = """
SELECT kind, object_name, definer FROM (
  SELECT 'routine' AS kind, CONCAT(routine_schema, '.', routine_name) AS object_name, definer FROM information_schema.routines
  UNION ALL SELECT 'view', CONCAT(table_schema, '.', table_name), definer FROM information_schema.views
  UNION ALL SELECT 'trigger', CONCAT(trigger_schema, '.', trigger_name), definer FROM information_schema.triggers
  UNION ALL SELECT 'event', CONCAT(event_schema, '.', event_name), definer FROM information_schema.events) o
WHERE o.definer NOT IN (SELECT CONCAT(user, '@', host) FROM mysql.user)
  AND SUBSTRING_INDEX(o.definer, '@', 1) NOT IN ('mysql.sys', 'mysql.session', 'mysql.infoschema')
ORDER BY 1, 2"""


def verify_principals(request: dict[str, Any], *, echo: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Compare a live instance against a bundle: every login of the bundle there, and (MySQL) no orphaned definer."""
    engine = engine_of(request)
    if engine not in ENGINES:
        raise InstancePrincipalsError(f"instance metadata compares SQL Server, PostgreSQL, Oracle and MySQL; this "
                                      f"target is {engine or 'of no known engine'}.")
    root, manifest = _read_bundle(request, engine)
    report = GateReport("sqlserver-verify-instance", target=str(request.get("target") or ""), echo=echo)
    report.note("bundle_dir", str(root))
    report.note("source", manifest.get("source"))
    connection, _resolved = _connect(request)
    try:
        cursor = connection.cursor()
        report.note("target_instance", {"engine": engine, "version": _version(cursor, engine)})
        there = _existing(cursor, engine)
        wanted = [str(name) for name in manifest.get("principals") or []]
        missing = [name for name in wanted if name not in there]
        report.add("verify.logins", FAIL if missing else OK,
                   (f"{len(missing)} of the bundle's {len(wanted)} login(s) not on the target: "
                    f"{', '.join(missing[:8])}" + (f" and {len(missing) - 8} more" if len(missing) > 8 else ""))
                   if missing else f"all {len(wanted)} login(s) of the bundle are on the target",
                   blocking=bool(missing), data={"missing": missing} if missing else {"count": len(wanted)})
        if engine == "mysql":
            try:
                orphans = _rows(cursor, _MYSQL_ORPHAN_DEFINERS, "mysql")
            except Exception as exc:  # noqa: BLE001 - unknown, never "none"
                report.add("verify.orphaned_definers", WARN, f"could not be read: {str(exc)[:200]}", blocking=False)
            else:
                report.add("verify.orphaned_definers", FAIL if orphans else OK,
                           f"{len(orphans)} object(s) whose definer is no account here - each fails when it runs "
                           "(error 1449)" if orphans else "every routine, view, trigger and event has its definer",
                           blocking=bool(orphans), data=[{k: _text(v) for k, v in row.items()} for row in orphans]
                           or None)
    finally:
        connection.close()
    return host_ops._finish(report, request, [])  # noqa: SLF001
