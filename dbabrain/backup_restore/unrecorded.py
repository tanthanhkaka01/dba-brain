"""A backup run the catalog holds no file of: its receipt kept, and the run recorded later by its age (2.5.0, item
2.2.0.5 S6, section 5.2 of its plan, step 3 (c)).

The catalog is written when the script ends, before any file goes to the repository: a catalog that cannot be written
leaves every file of that backup at its source only, and nothing names them again - the scrub and the offload read the
catalog. So the whole receipt is kept (:func:`keep`), in a file on the node beside the run
(``<runtime_dir>/receipts/<job_run_id>.json``), because the store may be what failed, and on the run's ``backup_done``
row. A later backup's recover step (:func:`carry_on`) then decides by the age of the run, the seconds since its backup
ended (Q6, the operator, 2026-12-17: *do both, by time - the newest 1500 s are recovered; from 1500 s to 86400 s,
check size, sha256 ... and recover when everything matches*):

- up to the entry's ``late_hash_window_seconds``: every file hashed now and recorded, held to what its receipt says of
  it - a file its run could not hash takes the hash read now, as a late checksum (``take_late_checksum``);
- up to ``unrecorded_recover_window_seconds``: recorded only when **every** file is the one its receipt names - its
  size and its sha256;
- past it: never recorded.

In both windows a file last written after its backup ended is not the file its run wrote (a receipt states no write
time, so it is held to the backup's end, as the late hash is). One file that differs abandons the run: its rows are
written as what they are, never proven, and each file is deleted at its source held to the bytes just read
(``backup._discard_unproven``). Both numbers are the entry's, never this module's.

**A checksum its receipt states was taken by its run**, and the row is written with it: it is not a late one, however
late the row is (2.7.0.58). Every row was marked ``checksum_taken_late_at`` after it was written, and a row so marked is
verified as one written with no checksum - so the 11 files of the first run recorded this way on a node read as
*changed after it was signed*, and were never copied to the repository (2026-12-22).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from dbabrain.lib import errors, integrity
from dbabrain.lib.coerce import as_utc_datetime as _at
from dbabrain.lib.declared import declared
from dbabrain.lib.json_io import atomic_write_text

#: How a run was recorded: hashed now within the first window, or held whole to its receipt within the second.
LATE_HASH, RECEIPT_MATCH = "late_hash", "receipt_match"
RECORDED, WAITING, ABANDONED = "recorded", "waiting", "abandoned"


class UnrecordedError(errors.OperationFailed):
    """A run whose files could not be read now: it stays open, for a later run."""


# --------------------------------------------------------------------------- #
# The receipt, kept
# --------------------------------------------------------------------------- #
def receipt_path(runtime_dir: Any, job_run_id: int) -> Path:
    return Path(runtime_dir) / "receipts" / f"{int(job_run_id)}.json"


@declared(answers="output_backup_receipt")
def receipt_of(item: Any, result: Any, *, job_run_id: int, backup_run_id: int | None, started_at: str,
               ended_at: str) -> dict[str, Any]:
    """The whole of what a run's script said it wrote, as the catalog would have been given it."""
    return {"job_run_id": int(job_run_id), "backup_run_id": backup_run_id, "backup_id": item.backup_id,
            "server_id": item.server_id, "level": item.level, "started_at": started_at, "ended_at": ended_at,
            "status": result.status, "error_text": str(result.error_text or ""),
            "files": [{name: value for name, value in entry.items() if name != "verified"} for entry in result.files]}


def keep(receipt: dict[str, Any], *, runtime_dir: Any) -> Path:
    """The receipt in its file on the node - written before the failure is said."""
    path = receipt_path(runtime_dir, receipt["job_run_id"])
    atomic_write_text(path, json.dumps(receipt, ensure_ascii=False, indent=1) + "\n")
    return path


def kept_receipt(run: dict[str, Any], result_json: Any, *, runtime_dir: Any) -> dict[str, Any] | None:
    """The receipt of ``run`` from its ``backup_done`` row, else from its file on this node; None when neither holds
    one."""
    if result_json:
        held = json.loads(result_json) if isinstance(result_json, str) else result_json
        if isinstance(held, dict) and "files" in held and "job_run_id" in held:
            return held
    if run.get("job_run_id") is None:
        return None
    path = receipt_path(runtime_dir, run["job_run_id"])
    if not path.is_file():
        return None
    held = json.loads(path.read_text(encoding="utf-8"))
    if int(held["job_run_id"]) != int(run["job_run_id"]) or held["backup_id"] != run["backup_id"]:
        raise UnrecordedError(f"{path} is the receipt of {held['backup_id']}, job run {held['job_run_id']} - not of "
                              f"{run['backup_id']}, job run {run['job_run_id']}")
    return held


def forget(run: dict[str, Any], *, runtime_dir: Any) -> None:
    """The receipt's file removed once its run is closed - its ``backup_done`` row keeps its copy."""
    if run.get("job_run_id") is not None:
        receipt_path(runtime_dir, run["job_run_id"]).unlink(missing_ok=True)


# --------------------------------------------------------------------------- #
# The decision
# --------------------------------------------------------------------------- #
def tier(age_seconds: int, *, late_seconds: int, recover_seconds: int) -> str:
    """Which way a run of this age may be recorded - ``""`` past both windows. A window's last second is inside it."""
    if age_seconds <= late_seconds:
        return LATE_HASH
    return RECEIPT_MATCH if age_seconds <= recover_seconds else ""


def differs(stated: dict[str, Any], read: dict[str, Any] | None, unreadable: dict[str, Any] | None, *,
            ended_at: datetime, whole: bool) -> str:
    """Why the file read now is not the one the receipt states - ``""`` when it is. ``whole``: the receipt must hold
    its sha256 (the second window); in the first a file its run could not hash is hashed now."""
    if unreadable is not None:
        return f"its server cannot read it: {unreadable['reason']}"
    if read is None:
        return "not on its server"
    if stated.get("size_bytes") is None or read.get("size_bytes") != stated["size_bytes"]:
        return f"{read.get('size_bytes')} bytes now, {stated.get('size_bytes')} in its receipt"
    sha = str(read.get("sha256") or "").lower()
    if not integrity.SHA256_HEX.match(sha):
        return f"no sha256 could be read of it: {sha[:80]!r}"
    if stated.get("sha256") and sha != str(stated["sha256"]).lower():
        return f"sha256 {sha[:12]}... now, {str(stated['sha256'])[:12]}... in its receipt"
    if whole and not stated.get("sha256"):
        return "its receipt holds no sha256 to hold it to"
    written = _at(read.get("mtime_utc"))
    if written is None:
        return "when it was last written could not be read"
    if written > ended_at:
        return f"last written {written:%Y-%m-%dT%H:%M:%SZ}, after its backup ended {ended_at:%Y-%m-%dT%H:%M:%SZ}"
    return ""


def _became(outcome: str, why: str, *, way: str = "", age: int | None = None, files: int = 0) -> dict[str, Any]:
    return {"outcome": outcome, "tier": way, "age_seconds": age, "files": files, "why": " ".join(why.split())[:2000]}


@declared(answers="output_unrecorded_run")
def carry_on(run: dict[str, Any], *, result_json: Any, jobs: list[Any], catalog: Any, app_config: Any,
             claim: Callable[[], bool], ended_unreported: Callable[[int], bool], data_dir: Any = None,
             key: str | None = None, key_base64: str | None = None, now: datetime | None = None) -> dict[str, Any]:
    """One run with no file in the catalog, recorded or abandoned by its age - or ``waiting``, nothing done: another
    mechanism or a later run has it. ``jobs``: its entry's; ``claim``: takes its open step, asked right before
    anything is done; ``ended_unreported``: whether its process died (its entry's next run takes in what it wrote,
    ``adopt.adopt_dead_runs``)."""
    now = now or datetime.now(timezone.utc)
    if str(run.get("status") or "") != "RUNNING":
        return _closed_empty(run, claim)
    receipt = kept_receipt(run, result_json, runtime_dir=app_config.runtime_dir)
    level = str((receipt or run).get("level") or "")
    job = next((job for job in jobs if job.level == level), None)
    if job is None:
        return _became(WAITING, f"its entry has no {level or 'such'} job now")
    from dbabrain.backup_restore import backup as B

    late = B.stated_window(job, "late_hash_window_seconds")
    recover = B.stated_window(job, "unrecorded_recover_window_seconds")
    if receipt is None:
        age = int((now - _at(run["started_at"])).total_seconds())
        if run.get("job_run_id") is not None and ended_unreported(int(run["job_run_id"])):
            return _became(WAITING, "its process ended without reporting: its entry's next run takes in what it wrote",
                           age=age)
        if age <= late:
            return _became(WAITING, "no receipt of it is kept, so what it wrote is not known; catalog-backfill takes "
                                    "it in by hand", age=age)
        if not claim():
            return _became(WAITING, "another run is carrying it on now", age=age)
        why = (f"no receipt of it is kept and it started {age} s ago, past its entry's late_hash_window_seconds "
               f"({late} s): what it wrote is not known, and nothing read now would prove it")
        catalog.finish_backup_run(int(run["backup_run_id"]), status="ERROR", files_count=0, error_text=why,
                                  ended_at=f"{now:%Y-%m-%dT%H:%M:%SZ}")
        return _became(ABANDONED, why, age=age)
    if not claim():
        return _became(WAITING, "another run is carrying it on now")
    answer = _by_receipt(run, receipt, job, catalog=catalog, app_config=app_config, late=late, recover=recover,
                         data_dir=data_dir, key=key, key_base64=key_base64, now=now)
    forget(run, runtime_dir=app_config.runtime_dir)
    return answer


def _closed_empty(run: dict[str, Any], claim: Callable[[], bool]) -> dict[str, Any]:
    """A run closed since with no file: its entry's next run looked for what it wrote and found nothing."""
    if not claim():
        return _became(WAITING, "another run is carrying it on now")
    return _became(ABANDONED, f"closed {run['status']} with no file: {run.get('error_text') or 'none was found'}")


def _by_receipt(run: dict[str, Any], receipt: dict[str, Any], job: Any, *, catalog: Any, app_config: Any, late: int,
                recover: int, data_dir: Any, key: str | None, key_base64: str | None, now: datetime) -> dict[str, Any]:
    """The run's files read on their server, held to the receipt, and the run recorded whole - proven, or not."""
    from dbabrain.backup_restore import backup as B

    ended = _at(receipt["ended_at"])
    age = max(0, int((now - ended).total_seconds()))
    way = tier(age, late_seconds=late, recover_seconds=recover)
    files = receipt["files"]
    listed = [{"file_id": index, "file_type": entry["file_type"], "host_path": entry["host_path"],
               "file_path": entry["path"]} for index, entry in enumerate(files)]
    try:
        host, paths, read = B.hash_on_its_server(job, listed, data_dir=data_dir, key=key, key_base64=key_base64)
    except Exception as exc:
        raise UnrecordedError(f"its {len(files)} file(s) could not be read on {job.server_id} - "
                              f"{type(exc).__name__}: {exc}") from exc
    found = {item["path"]: item for item in read.get("files") or []}
    unread = {item["path"]: item for item in read.get("unreadable") or []}
    other = [f"{entry['file_name']}: {why}" for index, entry in enumerate(files) if (why := differs(
        entry, found.get(paths[index]), unread.get(paths[index]), ended_at=ended, whole=way == RECEIPT_MATCH))]
    refused = ""
    if not way:
        refused = (f"never recorded {age} s after its backup ended, past its entry's unrecorded_recover_window_seconds "
                   f"({recover} s)")
    elif other:
        refused = (f"read {age} s after its backup ended, {len(other)} of its {len(files)} file(s) not the one its "
                   f"receipt names - {'; '.join(other[:5])}")
    result = B.BackupRunResult(
        job=job, status=receipt["status"], exit_code=None, duration_ms=0, stdout="", stderr="",
        error_text=refused or receipt["error_text"],
        files=[{**entry, "sha256": None if refused else (str(entry.get("sha256") or "").lower() or None)}
               for index, entry in enumerate(files)])
    B.record_in_catalog(catalog, job, result, job_run_id=run.get("job_run_id"), started_at=receipt["started_at"],
                        finished_at=receipt["ended_at"], backup_run_id=int(run["backup_run_id"]))
    rows = {row["file_name"]: row for row in catalog.backup_run_rows(int(run["backup_run_id"]))}
    stamp = f"{now:%Y-%m-%dT%H:%M:%SZ}"
    if not refused:
        unhashed = [index for index, entry in enumerate(files) if rows[entry["file_name"]]["verdict"] == "hash_failed"]
        for index in unhashed:
            item, row = found[paths[index]], rows[files[index]["file_name"]]
            taken = catalog.take_late_checksum(int(row["file_id"]), sha256=item["sha256"], size_bytes=item["size_bytes"],
                                               mtime_utc=item["mtime_utc"], window_seconds=late, now=stamp)
            if not taken["taken"]:
                raise UnrecordedError(f"{row['file_name']} was recorded with no checksum: {taken['reason']}")
        if unhashed and receipt["status"] == "done" and all(
                row["verdict"] == "ok" for row in catalog.backup_run_rows(int(run["backup_run_id"]))):
            # Written as a run with files nobody had hashed; each is hashed now, so it is what its script said.
            catalog.finish_backup_run(int(run["backup_run_id"]), status="DONE", ended_at=receipt["ended_at"])
        B.coordinates_after_run(catalog, job, int(run["backup_run_id"]), data_dir=data_dir, key=key,
                                key_base64=key_base64)
        how = ("hashed now, each file the one its receipt names" if way == LATE_HASH
               else "every file the size and sha256 its receipt names")
        return _became(RECORDED, f"recorded {age} s after its backup ended ({way}): {how}", way=way, age=age,
                       files=len(files))
    said = []
    for index, entry in enumerate(files):
        row, path = rows[entry["file_name"]], paths[index]
        if path in found:
            gone = B.discard_unproven(catalog, job, row, found[path], late={"gap_seconds": age, "window_seconds": recover},
                                      host=host, hashed_at=path, app_config=app_config, because=refused)
            said.append(f"{entry['file_name']}: {gone['reason']}")
        elif path in unread:
            catalog.mark_damaged(int(row["file_id"]), why=unread[path]["reason"], at=stamp)
            said.append(f"{entry['file_name']}: left where it lies - its server cannot read it")
        else:
            catalog.discard_unproven(int(row["file_id"]), why=f"{refused}; not on its server - nothing to delete")
    return _became(ABANDONED, "; ".join([refused, *said[:5]]), way=way, age=age, files=len(files))
