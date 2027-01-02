"""A copy of the runtime store before something changes it (``db backup-store``).

A new version moves the store's schema at its first start, and an older version does not read it afterwards: the way
back is a copy taken before. Until 2.11 every guide said *back up your store* and no command did it.

* **SQLite**: ``VACUUM INTO`` - one consistent moment while the node goes on writing - and the copy is opened again and
  checked by SQLite itself.
* **PostgreSQL**: ``pg_dump`` of the store's schema, PostgreSQL's own program - this software writes no dump format. It
  has to be on this machine and not older than the server, as ``pg_dump`` itself demands; else the command is said,
  for the machine that has it. The archive is read back by ``pg_restore --list`` and its tables are counted.

The file is written under another name and takes its own when it is proven, so a file with that name is whole. It holds
the accounts of the console and everything the store knows: only its owner may read it. The run is a row of ``job_runs``
(:data:`JOB_CODE`), where ``db init`` looks before it moves a schema (:func:`last_backup`). Neither opens the store the
usual way - that would build the newer schema first, the very thing the copy is taken against.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from dbabrain.db import postgres_store
from dbabrain.db import sqlite_to_postgres as migration
from dbabrain.db.store_base import utc_now_text
from dbabrain.lib import errors, process_liveness

JOB_CODE = "db.backup-store"


class StoreBackupError(errors.DbaBrainError):
    """No copy was made: why, and what to do."""


def schema_versions(target: Any) -> dict[str, int]:
    """Each owner's schema version as the store has it; empty for a store nothing was built in."""
    if target.is_sqlite and not Path(target.sqlite_path).exists():
        return {}
    with target.connect() as conn:
        if not _has_table(conn, target, "schema_meta"):
            return {}
        return {str(row["schema_name"]): int(row["schema_version"])
                for row in conn.execute("SELECT schema_name, schema_version FROM schema_meta").fetchall()}


def last_backup(target: Any, versions: dict[str, int]) -> dict[str, Any] | None:
    """The newest copy ``db backup-store`` made of the store with exactly these schema versions, or None."""
    with target.connect() as conn:
        if not _has_table(conn, target, "job_runs"):
            return None
        rows = conn.execute("SELECT finished_at, metadata_json FROM job_runs WHERE job_code = ? AND status = ? "
                            "ORDER BY finished_at DESC LIMIT 20", (JOB_CODE, "done")).fetchall()
    for row in rows:
        made = json.loads(row["metadata_json"] or "{}")
        if made.get("schema_versions") == versions:
            return {"at": str(row["finished_at"]), "host": made.get("host_name"), "file": made.get("file")}
    return None


def backup(target: Any, *, folder: str | Path, pg_dump: str = "", run: Callable[..., Any] | None = None) -> dict[str, Any]:
    """Copy the store into ``folder``, prove the copy, record the run. Answers what was made; ``not_recorded`` says why
    its row is missing, for a store that was held by another writer at that moment."""
    where = Path(folder)
    if not where.is_dir():
        raise StoreBackupError(f"{where} is no folder on this machine. Make it first, on a disk that is not the "
                               "store's own. Nothing was written.")
    versions = schema_versions(target)
    if not versions:
        raise StoreBackupError("the store is empty: nothing was built in it yet, and there is nothing to copy.")
    started_at, clock = utc_now_text(), time.monotonic()
    stamp = re.sub(r"[-:]", "", started_at.split(".")[0]).rstrip("Z") + "Z"
    final = where / f"dbabrain_store_{stamp}.{'sqlite' if target.is_sqlite else 'dump'}"
    if final.exists():
        raise StoreBackupError(f"{final} is there already. Nothing was written.")
    part = final.with_name(final.name + ".part")
    # Made here, empty and for its owner alone, before a byte of the store is in it.
    os.close(os.open(part, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    try:
        tables = (_copy_sqlite(target, part) if target.is_sqlite
                  else _copy_postgresql(target, part, pg_dump=pg_dump, run=run or _run))
        os.replace(part, final)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    made = {"file": str(final), "bytes": final.stat().st_size, "sha256": _sha256(final),
            "backend": target.store.backend, "tables": tables, "schema_versions": versions,
            "host_name": socket.gethostname(), "seconds": round(time.monotonic() - clock, 1)}
    try:
        _record(target, made, started_at=started_at)
        made["not_recorded"] = ""
    except Exception as exc:  # noqa: BLE001 - the copy is whole and stays; what is missing is its row, and it is said
        made["not_recorded"] = f"{type(exc).__name__}: {exc}"
    return made


def _copy_sqlite(target: Any, part: Path) -> int:
    source = Path(target.sqlite_path)
    free = shutil.disk_usage(part.parent).free
    if free < source.stat().st_size:
        raise StoreBackupError(f"{part.parent} has {free // 2**20:,} MB free and the store is "
                               f"{source.stat().st_size // 2**20:,} MB. Nothing was written.")
    conn = migration.open_sqlite_readonly(source)
    try:
        conn.execute("VACUUM INTO ?;", (part.as_posix(),))   # takes an empty file, and refuses one that is not
    finally:
        conn.close()
    copy = sqlite3.connect(part)
    try:
        said = [row[0] for row in copy.execute("PRAGMA integrity_check").fetchall()]
        if said != ["ok"]:
            raise StoreBackupError(f"SQLite does not take the copy as whole: {'; '.join(map(str, said[:3]))}. "
                                   "The copy was removed; look at the store itself (PRAGMA integrity_check).")
        return int(copy.execute("SELECT count(*) FROM sqlite_master WHERE type = 'table' "
                                "AND name NOT LIKE 'sqlite_%'").fetchone()[0])
    finally:
        copy.close()


def dump_command(postgres: Any, *, program: str = "pg_dump") -> list[str]:
    """The dump, without the password: ``pg_dump`` reads that from ``PGPASSWORD``, or asks."""
    return [program, "--host", postgres.host, "--port", str(int(postgres.port or 5432)), "--username",
            postgres.username, "--dbname", postgres.database, "--schema", postgres.schema or "public",
            "--format", "custom"]


def _copy_postgresql(target: Any, part: Path, *, pg_dump: str, run: Callable[..., Any]) -> int:
    postgres = target.store.postgresql
    with target.connect() as conn:
        server = int(conn.execute("SELECT current_setting('server_version_num') AS v").fetchone()["v"]) // 10000
        tables = int(conn.execute("SELECT count(*) AS n FROM pg_class c JOIN pg_namespace s ON s.oid = c.relnamespace "
                                  "WHERE s.nspname = current_schema() AND c.relkind = 'r'").fetchone()["n"])
    by_hand = " ".join(dump_command(postgres)) + " --file <file>"
    program = shutil.which(pg_dump or "pg_dump")
    if program is None:
        raise StoreBackupError(
            f"{pg_dump or 'pg_dump'} is not on this machine, and a PostgreSQL store is copied by PostgreSQL's own "
            f"program. Name it (--pg-dump), or run this on a machine that has PostgreSQL {server}'s client: "
            f"{by_hand}. Nothing was written.")
    told = run([program, "--version"], env=dict(os.environ), out=None)
    found = re.search(r"(\d+)(?:\.\d+)?", told.stdout or "")
    if told.returncode or not found:
        raise StoreBackupError(f"{program} does not say its version: {(told.stderr or told.stdout or '').strip()[:300]}")
    if int(found.group(1)) < server:
        raise StoreBackupError(f"{program} is of PostgreSQL {found.group(1)} and the store's server is {server}: "
                               f"pg_dump refuses a newer server. Take the client of {server}: {by_hand}. "
                               "Nothing was written.")
    env = {**os.environ, "PGPASSWORD": postgres_store.resolve_store_password(
        postgres, key=target.key, password=target.password), "PGSSLMODE": postgres.sslmode or "prefer",
        "PGCONNECT_TIMEOUT": str(postgres_store.connect_timeout_seconds(postgres))}
    done = run([*dump_command(postgres, program=program), "--no-password"], env=env, out=part)
    if done.returncode:
        raise StoreBackupError(f"pg_dump ended with {done.returncode}: {(done.stderr or '').strip()[-800:]}. "
                               "The unfinished file was removed.")
    reader = str(Path(program).with_name(Path(program).name.replace("pg_dump", "pg_restore")))
    listed = run([reader, "--list", str(part)], env=dict(os.environ), out=None)
    held = len(re.findall(r"^\d+; \d+ \d+ TABLE DATA ", listed.stdout or "", re.MULTILINE))
    if listed.returncode or held < tables:
        raise StoreBackupError(f"the archive read back by {reader} holds the rows of {held} tables, and the store had "
                               f"{tables} when it began: {(listed.stderr or '').strip()[-300:]}. The file was removed.")
    return held


def _run(argv: list[str], *, env: dict[str, str], out: Path | None) -> subprocess.CompletedProcess[str]:
    """One program to its end; with ``out`` its output goes into that file, which is there already. A dump takes as
    long as the store is large, so it has no time limit - and it does not outlive this command."""
    with (open(out, "wb") if out is not None else open(os.devnull, "wb")) as into:
        process = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                   stdout=into if out is not None else subprocess.PIPE)
        try:
            stdout, stderr = process.communicate()
        except BaseException:
            process_liveness.stop_and_collect(process)
            raise
    return subprocess.CompletedProcess(argv, process.returncode, (stdout or b"").decode("utf-8", "replace"),
                                       (stderr or b"").decode("utf-8", "replace"))


def _record(target: Any, made: dict[str, Any], *, started_at: str) -> None:
    now = utc_now_text()
    with target.connect() as conn:
        conn.execute("INSERT INTO job_runs (created_at, started_at, finished_at, job_code, level, status, message, "
                     "duration_ms, host_name, metadata_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (now, started_at, now, JOB_CODE, "logging", "done", f"Store copied to {made['file']}.",
                      int(made["seconds"] * 1000), made["host_name"],
                      json.dumps(made, ensure_ascii=False, sort_keys=True)))
        conn.commit()


def _has_table(conn: Any, target: Any, name: str) -> bool:
    sql = ("SELECT 1 AS n FROM sqlite_master WHERE type = 'table' AND name = ?" if target.is_sqlite else
           "SELECT 1 AS n FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = ?")
    return conn.execute(sql, (name,)).fetchone() is not None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def before_a_move(target: Any, code: dict[str, int]) -> str:
    """What ``db init`` says before it raises the store's schema to this code's, or "" when it raises nothing: each
    owner's step, and the copy there is of the store as it stands now - or that there is none, and how to take it."""
    versions = schema_versions(target)
    moves = [f"{owner} {versions[owner]} -> {code[owner]}" for owner in sorted(set(versions) & set(code))
             if versions[owner] < code[owner]]
    if not moves:
        return ""
    made = last_backup(target, versions)
    said = f"This moves the store's schema: {', '.join(moves)}. The version before does not read it afterwards. "
    if made:
        return said + f"The copy to go back to: {made['file']} on {made['host']}, {made['at']}."
    return said + ("No copy of the store as it is now is on record: the way back is one taken before this, "
                   "by the version that runs now (dbabrain db backup-store --folder <folder>).")
