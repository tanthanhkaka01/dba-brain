"""The TDE keystore an Oracle backup needs, placed on a restore target and opened.

A database with encrypted tablespaces, or a backup written in RMAN's *transparent* mode, is read back
only by an instance holding the source's master key - the Oracle counterpart of the certificate
:mod:`dbabrain.common.restorekey` imports for SQL Server. Without it a duplicate stops deep inside
with ORA-19913 ("unable to decrypt backup") or ORA-28365 ("wallet is not open"), naming neither the
keystore nor where it is. The scheduled drill's script (``oracle_rman_restore.sh``, its
``restore-key`` phase) copied a wallet folder into the target and nothing more; this is that phase
for ``run-restore`` ``key``, finished: the keystore lands where the instance looks for it, and is
opened, and the answer says whether the source's keys are there.

**Where the instance looks**: ``<WALLET_ROOT>/tde`` (``TDE_CONFIGURATION`` ``KEYSTORE_CONFIGURATION=FILE``),
the only place 23ai reads - ``ENCRYPTION_WALLET_LOCATION`` in ``sqlnet.ora`` is desupported. A target
with no ``WALLET_ROOT`` gets one (the request's ``wallet_root``, or ``$ORACLE_BASE/admin/$ORACLE_SID/wallet``)
in its spfile: the parameter is static, so it is in effect from the next start - the full step's own
``STARTUP NOMOUNT`` when it duplicates, or this step's when ``restart`` is true.

**Nothing of the target's own is replaced.** A keystore already in that folder with other contents
is the target's own, and its keys would be lost: the step refuses, and merging two keystores
(``ADMINISTER KEY MANAGEMENT MERGE KEYSTORE``) is left to a DBA. The same files again are nothing to do.

**An auto-login keystore survives the duplicate; a password one does not.** The full step restarts
the instance (``SHUTDOWN ABORT``, ``STARTUP NOMOUNT``) and a password keystore is closed after it.
``auto_login: true`` makes ``cwallet.sso`` from ``ewallet.p12`` on the target; without it, and without
a ``cwallet.sso`` sent, the answer says the keystore must be opened again after that restart.

The host block is the restore step's own (``runtime`` ``docker`` or ``linux``): the files are read on
that host and copied into the container with ``docker cp``; every statement runs ``/ as sysdba`` there.
"""

from __future__ import annotations

import shlex
from dataclasses import replace
from typing import Any

from dbabrain.common.hostcmd import DOCKER, LINUX, Host, parse_host, run
from dbabrain.common.restorestep.oracle import _sqlplus
from dbabrain.lib import errors

KEYSTORE_FILES = ("ewallet.p12", "cwallet.sso")
_MARK = "DBBK|"
_STATE_SQL = """SET HEADING OFF FEEDBACK OFF PAGESIZE 0 LINESIZE 2000 TRIMSPOOL ON TRIMOUT ON VERIFY OFF
WHENEVER SQLERROR CONTINUE
SELECT 'DBBK|status|'||status FROM v$instance;
SELECT 'DBBK|param|'||name||'|'||value FROM v$parameter
 WHERE name IN ('wallet_root', 'tde_configuration', 'enable_pluggable_database');
SELECT 'DBBK|spparam|'||name||'|'||value FROM v$spparameter
 WHERE name IN ('wallet_root', 'tde_configuration') AND isspecified = 'TRUE';
SELECT 'DBBK|wallet|'||con_id||'|'||status||'|'||wallet_type||'|'||wrl_parameter FROM v$encryption_wallet;
SELECT 'DBBK|key|'||con_id||'|'||key_id FROM v$encryption_keys;
EXIT;
"""


class OracleKeyError(errors.RequestError):
    """The keystore cannot be placed or opened."""


def read_state(output: str) -> dict[str, Any]:
    """The instance's keystore state from the markers :data:`_STATE_SQL` prints. Pure."""
    state: dict[str, Any] = {"status": "", "params": {}, "spfile": {}, "wallets": [], "key_ids": []}
    for raw in output.splitlines():
        line = raw.strip()
        if not line.startswith(_MARK):
            continue
        parts = line[len(_MARK):].split("|")
        kind = parts[0]
        if kind == "status" and len(parts) > 1:
            state["status"] = parts[1].strip()
        elif kind == "param" and len(parts) > 2:
            state["params"][parts[1]] = "|".join(parts[2:]).strip()
        elif kind == "spparam" and len(parts) > 2:
            state["spfile"][parts[1]] = "|".join(parts[2:]).strip()
        elif kind == "wallet" and len(parts) > 4:
            state["wallets"].append({"con_id": int(parts[1] or 0), "status": parts[2].strip(),
                                     "wallet_type": parts[3].strip(), "location": "|".join(parts[4:]).strip()})
        elif kind == "key" and len(parts) > 2 and parts[2].strip():
            state["key_ids"].append(parts[2].strip())
    return state


def _root_wallet(state: dict[str, Any]) -> dict[str, Any]:
    """The keystore of the root (CDB) or of the one database: the one RMAN reads with."""
    wallets = state.get("wallets") or []
    for wallet in wallets:
        if wallet["con_id"] in (0, 1):
            return wallet
    return wallets[0] if wallets else {}


def verdict(status: str, key_ids: list[str]) -> bool:
    """Whether the source's keys are usable here: the keystore open and keys in it. ``OPEN_NO_MASTER_KEY`` is the
    normal state before the restore (the lab, 2026-12-08: all five of the source's keys read, the target's own
    database with no key yet) - judged by it alone, every correct placement read as a failure."""
    return status in ("OPEN", "OPEN_NO_MASTER_KEY") and bool(key_ids)


def _quoted(value: str, quote: str, what: str) -> str:
    if quote in value:
        raise OracleKeyError(f"{what} must not contain {quote}: it is passed to Oracle inside {quote}...{quote}.")
    return value


def plan(request: dict[str, Any], state: dict[str, Any], *, default_root: str) -> dict[str, Any]:
    """What the step will change on this target, from its state. Pure - nothing is executed."""
    params, spfile = state.get("params") or {}, state.get("spfile") or {}
    in_effect = params.get("wallet_root") or ""
    asked = str(request.get("wallet_root") or "").strip().rstrip("/")
    statements: list[str] = []
    pending = False
    if in_effect:
        root = in_effect.rstrip("/")
        if asked and asked != root:
            raise OracleKeyError(f"the target's WALLET_ROOT is {root}, not {asked}: the keystore goes where the "
                                 "instance looks - leave wallet_root out, or change the parameter first.")
        if not params.get("tde_configuration"):
            statements.append("ALTER SYSTEM SET TDE_CONFIGURATION='KEYSTORE_CONFIGURATION=FILE' SCOPE=BOTH;")
    else:
        root = asked or (spfile.get("wallet_root") or "").rstrip("/") or default_root
        _quoted(root, "'", "wallet_root")
        pending = True
        if (spfile.get("wallet_root") or "").rstrip("/") != root:
            statements.append(f"ALTER SYSTEM SET WALLET_ROOT='{root}' SCOPE=SPFILE;")
    after_start = (["ALTER SYSTEM SET TDE_CONFIGURATION='KEYSTORE_CONFIGURATION=FILE' SCOPE=BOTH;"]
                   if pending and not spfile.get("tde_configuration") else [])
    return {"wallet_root": root, "keystore_location": f"{root}/tde", "statements": statements,
            "after_start": after_start, "pending_restart": pending,
            "cdb": str(params.get("enable_pluggable_database") or "").upper() == "TRUE"}


def open_statements(request: dict[str, Any], *, cdb: bool, location: str, sent: list[str]) -> list[str]:
    """Opening the keystore, and its auto-login copy when asked. Pure."""
    password = str(request.get("keystore_password") or "")
    container = " CONTAINER=ALL" if cdb else ""
    out: list[str] = []
    if password:
        _quoted(password, '"', "keystore_password")
        out.append(f'ADMINISTER KEY MANAGEMENT SET KEYSTORE OPEN IDENTIFIED BY "{password}"{container};')
        if request.get("auto_login") is True and "cwallet.sso" not in sent:
            out.append(f"ADMINISTER KEY MANAGEMENT CREATE AUTO_LOGIN KEYSTORE FROM KEYSTORE '{location}' "
                       f'IDENTIFIED BY "{password}";')
    elif request.get("auto_login") is True and "cwallet.sso" not in sent:
        raise OracleKeyError("auto_login needs keystore_password: cwallet.sso is made from ewallet.p12 and "
                             "only its password opens that.")
    return out


def _sqlplus_run(host: Host, sid: str, script: str, *, timeout: int) -> str:
    prefix = f"export ORACLE_SID={shlex.quote(sid)} && " if sid else ""
    # The script holds the keystore's password when it opens one: on stdin, never on the command line.
    step = _sqlplus(script)
    return str(run(host, prefix + step.command, timeout=timeout, stdin=step.stdin).get("stdout") or "")


def _state(host: Host, sid: str, timeout: int) -> dict[str, Any]:
    output = _sqlplus_run(host, sid, _STATE_SQL, timeout=timeout)
    state = read_state(output)
    if not state["status"]:
        raise OracleKeyError("the target instance answered no state - is it started? (" +
                             output.strip()[-300:] + ")")
    return state


def _sha256s(host: Host, folder: str, timeout: int) -> dict[str, str]:
    """The keystore files in ``folder`` on ``host`` and their SHA-256 - absent ones left out."""
    names = " ".join(shlex.quote(f"{folder}/{name}") for name in KEYSTORE_FILES)
    result = run(host, f"for f in {names}; do [ -f \"$f\" ] && sha256sum \"$f\"; done; true", timeout=timeout)
    found: dict[str, str] = {}
    for line in str(result.get("stdout") or "").splitlines():
        digest, _, path = line.strip().partition("  ")
        if digest and path:
            found[path.rsplit("/", 1)[-1]] = digest
    return found


def _abort_on(output: str, what: str) -> None:
    if "ORA-" in output or "SP2-" in output:
        raise OracleKeyError(f"{what} failed: {output.strip()[-600:]}")


def import_keystore(request: dict[str, Any]) -> dict[str, Any]:
    """Place the source's keystore on the target instance and open it."""
    host = parse_host(request.get("host"))
    if host.runtime not in (DOCKER, LINUX):
        raise OracleKeyError(f"host.runtime {host.runtime} is not served: the keystore step runs on a Linux "
                             "host or in a container on one.")
    source = str(request.get("keystore_dir") or "").strip().rstrip("/")
    if not source:
        raise OracleKeyError("keystore_dir is required: the folder holding the source's ewallet.p12 (and "
                             "cwallet.sso, when it is auto-login), on the host the request names.")
    sid = str(request.get("oracle_sid") or "").strip()
    timeout = int(request.get("timeout_seconds") or 300)
    on_host = replace(host, runtime=LINUX, container="") if host.runtime == DOCKER else host

    sent = _sha256s(on_host, source, timeout)
    if "ewallet.p12" not in sent and "cwallet.sso" not in sent:
        raise OracleKeyError(f"no ewallet.p12 or cwallet.sso in {source} on the host - nothing to place.")
    state = _state(host, sid, timeout)
    home = run(host, 'printf %s "${ORACLE_BASE:-/opt/oracle}"', timeout=60).get("stdout") or "/opt/oracle"
    default_root = f"{str(home).strip() or '/opt/oracle'}/admin/{sid or 'FREE'}/wallet"
    steps = plan(request, state, default_root=default_root)
    location = steps["keystore_location"]
    there = _sha256s(host, location, timeout)
    if "ewallet.p12" in there and "ewallet.p12" in sent and there["ewallet.p12"] != sent["ewallet.p12"]:
        raise OracleKeyError(f"{location} already holds another ewallet.p12 - the target's own keystore, whose "
                             "keys would be lost. Merging two keystores (ADMINISTER KEY MANAGEMENT MERGE "
                             "KEYSTORE) is a DBA's decision; nothing was changed.")
    copy = [name for name in sent if there.get(name) != sent[name]]
    same = [name for name in sent if there.get(name) == sent[name]]
    opening = open_statements(request, cdb=steps["cdb"], location=location, sent=list(sent))
    answer: dict[str, Any] = {
        "db_type": "oracle", "keystore_dir": source, "wallet_root": steps["wallet_root"],
        "keystore_location": location, "copied": copy, "already_there": same,
        "statements": steps["statements"] + steps["after_start"] + [s.replace(str(request.get("keystore_password") or "\0"), "***")
                                             for s in opening],
        "pending_restart": steps["pending_restart"], "restarted": False, "notes": []}
    if request.get("dry_run"):
        return {**answer, "status": _root_wallet(state).get("status") or "", "dry_run": True, "ok": True}

    # The folder first: WALLET_ROOT names a directory the instance checks.
    made = run(host, f"mkdir -p {shlex.quote(location)}", timeout=timeout)
    if made.get("exit_code") != 0:
        raise OracleKeyError(f"could not create {location}: {str(made.get('stderr') or '')[-300:]}")
    if steps["statements"]:
        output = _sqlplus_run(host, sid, "WHENEVER SQLERROR CONTINUE\n" + "\n".join(steps["statements"])
                              + "\nEXIT;\n", timeout=timeout)
        _abort_on(output, "setting the keystore parameters")
    if copy:
        for name in copy:
            src, dst = shlex.quote(f"{source}/{name}"), shlex.quote(f"{location}/{name}")
            if host.runtime == DOCKER:
                docker = "sudo docker" if host.sudo else "docker"
                container = shlex.quote(host.container)
                command = (f"{docker} cp {src} {container}:{dst} && {docker} exec -u 0 {container} "
                           f"sh -c {shlex.quote(f'chown --reference={location} {dst} && chmod 600 {dst}')}")
            else:
                command = f"cp {src} {dst} && chmod 600 {dst}"
            result = run(on_host, command, timeout=timeout)
            if result.get("exit_code") != 0:
                raise OracleKeyError(f"could not copy {name} into {location}: "
                                     f"{str(result.get('stderr') or result.get('stdout') or '')[-300:]}")
    if steps["pending_restart"] and request.get("restart") is True:
        start = {"STARTED": "STARTUP NOMOUNT;", "MOUNTED": "STARTUP MOUNT;"}.get(state["status"], "STARTUP;")
        output = _sqlplus_run(host, sid, f"WHENEVER SQLERROR CONTINUE\nSHUTDOWN ABORT;\n{start}\nEXIT;\n",
                              timeout=max(timeout, 600))
        answer["restarted"] = True
        answer["pending_restart"] = False
        _abort_on(output.replace("ORA-01109", ""), "the restart")
        if steps["after_start"]:
            output = _sqlplus_run(host, sid, "WHENEVER SQLERROR CONTINUE\n" + "\n".join(steps["after_start"])
                                  + "\nEXIT;\n", timeout=timeout)
            _abort_on(output, "setting TDE_CONFIGURATION")
    if not answer["pending_restart"]:
        # A file keystore placed while the instance had none is found at the next look: v$encryption_wallet
        # re-reads its location. A password keystore is then opened by its password.
        # An open keystore is not opened again - but the auto-login copy is still made when asked (the lab's
        # target read OPEN_NO_MASTER_KEY, so the first version, skipping on "OPEN" alone, never showed it).
        now = str(_root_wallet(_state(host, sid, timeout)).get("status") or "")
        if opening and (not now.startswith("OPEN") or request.get("auto_login") is True):
            output = _sqlplus_run(host, sid, "WHENEVER SQLERROR CONTINUE\n" + "\n".join(opening) + "\nEXIT;\n",
                                  timeout=timeout)
            _abort_on(output.replace("ORA-28354", ""), "opening the keystore")
        state = _state(host, sid, timeout)
    wallet = _root_wallet(state)
    answer.update(status=wallet.get("status") or "", wallet_type=wallet.get("wallet_type") or "",
                  wallets=state["wallets"], key_ids=state["key_ids"])
    if answer["pending_restart"]:
        answer["notes"].append(f"WALLET_ROOT {steps['wallet_root']} is in the spfile and in effect from the next "
                               "start; TDE_CONFIGURATION can be set only then - run this step again after it, or "
                               "ask restart: true here")
        answer["ok"] = True
    else:
        answer["ok"] = verdict(answer["status"], answer["key_ids"])
        if answer["status"] == "CLOSED" and not request.get("keystore_password"):
            answer["notes"].append("the keystore is in place but closed: a password keystore opens with "
                                   "keystore_password (and stays open across a start with auto_login: true)")
        elif answer["status"] == "OPEN_NO_MASTER_KEY" and answer["key_ids"]:
            answer["notes"].append("OPEN_NO_MASTER_KEY is the state of a restore target before its restore: the "
                                   "keys are the source's, and this instance's own database has none of them "
                                   "until the restore brings the source's in")
        elif answer["status"].startswith("OPEN") and not answer["key_ids"]:
            answer["notes"].append("the keystore opened but holds no key - not the source's keystore, or the "
                                   "source never set a master key")
    if answer["ok"] and answer["wallet_type"].upper() == "PASSWORD":
        answer["notes"].append("a password keystore closes at every start: the full step's duplicate restarts "
                               "the instance - send cwallet.sso, or ask auto_login: true")
    return answer
