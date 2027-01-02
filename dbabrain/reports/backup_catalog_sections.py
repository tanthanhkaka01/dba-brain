"""The server page's *Backup & restore files* section, from the backup catalog (0.34.0).

On the server page, one report of backup and restore, not two: every file, newest first, filterable
by file type, with its size in bytes, its checksum, its verification and its virus scan, per
server_id - and whether the file has been restored successfully.

One row per file:

* ``backup`` - a file a backup of this server wrote, with its latest restore or copy beside it (where
  it went, whether it arrived intact, whether the restore that used it passed) and how many restores
  proved it;
* ``restored_here`` - a file a restore or a copy carried ONTO this server from another one;
* ``restore_out`` - a file carried from this server that no catalogued backup matches (a copy made
  before its backup was catalogued): kept, so no restore of this server is missing from its page.

Every figure is one the backup or the copy recorded, never recomputed here. A file is *restored OK*
by a proven copy of it (``match`` / ``copied`` / ``recopied``) in a ``restore`` run that ended
``done`` - copied intact AND restored AND the databases verified. A copy-only run proves the copy,
never a restore.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Iterable
from typing import Any

from dbabrain.lib import chain_coordinates as coords
from dbabrain.lib import coerce, integrity
from dbabrain.lib.restore import position_chain
from dbabrain.reports.page_texts import page_rules


def catalog_rows() -> int:
    """The rows read per server, each kind (``page_rules.table_rows.catalog_files``). The newest are the question; a
    server with years of 15-minute logs would otherwise put tens of thousands of rows into its page."""
    return page_rules()["table_rows"]["catalog_files"]


def log_rows() -> int:
    """The newest log files of a server its own log file holds (0.41.0; ``table_rows.catalog_logs``) - fetched only when
    the page's *Log backups* is opened on that server, so a larger window costs the page nothing."""
    return page_rules()["table_rows"]["catalog_logs"]


def load_server_files(catalog: Any, server_id: str) -> tuple[list[dict], dict[str, int]]:
    """The backup files of one server's page, newest first, and how many the catalog holds of each kind.

    The fulls and differentials first, and logs in what room they leave, a fifth of it at least: the newest 500 of all were
    the logs of some hours on every server that takes one each 15 minutes, and no full stood in the list that said *every file*."""
    room = catalog_rows()
    others = catalog.server_backup_files(server_id, limit=room, logs=False)
    logs = catalog.server_backup_files(server_id, limit=max(room // 5, room - len(others)), logs=True)
    rows = others[:room - len(logs)] + logs
    rows.sort(key=lambda row: str(row.get("backup_ended_at") or row.get("created_at") or ""), reverse=True)
    return rows, catalog.files_counted(server_id=server_id)


KINDS = ("backup", "restored_here", "restore_out")


def _flag(value: Any) -> bool | None:
    return None if value is None else bool(value)


def _virus(row: dict) -> dict | None:
    if not row.get("av_scan_status"):
        return None
    return {"status": row.get("av_scan_status"), "at": row.get("av_scanned_at"),
            "tool": row.get("av_scan_tool"), "version": row.get("av_scan_tool_version"),
            "signatures": row.get("av_scan_signature_version"), "by": row.get("av_scan_server_id"),
            "text": row.get("av_scan_result_text")}


#: On its server and unreadable there (``lib.integrity.DAMAGED_STATE``) - :func:`_on_server` says it.
DAMAGED = integrity.DAMAGED_STATE
#: How a run that did not finish ends (``lib.integrity.RESTORE_PHASES``).
FAILED_PHASES = ("error", "refused")
#: A reason is shown whole in the opened row; a run's error can carry a driver's whole message.
REASON_LIMIT = 400


def _short(text: Any) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= REASON_LIMIT else text[:REASON_LIMIT - 3] + "..."


def restore_outcome(*, action: Any, phase: Any, chain_result: Any = None, chain_error: Any = "",
                    run_error: Any = "", applied: bool | None = None) -> dict:
    """What happened to ONE file in the restore that used it last, in words (0.39.0).

    ``applied``: whether that run applied the file (``BackupCatalogStore.applied_by_its_run``). A file it copied
    and never applied - the run failed before it, passed it over, or left it out of its line - is ``copied, not
    restored``, with why: a run failed before its first RESTORE and 239 files read *restore fail*, though not
    one of them was restored. ``None`` where it is not known: read by the run and the line.

    The page once showed a log as ``error``: the run it was in had stopped at its first file - a
    lockdown refused the full's REPLACE - and never reached this log, whose copy was proven. The run's
    phase is not the file's: a file reads done, or fail with its reason - and the reason says where the
    file stood in that run, read from its line of the chain (``restore_chain_files``): it failed
    itself, went in before the run failed, was never reached, or was passed over. ``{"state": done |
    fail | skipped | running, "label", "reason"}``.
    """
    run_error, chain_error = _short(run_error), _short(chain_error)
    if action != integrity.ACTION_COPY_ONLY and applied is False and phase in ("done", *FAILED_PHASES):
        return {"state": "copied", "label": "copied, not restored", "reason": _not_applied(phase, chain_result,
                                                                                          chain_error, run_error)}
    if action == integrity.ACTION_COPY_ONLY:
        if phase in ("done", "copied"):
            return {"state": "done", "label": "copy done", "reason": ""}
        if phase in FAILED_PHASES:
            return {"state": "fail", "label": "copy fail", "reason": run_error or "no reason was recorded"}
        return {"state": "running", "label": "copy running", "reason": ""}
    if phase == "done":
        if chain_result == "skipped":
            # A log the restore passed over and still reached its end (SQL Server's 4326 / 4305).
            return {"state": "skipped", "label": "skipped",
                    "reason": chain_error or "passed over; the restore reached its end"}
        return {"state": "done", "label": "restore done", "reason": ""}
    if phase in FAILED_PHASES:
        if chain_result == "failed":
            reason = chain_error or run_error
        elif chain_result == "applied" or applied:
            reason = "this file went in; the restore failed after it - " + run_error
        elif chain_result == "planned":
            reason = "the restore stopped before this file - " + run_error
        elif chain_result == "skipped":
            reason = f"this file was passed over ({chain_error}); the restore failed - {run_error}"
        else:
            reason = run_error
        return {"state": "fail", "label": "restore fail",
                "reason": reason.rstrip(" -") or "no reason was recorded"}
    return {"state": "running", "label": "restore running", "reason": ""}


def _not_applied(phase: Any, chain_result: Any, chain_error: str, run_error: str) -> str:
    """Why a file a restore copied was not restored by it."""
    failed = f" - {run_error}" if phase in FAILED_PHASES and run_error else ""
    if chain_result == "failed":
        return f"its own restore failed - {chain_error or run_error or 'no reason was recorded'}"
    if chain_result == "skipped":
        return f"passed over ({chain_error or 'the engine had nothing to apply from it'})" + failed
    if chain_result == "planned":
        return "the restore stopped before this file" + failed
    return "no line of the restore's chain carried it" + failed


def _restored_ok(row: dict) -> bool:
    return (row.get("verdict") in integrity.PROVEN_VERDICTS and row.get("action") == "restore"
            and row.get("run_phase") == "done" and bool(row.get("applied")))


def _restore(row: dict) -> dict:
    """One restore or copy of a file, as the row carries it."""
    return {
        "at": row.get("run_started_at"),
        "action": row.get("action"),
        "restoreId": row.get("restore_id") or "",
        "phase": row.get("run_phase"),
        "pointInTime": row.get("point_in_time"),
        "source": row.get("source_server_id"),
        "target": row.get("target_server_id"),
        "verdict": row.get("verdict"),
        "proven": row.get("verdict") in integrity.PROVEN_VERDICTS,
        "attempts": row.get("copy_attempts"),
        "maxRetry": row.get("copy_max_retry"),
        "sha256SourceBefore": row.get("checksum_source_before_copy"),
        "sha256TargetAfter": row.get("checksum_target_after_copy"),
        "sourceOnDisk": _flag(row.get("source_on_disk")),
        "sourceMatches": _flag(row.get("source_checksum_matches")),
        "targetOnDisk": _flag(row.get("target_on_disk")),
        "targetMatches": _flag(row.get("target_checksum_matches")),
        "sourcePath": row.get("source_host_path") or row.get("source_path") or "",
        "targetPath": row.get("target_host_path") or row.get("target_path") or "",
        "testedOk": _restored_ok(row),
        # Whether the run applied the file; null on a row read without it.
        "applied": None if row.get("applied") is None else bool(row.get("applied")),
        "refusedReason": row.get("refused_reason") or "",
    }


def _base(path: str) -> str:
    return str(path or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def load_repository(catalog: Any, backup_rows: list[dict]) -> dict[int, dict]:
    """What the repository holds of each backup row that went there (0.37.0: encrypted or not, with
    which key, until when; the checksum and bytes before and after encryption; the three files of one
    FULL as one backup): ``{file_id: repository facts}``, read in a few queries for the whole page. A
    row no offload took has none."""
    from dbabrain.db.repository_encryption_store import RepositoryEncryptionStore

    ids = [int(r["file_id"]) for r in backup_rows if r.get("offload_state") or r.get("offload_path")]
    if not ids:
        return {}
    members = catalog.offload_members_of(ids)
    store = RepositoryEncryptionStore(catalog.target)
    sealed = store.files_of_many(ids)
    # Every generation: a file names the key_id it was encrypted under, which may be a retired row.
    keys = {int(k["key_id"]): k for k in store.keys(include_retired=True)}
    by_id = {int(r["file_id"]): r for r in backup_rows}
    return {fid: repository_facts(by_id[fid], members.get(fid, []), sealed.get(fid, []), keys) for fid in ids}


def load_signatures(catalog: Any, backup_rows: list[dict]) -> dict[str, Any]:
    """Which of ``backup_rows`` a restore would refuse (rule R61): ``{"refused": {file_id: {"state", "reason"}},
    "unread": why or None}``. Each file as a restore reads it - its row, its late checksum, each correction, and its
    repository copy's place where it has one (``file_verdicts``' ``read_from``). A node that holds no data key cannot
    read them: said once, as ``unread``, and no row is marked."""
    from dbabrain.db import data_signing

    read_from = {int(row["file_id"]): str(row.get("offload_server_id") or row.get("server_id") or "")
                 for row in backup_rows if row.get("file_id") is not None}
    if catalog is None or not read_from:
        return {"refused": {}, "unread": None}
    try:
        verdicts = catalog.file_verdicts(read_from, read_from=read_from)
    except data_signing.NoDataKey as exc:
        return {"refused": {}, "unread": str(exc)}
    return {"refused": {file_id: {"state": verdict.state, "reason": verdict.reason}
                        for file_id, verdict in verdicts.items() if not verdict.ok}, "unread": None}


def repository_facts(row: dict, members: list[dict], sealed: list[dict], keys: dict[int, dict]) -> dict:
    """One backup's repository copy, file by file: on the server (bytes, sha256 before the copy) ->
    on the repository (bytes, sha256 after) -> encrypted (the .age file's bytes and sha256, its key and
    the moment that key stops encrypting, proven, the plain file removed there)."""
    by_plain = {str(f.get("plain_path") or ""): f for f in sealed}
    files = []
    for m in members:
        target = str(m.get("target_path") or "")
        age = by_plain.pop(target, None)
        key = keys.get(int(age["key_id"])) if age else None
        files.append({
            "name": _base(target or m.get("source_path") or ""),
            "serverPath": m.get("source_host_path") or m.get("source_path") or "",
            "bytes": m.get("size_source_bytes"), "sha256": m.get("checksum_source_before_copy"),
            "repoPath": target, "repoBytes": m.get("size_target_bytes") if m.get("size_target_bytes") is not None
            else m.get("size_source_bytes"),
            "repoSha256": m.get("checksum_target_after_copy"),
            # The copy's own start and end (its attempts'); null for a copy made before they were read
            # here - never the run's end, which comes after the verify.
            "copyStartedAt": m.get("copy_started_at"), "copiedAt": m.get("copy_ended_at"),
            "age": _age(age, key),
        })
    # An encrypted file whose copy row is not among the newest proven ones: shown, never dropped.
    for age in by_plain.values():
        key = keys.get(int(age["key_id"]))
        files.append({"name": _base(age.get("plain_path")), "serverPath": "", "bytes": age.get("plain_size_bytes"),
                      "sha256": age.get("plain_sha256"), "repoPath": age.get("plain_path"),
                      "repoBytes": age.get("plain_size_bytes"), "repoSha256": age.get("plain_sha256"),
                      "copyStartedAt": None, "copiedAt": None, "age": _age(age, key)})
    proven = [f for f in files if f["age"] and f["age"]["provenAt"]]
    return {
        "server": row.get("offload_server_id") or "", "state": row.get("offload_state") or "",
        "path": row.get("offload_path") or "", "verifiedAt": row.get("offload_verified_at"),
        "expiredAt": row.get("offload_expired_at"), "error": row.get("offload_error") or "",
        "files": files, "encrypted": len(proven), "total": len(files),
        # The moments of the copy's life, for the row's timeline: when the first file's copy began,
        # and - once EVERY file of the backup has reached it - when the last one was copied,
        # encrypted, proven, and had no plain file left there. Null while one file has not.
        "copyStartedAt": min((f["copyStartedAt"] for f in files if f["copyStartedAt"]), default=None),
        "copiedAt": _when_all(f["copiedAt"] for f in files),
        "encryptedAt": _when_all((f["age"] or {}).get("encryptedAt") for f in files),
        "provenAt": _when_all((f["age"] or {}).get("provenAt") for f in files),
        "plainGoneAt": _when_all((f["age"] or {}).get("plainRemovedAt") for f in files),
        "keys": sorted({f["age"]["keyId"] for f in files if f["age"]}),
        "keyUntil": min((f["age"]["keyUntil"] for f in files if f["age"] and f["age"]["keyUntil"]), default=None),
    }


def _when_all(moments) -> str | None:
    """The latest of ``moments`` when every one is there - the instant the last file got there; else
    ``None``: a backup is copied, encrypted or proven only once all its files are."""
    values = [str(m) if m else "" for m in moments]
    return max(values) if values and all(values) else None


def _age(age: dict | None, key: dict | None) -> dict | None:
    if not age:
        return None
    return {"path": age.get("encrypted_path"), "bytes": age.get("encrypted_size_bytes"),
            "sha256": age.get("encrypted_sha256"), "keyId": int(age["key_id"]),
            "keyUntil": (key or {}).get("encrypt_until"), "algorithm": age.get("algorithm") or "",
            "encryptedAt": age.get("encrypted_at"), "provenAt": age.get("proven_at"),
            "plainRemovedAt": age.get("plain_deleted_at")}


def _on_server(row: dict) -> dict:
    """Where the backup stands on its own server: there, deleted after its repository copy was
    verified (when), only the manifest the next incremental reads, gone without a release - or there
    and unreadable.

    ``damaged``: the catalog's ``state`` when its server could not read the file's bytes - a bad block, a CRC
    error (``damaged_at`` / ``damaged_why``). It is on disk, so until 2.4 this read ``present``: a LOG on a
    failing disk showed *still there* on the backup page and counted as restorable to the chain cards and the
    restore calendar, which all ask :func:`_can_be_had`. The one place the state is read, so every page says
    it alike."""
    from dbabrain.db.backup_catalog import MANIFEST_KEPT

    if row.get("source_deleted_at"):
        return {"state": "released", "at": row.get("source_deleted_at")}
    if row.get("pruned_by") == MANIFEST_KEPT:
        return {"state": "manifest_only", "at": None}
    if _flag(row.get("on_disk")) is False:
        return {"state": "pruned" if row.get("state") == "pruned" else "missing", "at": None,
                "by": row.get("pruned_by") or ""}
    if row.get("state") == DAMAGED:
        return {"state": DAMAGED, "at": row.get("damaged_at"), "why": str(row.get("damaged_why") or "")}
    return {"state": "present", "at": None}


def _gap_said(lost: dict, bases: list[dict]) -> str:
    """The window a lost log breaks - from its start to the next full or differential - in the words the backup's
    own message uses (``lib.integrity.chain_gap_said``); empty for a full or a differential, which breaks none."""
    gap = integrity.chain_gap({**lost, "backup_ended_at": lost.get("ended_at")},
                              [{**b, "backup_ended_at": b.get("ended_at")} for b in bases])
    return integrity.chain_gap_said(gap) if gap else ""


def damaged_breaks(damaged: list[position_chain.Damage], retention: list[dict], *, now: int) -> list[dict]:
    """The damaged files of one server that hold its verdict CRITICAL: those no verified repository copy carries
    whose broken window still lies inside their entry's restore window.

    ``damaged``: each file and what its loss breaks, as the restore's own procedure says it
    (``lib.restore.position_chain.damage``); ``retention``: ``retention_by_entry`` - each entry's
    ``pitr_reach_seconds``, the reach a restore of it is promised; ``now``: epoch seconds.

    A lost log breaks its chain from its own start to the next full or differential (``lib.integrity.chain_gap``):
    inside while that next base began within the reach, or none has yet. A damaged full or differential breaks no log
    chain - its own moment is the window. An entry that states no reach keeps its damaged files inside, said so: no
    window is guessed for it. A file whose window has left the reach is history - the backup page still says DAMAGED.
    Each answer: the file, its database and type, when and why, the window's sentence, and ``reach`` (None unstated)."""
    reach = {str(row.get("backup_id") or ""): coerce.as_optional_int(row.get("pitr_reach_seconds"))
             for row in retention or ()}
    out: list[dict] = []
    for lost in damaged:
        row, gap = lost.row, lost.gap
        if str(row.get("offload_state") or "").lower() == "verified":
            continue
        if lost.whole:
            continue    # a log that held no change, or whose changes other logs carry: nothing is lost
        if gap is not None:
            end = gap.get("next_base_started_at")
        else:
            end = row.get("backup_started_at") or row.get("backup_ended_at") or row.get("created_at")
        seconds = reach.get(str(row.get("backup_id") or ""))
        moment = coerce.as_utc_datetime(end.isoformat() if hasattr(end, "isoformat") else end) if end else None
        if (gap is not None and end is None) or seconds is None or moment is None:
            inside = True
        else:
            inside = moment.timestamp() >= now - seconds
        if inside:
            out.append({"file": str(row.get("file_name") or ""), "database": str(row.get("database_name") or ""),
                        "type": str(row.get("file_type") or ""), "at": row.get("damaged_at"),
                        "why": str(row.get("damaged_why") or ""), "gap": integrity.chain_gap_said(gap) if gap else "",
                        "reach": seconds})
    return out


def load_damaged(catalog: Any, damaged: list[dict], *, retention: list[dict], now: int) -> list[dict]:
    """:func:`damaged_breaks` for one server's damaged files (``BackupCatalogStore.damaged_files`` names them), per
    engine from the rows and runs a restore of it is planned from. Nothing read when the server has none, which is
    every server but a few."""
    found: list[position_chain.Damage] = []
    for server_id, engine in sorted({(str(row.get("server_id") or ""), str(row.get("engine") or "")) for row in damaged}):
        rows, runs = catalog.position_rows(server_id=server_id, engine=engine)
        found += position_chain.damage([row["file_id"] for row in damaged if (row["server_id"], row["engine"])
                                        == (server_id, engine)], rows, runs)
    return damaged_breaks(found, retention, now=now)


def is_damaged(row: dict) -> bool:
    """The file's server cannot read it (:func:`_on_server`)."""
    return _on_server(row)["state"] == DAMAGED


# --------------------------------------------------------------------------- #
# A file's restore chain (0.38.0)
# --------------------------------------------------------------------------- #
# Whether the full, diff and log chain a file needs can be had. A log alone restores nothing: what a
# restore to its end reads is a full, the differential or incrementals it names, and every log since.
# The catalog holds each of them with its numbers, so the page can name them and say where each is -
# on the repository, on the server, or nowhere.
#
# Not by the row's recorded link (`chain_parent_file_id`): that link was written as "the newest full
# still on the server", and a full released to the repository is no longer that - on the estate every
# log after a release pointed at an older full, or at none (see `chain_rows`). And never by the order
# the files ended in: time only picks which full a chain is read from; the chain itself is the
# engine's numbers.
def _level(row: dict) -> str:
    return integrity.LEVEL_OF_FILE_TYPE.get(str(row.get("file_type") or "").upper(), "")


def _moment(row: dict) -> tuple[str, int]:
    """When a file ended and its id - which files are candidates, the id breaking a tie."""
    return str(row.get("ended_at") or row.get("backup_ended_at") or row.get("created_at") or ""), int(row["file_id"])


def _of(row: dict) -> tuple[str, str]:
    return str(row.get("server_id") or ""), str(row.get("database_name") or "")


def _base_full(row: dict, fulls: list[dict]) -> dict | None:
    """The newest of ``fulls`` (one database's, oldest first) that ended before ``row`` did."""
    at = _moment(row)
    earlier = [f for f in fulls if _moment(f) < at]
    return earlier[-1] if earlier else None


def _incremental(row: dict) -> bool:
    """A diff of an engine whose incrementals build one on another - it restores onto the backup it names,
    which may lie before the newest full."""
    return _level(row) == "diff" and str(row.get("engine") or "").lower() != "sqlserver"


class ChainRowsOnce:
    """A catalog whose ``chain_rows`` are read from the store once for a server, whole, and handed out from there.

    The fleet's two pages read them three times: every level for the calendars, then the fulls and what came after a base
    for the files' chains, and again for the logs' - 480,000 rows of 27 columns in a build, two fifths of what it decoded.
    Every other question goes to the catalog. Made for one page and dropped with it: the rows of every server are held."""

    def __init__(self, catalog: Any) -> None:
        self._catalog = catalog
        self._whole: dict[str, list[dict]] = {}

    def __getattr__(self, name: str) -> Any:
        return getattr(self._catalog, name)

    def chain_rows(self, server_id: str, *, levels: tuple[str, ...], since: str = "") -> list[dict]:
        """``BackupCatalogStore.chain_rows``: the same rows in the same order."""
        if server_id not in self._whole:
            self._whole[server_id] = self._catalog.chain_rows(server_id, levels=("full", "diff", "log"))
        # Without its Z a moment of a whole second sorts before the same second's fraction, as the store sorts them.
        after = since.rstrip("Z")
        return [row for row in self._whole[server_id] if _level(row) in levels
                and (not since or str(row["ended_at"]).rstrip("Z") >= after)]


def load_chains(catalog: Any, backup_rows: list[dict], *, limit: int | None = None) -> dict[int, dict]:
    """``{file_id: chain}`` for the diff and log rows a page shows (:func:`build_chains`): per server,
    its fulls, then every diff and log since the oldest full one of those rows builds on - for an
    incremental, since its database's oldest full: the backup it names may lie before the newest one, and
    one not loaded would read as not in the catalog."""
    wanted = [r for r in backup_rows[:limit or catalog_rows()] if _level(r) in ("diff", "log")]
    chains: dict[int, dict] = {}
    for server_id in sorted({_of(r)[0] for r in wanted}):
        rows = [r for r in wanted if _of(r)[0] == server_id]
        fulls = catalog.chain_rows(server_id, levels=("full",))
        by_db: dict[tuple[str, str], list[dict]] = {}
        for full in fulls:
            by_db.setdefault(_of(full), []).append(full)
        bases = []
        for r in rows:
            own = by_db.get(_of(r), [])
            oldest = own[:1] if own and _moment(own[0]) < _moment(r) else []
            base = (oldest[0] if oldest else None) if _incremental(r) else _base_full(r, own)
            if base:
                bases.append(base)
        rest = (catalog.chain_rows(server_id, levels=("diff", "log"), since=min(_moment(b)[0] for b in bases))
                if bases else [])
        chains.update(build_chains(rows, [*fulls, *rest]))
    return chains


def _link(row: dict) -> dict:
    return {"type": row.get("file_type"), "name": row.get("file_name"), "at": _moment(row)[0],
            "repo": row.get("offload_state") or "", "repoServer": row.get("offload_server_id") or "",
            "onServer": _on_server(row)["state"], "deletedAt": row.get("source_deleted_at")}


def _can_be_had(row: dict) -> bool:
    """A restore can read the file: its repository copy is verified, or it is still on its server."""
    return row.get("offload_state") == "verified" or _on_server(row)["state"] == "present"


#: The key a run's other pieces ride on in its one row (:func:`_runs_as_one`) - every one must be had for its chain.
PIECES = "_pieces"


def _runs_as_one(rows: list[dict]) -> list[dict]:
    """An Oracle group's level 0 and 1 pieces as one row per run: its newest piece, carrying the run's numbers
    (``chain_coordinates.backup_of``) and every piece under :data:`PIECES`. Read from one piece, a level 0 was the
    one with no SCN, and every log after it was said to have no place."""
    by_run: dict[tuple[str, Any], list[dict]] = {}
    for row in rows:
        by_run.setdefault((str(row.get("file_type") or "").upper(), row.get("backup_run_id")
                           if row.get("backup_run_id") is not None else ("file", row["file_id"])), []).append(row)
    out = []
    for members in by_run.values():
        if len(members) == 1:
            out.append(members[0])
            continue
        backup = coords.backup_of("oracle", [_coords(row) for row in members])
        newest = max(members, key=_moment)
        out.append({**newest, PIECES: members,
                    **{name: (str(value) if value is not None else None) for name, value in
                       (("chain_checkpoint", backup.checkpoint), ("chain_diff_base", backup.diff_base),
                        ("chain_timeline", backup.timeline))}})
    return sorted(out, key=_moment)


def build_chains(backup_rows: list[dict], chain_rows: list[dict]) -> dict[int, dict]:
    """For each diff or log among ``backup_rows``: the files a restore to its end reads, and whether
    every one can be had. ``chain_rows``: ``BackupCatalogStore.chain_rows`` - the fulls, diffs and
    logs of the same servers, oldest first.

    **Read by the engine's numbers only - never by the order the files ended in**, for Oracle, PostgreSQL
    and SQL Server alike, with no fallback. :func:`dbabrain.lib.chain_coordinates.restore_set` - the rule
    the restore page and the restore planner read by (2.1.0): a diff onto the base its numbers name, the
    logs walked from the base's point while each begins where the one before ended. Time only picks the
    full a log's chain is read from - the newest of the same database on the same server that ended before
    the file - and which files are candidates; the chain is then proven by the numbers, or it is not
    complete.

    A gap is said (``broken``) and the chain is not complete. So is a file the chain needs that carries
    none of the numbers its place needs - a full with no roll-forward point, a log with no range: the chain
    stops where the numbers stop, and ``broken`` names it ("X has no LSN in the catalog"). A diff naming no
    base, or a base the catalog does not hold, has no chain, and ``note`` says why by name. ``readBy`` is
    always the engine's word (LSN, WAL position, SCN). A SQL Server log ending where its chain ends - a
    database idle since (2.3, ``chain_coordinates.still``) - is never applied: its chain is the files before
    it, and its note says why."""
    groups: dict[tuple[str, str], dict[str, list[dict]]] = {}
    for row in chain_rows:
        if _level(row) in ("full", "diff", "log"):
            groups.setdefault(_of(row), {"full": [], "diff": [], "log": []})[_level(row)].append(row)
    for group in groups.values():
        for rows in group.values():
            rows.sort(key=_moment)
        if any(str(row.get("engine") or "").lower() == "oracle" for rows in group.values() for row in rows):
            group["full"], group["diff"] = _runs_as_one(group["full"]), _runs_as_one(group["diff"])

    chains: dict[int, dict] = {}
    between: dict[tuple[str, str], dict[str, Any]] = {}
    for row in backup_rows:
        level = _level(row)
        if level not in ("diff", "log"):
            continue
        file_id, group = int(row["file_id"]), groups.get(_of(row), {"full": [], "diff": [], "log": []})
        full = _base_full(row, group["full"])
        engine = str(row.get("engine") or (full or {}).get("engine") or "").lower()
        word = coords.WORD.get(engine, "position")
        if full is None:
            chains[file_id] = _no_chain(row, word, "the catalog holds no full backup of this database taken before "
                                                   "this file")
            continue
        # A piece of a level 1 run is read as its run: the run's numbers, not the piece's.
        standing = next((d for d in group["diff"] for piece in (d.get(PIECES) or ())
                         if int(piece["file_id"]) == file_id), row) if level == "diff" else row
        if level == "log" and _of(row) not in between:
            between[_of(row)] = _candidates(group)
        full, diffs, logs, broken, note = _by_coordinates(standing, level, full, group, engine=engine,
                                                          cumulative=engine == "sqlserver",
                                                          between=between.get(_of(row)))
        if full is None:
            chains[file_id] = _no_chain(row, word, note)
            continue
        # Every piece of a run that is one backup must be had, not only the one that stands for it.
        needed = [piece for r in [full, *diffs, *logs] for piece in (r.get(PIECES) or [r])]
        gone = [r for r in needed if not _can_be_had(r)]
        damaged = [r for r in gone if is_damaged(r)]
        chains[file_id] = {
            "full": _link(full), "diffs": [_link(d) for d in diffs],
            "logs": ({"count": len(logs), "from": _moment(logs[0])[0], "to": _moment(logs[-1])[0],
                      "onRepository": sum(1 for r in logs if r.get("offload_state") == "verified"),
                      "onServer": sum(1 for r in logs if _on_server(r)["state"] == "present")} if logs else None),
            "onRepository": all(r.get("offload_state") == "verified" for r in needed),
            "complete": not gone and not broken,
            "missing": [str(r.get("file_name")) for r in gone[:5]], "missingCount": len(gone), "note": note,
            # The files of it its server can no longer read and no verified repository copy carries: the chain is
            # broken at the first, said with the host's words rather than as merely incomplete.
            "damaged": [{"name": str(r.get("file_name")), "at": r.get("damaged_at"),
                         "why": str(r.get("damaged_why") or ""),
                         "gap": _gap_said(r, [*group["full"], *group["diff"]])} for r in damaged[:5]],
            # The numbers the chain was read by - always the engine's own - and where they stop, said.
            "readBy": word, "broken": broken,
            # The file itself is nowhere any more - a chain its retention swept, which is history, not
            # an alarm. The alarm is a file still kept whose chain lacks a piece.
            "selfGone": not _can_be_had(row),
        }
    return chains


def _no_chain(row: dict, word: str, note: str) -> dict:
    """A diff or log no chain can be read for - ``note`` says why, by name."""
    return {"full": None, "diffs": [], "logs": None, "complete": False, "onRepository": False, "missing": [],
            "missingCount": 0, "selfGone": not _can_be_had(row), "note": note, "readBy": word, "broken": ""}


def _coords(row: dict) -> coords.Coordinates:
    return coords.of(row)


#: The files named where a chain stops for want of numbers; the rest are counted.
UNPLACED_NAMED = 5


def _without_numbers(rows: tuple | list, word: str) -> str:
    """"X has no LSN in the catalog" - the files a chain stops at for want of their numbers, by name."""
    names = [str(r.get("file_name")) for r in rows]
    shown = ", ".join(names[:UNPLACED_NAMED]) + (f" and {len(names) - UNPLACED_NAMED} more"
                                                  if len(names) > UNPLACED_NAMED else "")
    return f"{shown} {'has' if len(names) == 1 else 'have'} no {word} in the catalog"


def _candidates(group: dict[str, list[dict]]) -> dict[str, Any]:
    """What every log of one database picks its candidates from, worked out once for the database: the moment
    of each diff and of each log that has a place, beside the lists - which are sorted by those moments, so
    "the files between the full and this log" is one cut of a list, the very rows comparing each file's
    moment gave - and each log with its numbers, as ``restore_set`` takes them.

    Until then a log compared its moment with every file of its database: a page of 500 logs over a database of
    36,000 files made 18 million comparisons and read the same numbers a million times - 20 seconds of one
    server's page, and more with every backup taken. Only the candidates are picked here; the chain is still
    read by the engine's numbers."""
    logs = [entry for entry in group["log"] if not coords.no_place(entry.get("file_type"), entry.get("file_name"))]
    places: dict[int, list[int]] = {}
    for index, entry in enumerate(logs):
        places.setdefault(int(entry["file_id"]), []).append(index)
    return {"diff_at": [_moment(d) for d in group["diff"]], "log_at": [_moment(entry) for entry in logs],
            "logs": [(entry, _coords(entry), True) for entry in logs], "places": places}


def _by_coordinates(row: dict, level: str, full: dict, group: dict[str, list[dict]], *, engine: str,
                    cumulative: bool, between: dict[str, Any] | None
                    ) -> tuple[dict | None, list[dict], list[dict], str, str]:
    """``(full, diffs, logs, broken, note)`` of ``row``'s chain read by its engine's numbers only
    (:func:`dbabrain.lib.chain_coordinates.restore_set` - one rule with the restore page and the planner: never by
    the order the files ended in, and never falling back to it). ``full`` is the candidate a log's chain is read
    from - the newest full before it. The answer's ``full`` is ``None`` when no chain can be read
    - a diff naming no base or one the catalog does not hold, a file that is no WAL segment - and ``note``
    says why, by name. A file the chain needs with no numbers ends it: ``broken`` names it. ``between``:
    :func:`_candidates` of a log's database; a diff, which follows the bases it names, reads none."""
    word = coords.WORD.get(engine, "position")
    name = str(row.get("file_name"))
    at, since = _moment(row), _moment(full)
    if level == "diff":
        # A diff restores onto the base it names, wherever that lies in time: a SQL Server differential onto
        # its full, an incremental onto the backup before it - followed back to a full.
        lineage, current = [row], row
        while True:
            earlier = sorted([r for r in (group["full"] if cumulative else group["full"] + group["diff"])
                              if _moment(r) < _moment(current)], key=_moment)
            parent, why = coords.named_parent(engine, _coords(current), [(r, _coords(r)) for r in earlier])
            if parent is None:
                return None, [], [], "", f"read by {word}: no base for {current.get('file_name')} - {why}"
            if _level(parent) == "full":
                return parent, ([] if cumulative else lineage[:-1]) + [row], [], "", ""
            lineage.insert(0, parent)
            current = parent
    if coords.no_place(row.get("file_type"), row.get("file_name")):
        return None, [], [], "", f"read by {word}: {name} is no WAL segment - it has no place in a chain"
    # The diffs after the full and before this log; the logs after the full up to this log's moment (:func:`_candidates`).
    diffs = group["diff"][bisect_right(between["diff_at"], since):bisect_left(between["diff_at"], at)]
    first, last = bisect_right(between["log_at"], since), bisect_right(between["log_at"], at)
    logs = between["logs"][first:last]
    own = int(row["file_id"])
    if not any(first <= index < last for index in between["places"].get(own, ())):
        logs.append((row, _coords(row), True))
    found = coords.restore_set(engine, (full, _coords(full)), [(d, _coords(d)) for d in diffs], logs,
                               cumulative=cumulative, through=lambda item: int(item["file_id"]) == own)
    notes = [f"{item.get('file_name')} passed over: {why}" for item, why in found.passed]
    if any(int(item["file_id"]) == int(row["file_id"]) for item in found.still):
        # A log ending where the chain ends (2.3): never applied - its moment is restored by what comes before it.
        before = (found.logs or found.diffs or (full,))[-1]
        notes.append(f"{name} ends at the {word} {before.get('file_name')} ends at "
                     f"({_coords(row).last}): nothing was written after it until this log was taken - never applied")
    note = "; ".join(notes)
    if found.reached:
        return full, list(found.diffs), list(found.logs), "", note
    walked = list(found.logs)
    after = walked[-1].get("file_name") if walked else (found.diffs[-1] if found.diffs else full).get("file_name")
    nxt = (f" - the next begins at {word} {_coords(found.stopped).first} ({found.stopped.get('file_name')})"
           if found.stopped is not None and _coords(found.stopped).is_log else "")
    if found.why == "unplaced":
        # Where the numbers stop, the chain stops: the files that carry none are named, never placed by their
        # time. Diffs naming no base are in the note already, as passed over.
        passed = {id(item) for item, _why in found.passed}
        blank = [r for r in found.unplaced if id(r) not in passed] or list(found.unplaced)
        if found.end is None:
            broken = f"{_without_numbers(blank, word)} - no log can be placed after {after}"
        else:
            broken = f"the chain stops after {after} at {word} {found.end}{nxt}: {_without_numbers(blank, word)}"
    elif found.why == "gap" and engine == "oracle" and walked and _coords(walked[-1]).has_sequence:
        # A thread's next log is its next sequence: the one missing is named by it.
        tip = _coords(walked[-1])
        broken = (f"a log is missing after {after}: none of redo thread {coords.thread_of(engine, tip)} carries "
                  f"sequence {tip.seq_last + 1}{nxt}")
    elif found.why == "gap":
        broken = f"a log is missing after {after}: none begins at {word} {found.end}{nxt}"
    elif found.why == "none":
        broken = f"a log is missing after {after}: none holds its {word} {found.end}{nxt}"
    else:
        broken = f"this file does not continue the chain from {after} (another timeline, or a log already in it)"
    return full, list(found.diffs), [*walked, row], f"read by {word}: {broken}", note


def build_files(backup_rows: list[dict], restore_rows: list[dict], *, server_id: str,
                repository: dict[int, dict] | None = None, chains: dict[int, dict] | None = None,
                limit: int | None = None, signatures: dict[str, Any] | None = None, counted: dict[str, int] | None = None) -> dict:
    """``backup_rows``: ``BackupCatalogStore.server_backup_files`` (or :func:`load_server_files`, with ``counted``); ``restore_rows``:
    ``server_restore_files`` - both newest first already; ``repository``: :func:`load_repository`;
    ``chains``: :func:`load_chains`; ``signatures``: :func:`load_signatures`."""
    limit = limit or catalog_rows()
    repository = repository or {}
    chains = chains or {}
    refused_rows = (signatures or {}).get("refused") or {}
    by_id: dict[int, list[dict]] = {}
    by_name: dict[str, list[dict]] = {}
    for row in restore_rows:
        if row.get("source_server_id") != server_id:
            continue
        if row.get("file_id") is not None:
            by_id.setdefault(int(row["file_id"]), []).append(row)
        else:
            by_name.setdefault(str(row.get("file_name") or ""), []).append(row)

    files: list[dict] = []
    attached: set[int] = set()
    for row in backup_rows[:limit]:
        restores = by_id.get(int(row["file_id"]), []) + by_name.get(str(row.get("file_name") or ""), [])
        restores.sort(key=lambda r: str(r.get("run_started_at") or ""), reverse=True)
        attached.update(int(r["run_file_id"]) for r in restores)
        files.append({
            "kind": "backup",
            "at": row.get("backup_ended_at") or row.get("created_at"),
            # When the engine began writing it - the first moment of the row's timeline.
            "startedAt": row.get("backup_started_at"),
            "server": row.get("server_id"),
            "database": row.get("database_name") or "",
            "type": row.get("file_type"),
            "name": row.get("file_name"),
            "sizeBytes": row.get("size_bytes"),
            "sha256": row.get("checksum_after_backup"),
            "engineVerify": row.get("engine_verify") or "not_run",
            "engineVerifyText": row.get("engine_verify_text") or "",
            "verdict": row.get("verdict"),
            # What the backup script wrote it with; null for a file it did not say about (written
            # before 0.34.0, or catalogued by catalog-backfill) - shown as such, never as "no".
            "encrypted": _flag(row.get("encrypted")),
            "onDisk": _flag(row.get("on_disk")),
            "checksumMatches": _flag(row.get("checksum_matches")),
            "lastChecked": row.get("last_checked_at"),
            "virus": _virus(row),
            "path": row.get("host_path") or row.get("file_path") or "",
            "container": row.get("container_name") or "",
            # Counted by the store over every restore, not only the rows read here: every copy of it (said
            # "copied", not "used"), and the restores that applied it.
            "usedCount": int(row.get("used_count") or 0),
            "restoredOk": int(row.get("restored_ok_count") or 0),
            # The restores that used it, by how they ended (0.39.0): done and fail.
            "restoreDone": int(row.get("restore_done_count") or 0),
            "restoreFail": int(row.get("restore_fail_count") or 0),
            # The file's own mark, written by every restore that used it: when, onto which target,
            # the run's result, this file's copy verdict - and what happened to this file in it.
            "mark": ({"at": row.get("last_restore_at"), "action": row.get("last_restore_action"),
                      "target": row.get("last_restore_target_server_id"),
                      "result": row.get("last_restore_result"), "verdict": row.get("last_restore_verdict"),
                      "outcome": restore_outcome(action=row.get("last_restore_action"),
                                                 phase=row.get("last_restore_result"),
                                                 chain_result=row.get("last_chain_result"),
                                                 chain_error=row.get("last_chain_error"),
                                                 run_error=row.get("last_run_error"),
                                                 # A mark written before 2.7 may name a run that only copied it.
                                                 applied=bool(row.get("last_applied")))}
                     if row.get("last_restore_run_id") is not None else None),
            "lastRestore": _restore(restores[0]) if restores else None,
            "repo": repository.get(int(row["file_id"])),
            "onServer": _on_server(row),
            # A diff's or a log's restore chain; null on a full, which is its own.
            "chain": chains.get(int(row["file_id"])),
            # Not signed by this node's data key: a restore refuses it - its state and why; null when it is.
            "signature": refused_rows.get(int(row["file_id"])),
        })

    # Restores of another server's files onto this one, and this server's files that no catalogued
    # backup matches - each its own row, so no copy of or onto this server is missing.
    for row in restore_rows[:limit]:
        if int(row["run_file_id"]) in attached:
            continue
        incoming = row.get("target_server_id") == server_id and row.get("source_server_id") != server_id
        # A copy of another server's catalogued backup - read from the repository, which it names as its
        # source - is that backup's: its row carries the mark and the counts (0.41.0). Listed here as a
        # file of its own, each restore from the repository added a row per file under the repository.
        owner = row.get("backup_server_id")
        if not incoming and owner and owner != server_id:
            continue
        restore = _restore(row)
        files.append({
            "kind": "restored_here" if incoming else "restore_out",
            "at": row.get("run_started_at"),
            "server": row.get("source_server_id"),
            "database": row.get("database_name") or "",
            "type": row.get("file_type"),
            "name": row.get("file_name"),
            "sizeBytes": row.get("size_source_bytes") if row.get("size_source_bytes") is not None
            else row.get("size_target_bytes"),
            "sha256": row.get("checksum_after_backup") or row.get("checksum_source_before_copy"),
            "engineVerify": None, "engineVerifyText": "", "verdict": None, "encrypted": None,
            "onDisk": restore["targetOnDisk"] if incoming else restore["sourceOnDisk"],
            "checksumMatches": restore["targetMatches"] if incoming else restore["sourceMatches"],
            "lastChecked": row.get("target_checked_at") if incoming else row.get("source_checked_at"),
            "virus": _virus(row),
            "path": restore["targetPath"] if incoming else restore["sourcePath"],
            "container": "",
            "usedCount": 1,
            "restoredOk": 1 if restore["testedOk"] else 0,
            # Counted only where the run applied it, as the store counts a backup row's.
            "restoreDone": 1 if (restore["action"] == integrity.ACTION_RESTORE and restore["phase"] == "done"
                                 and restore["applied"]) else 0,
            "restoreFail": 1 if (restore["action"] == integrity.ACTION_RESTORE and restore["phase"] in FAILED_PHASES
                                 and restore["applied"]) else 0,
            "mark": {"at": restore["at"], "action": restore["action"], "target": restore["target"],
                     "result": restore["phase"], "verdict": restore["verdict"],
                     "outcome": restore_outcome(action=restore["action"], phase=restore["phase"],
                                                chain_result=row.get("chain_result"),
                                                chain_error=row.get("chain_error"),
                                                run_error=row.get("run_error"), applied=restore["applied"])},
            "lastRestore": restore,
            "repo": None, "onServer": None,
        })

    files.sort(key=lambda f: str(f.get("at") or ""), reverse=True)
    listed = {"logs": sum(1 for row in backup_rows[:limit] if is_log(row))}
    listed["others"] = min(len(backup_rows), limit) - listed["logs"]
    return {**summarize(files, total=len(backup_rows) + len(restore_rows)),
            # Of how many the catalog holds: ``{"logs": [listed, held], "others": [listed, held]}``; null where nobody counted.
            "ofHowMany": {kind: [listed[kind], counted[kind]] for kind in ("others", "logs")} if counted else None,
            "signaturesUnread": (signatures or {}).get("unread")}


def _missing(f: dict) -> bool:
    state = (f.get("onServer") or {}).get("state")
    return state == "missing" if state else f.get("onDisk") is False


def summarize(files: list[dict], *, total: int) -> dict:
    """The table's answer - its rows and the counts its summary line reads. One function for a
    server's table and for the fleet's, so the two pages count alike."""
    seen = {f["type"] for f in files if f.get("type")}
    return {
        "files": files,
        "types": [t for t in integrity.FILE_TYPES if t in seen],
        "kinds": [k for k in KINDS if any(f["kind"] == k for f in files)],
        "servers": sorted({str(f["host"]) for f in files if f.get("host")}),
        "total": total, "shown": len(files),
        "notOk": sum(1 for f in files if f["kind"] == "backup" and f["verdict"] != "ok"),
        "changed": sum(1 for f in files if f["checksumMatches"] is False),
        # Gone from its server without a release or a retention prune: a deleted-as-meant file is not missing.
        "missing": sum(1 for f in files if _missing(f)),
        # On its server and unreadable there - a problem whether or not a repository copy carries it.
        "damaged": sum(1 for f in files if (f.get("onServer") or {}).get("state") == DAMAGED),
        "used": sum(1 for f in files if f["usedCount"]),
        "restoredOk": sum(1 for f in files if f["restoredOk"]),
        "notProven": sum(1 for f in files if f["lastRestore"] and not f["lastRestore"]["proven"]),
        "infected": sum(1 for f in files if f["virus"] and f["virus"]["status"] == "infected"),
        # A catalog row this node's data key does not verify: a restore, a prune and a release refuse it.
        "unsigned": sum(1 for f in files if f.get("signature")),
    }


def build_retention(rows: list[dict], *, now: Any = None) -> list[dict]:
    """Each backup entry's retention and point-in-time reach, as its newest run recorded them:
    ``BackupCatalogStore.retention_by_entry``. The reach is the number an operator means by
    "retention" - the shorter of the base and the log window - printed rather than inferred.

    Where logs of the entry have gone and the oldest one left is nearer than what the entry states - the repository's own
    retention is the shorter - that is the reach. An entry that states nothing and has no log is *not known*, never *no limit*:
    only one that says ``keep`` is kept without a limit."""
    import json
    from datetime import datetime, timezone

    from dbabrain.lib import cleanup_retention

    def seconds_back(moment: Any) -> int | None:
        try:
            at = moment if isinstance(moment, datetime) else datetime.fromisoformat(str(moment).replace("Z", "+00:00"))
        except ValueError:
            return None
        at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
        return max(0, int(((now or datetime.now(timezone.utc)) - at).total_seconds()))

    out = []
    for row in rows:
        try:
            stated = json.loads(row.get("retention_json") or "null")
        except ValueError:
            stated = row.get("retention_json")
        reach = row.get("pitr_reach_seconds")
        states_none = isinstance(stated, dict) and not stated.get("by_type") and stated.get("default_seconds") is None
        said = ("not known: the entry states none" if states_none else "kept, no limit by age") if reach is None else cleanup_retention.describe(int(reach))
        held = seconds_back(row["oldest_log_at"]) if row.get("logs_gone") and row.get("oldest_log_at") else None
        if held is not None and (reach is None or held < int(reach) - 86400):
            reach, said = held, f"{cleanup_retention.describe(held)}, the oldest log that is left"
        out.append({"backupId": row.get("backup_id"), "server": row.get("server_id"), "engine": row.get("engine"),
                    "windows": cleanup_retention.describe_record(stated),
                    "reach": said,
                    "reachSeconds": reach, "since": row.get("started_at")})
    return out


def build_fleet(per_server: dict[str, tuple[list[dict], list[dict]]],
                repository: dict[int, dict] | None = None, chains: dict[int, dict] | None = None,
                *, limit: int | None = None, signatures: dict[str, Any] | None = None) -> dict:
    """Every server's files in one table - the fleet page, ``backup.html``.

    ``per_server``: ``{server_id: (server_backup_files, server_restore_files)}``. Each server's rows
    are its own table's (:func:`build_files`), tagged with the server (``host``), keeping its backups
    and the copies of files no backup recorded. A restore onto a server from another one is left
    out here: it is already on the source's row (the file's mark and its last restore), and listing
    it twice would count one copy as two.
    """
    files: list[dict] = []
    total = 0
    for server_id, (backup_rows, restore_rows) in sorted(per_server.items()):
        table = build_files(backup_rows, restore_rows, server_id=server_id, repository=repository, chains=chains,
                            limit=limit, signatures=signatures)
        total += table["total"]
        files += [{**row, "host": server_id} for row in table["files"] if row["kind"] != "restored_here"]
    files.sort(key=lambda f: str(f.get("at") or ""), reverse=True)
    return {**summarize(files, total=total), "signaturesUnread": (signatures or {}).get("unread")}


def is_log(row: dict) -> bool:
    """A file of the log stream (``LOG`` / ``WAL`` / ``ARCHIVELOG``) - by the catalog's own level map."""
    return integrity.LEVEL_OF_FILE_TYPE.get(str(row.get("file_type") or "").upper()) == "log"


#: What a row carries that the page's script never reads (0.41.0): written once for every file of the
#: fleet, they were a third of an 11.8 MB page. The page's script is the measure - a field it comes
#: to read goes back here by being taken off this list.
_UNREAD_REPO_MEMBER = ("serverPath", "repoPath")
_UNREAD_RESTORE = ("sourcePath", "targetPath", "sha256SourceBefore", "pointInTime", "sourceOnDisk",
                   "sourceMatches", "testedOk")


def for_the_page(table: dict) -> dict:
    """``table`` (:func:`summarize`'s answer) without the fields the page's script never reads."""
    def slim_row(row: dict) -> dict:
        row = dict(row)
        repo = row.get("repo")
        if isinstance(repo, dict) and repo.get("files"):
            row["repo"] = {**repo, "files": [{k: v for k, v in m.items() if k not in _UNREAD_REPO_MEMBER}
                                             for m in repo["files"]]}
        last = row.get("lastRestore")
        if isinstance(last, dict):
            row["lastRestore"] = {k: v for k, v in last.items() if k not in _UNREAD_RESTORE}
        return row
    return {**table, "files": [slim_row(row) for row in table.get("files") or []]}



# --------------------------------------------------------------------------- #
# Recoverability (0.35.0)
# --------------------------------------------------------------------------- #
def _instant(value: Any):
    from datetime import datetime, timezone

    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _drill_ok(run: dict) -> bool:
    """A drill succeeded when it ended ``done`` and no database failed its check."""
    return run.get("phase") == "done" and not int(run.get("databases_failed") or 0)


def build_drills(runs: list[dict], *, now, entries: list[dict] | None = None) -> list[dict]:
    """One row per restore entry from its runs (newest first): last run, last success and how many of the last 7 and 30
    days' runs succeeded. **It judges nothing**: whether a database is proven, and how late a proof may be, is
    ``db.restore_drill``'s to say, per database; an entry is only what was run. ``tier`` is how often the entry says it
    is meant to run.

    ``entries`` are the configured restore entries: an active one never run is listed as such instead of being
    absent, and a run whose entry is gone is ``removed`` - history."""
    from datetime import timedelta

    by_entry: dict[str, list[dict]] = {}
    for run in runs:
        by_entry.setdefault(str(run.get("restore_id") or "(no id)"), []).append(run)
    configured = None if entries is None else {str(e.get("restore_id") or "") for e in entries}
    rows = []
    for restore_id, entry_runs in sorted(by_entry.items()):
        success = next((r for r in entry_runs if _drill_ok(r)), None)

        def rate(days: int) -> tuple[int, int]:
            window = [r for r in entry_runs if (_instant(r.get("started_at")) or now) >= now - timedelta(days=days)]
            return sum(1 for r in window if _drill_ok(r)), len(window)

        ok_7, runs_7 = rate(7)
        ok_30, runs_30 = rate(30)
        last = entry_runs[0]
        rows.append({
            "restore_id": restore_id, "tier": next((r.get("tier") for r in entry_runs if r.get("tier")), None),
            "source": last.get("source_server_id"), "target": last.get("target_server_id"),
            "last_run": last.get("started_at"), "last_phase": last.get("phase"),
            "last_success": success.get("ended_at") if success else None,
            "ok_7": ok_7, "runs_7": runs_7, "ok_30": ok_30, "runs_30": runs_30,
            # A drill whose entry is gone from the config: its runs stay in the catalog, history (the store's
            # repository drill read "error" for a week after its entry was removed).
            "removed": configured is not None and restore_id not in configured,
        })
    listed = {row["restore_id"] for row in rows}
    for entry in entries or []:
        restore_id = str(entry.get("restore_id") or "")
        if not restore_id or restore_id in listed or entry.get("active") is False \
                or str(entry.get("action") or integrity.ACTION_RESTORE) != integrity.ACTION_RESTORE:
            continue
        rows.append({
            "restore_id": restore_id, "tier": str(entry.get("tier") or "").lower() or None,
            "source": entry.get("server_id"), "target": entry.get("target_server_id"), "last_run": None,
            "last_phase": "never run", "last_success": None, "ok_7": 0, "runs_7": 0, "ok_30": 0, "runs_30": 0,
            "removed": False,
        })
    rows.sort(key=lambda row: row["restore_id"])
    return rows


#: What each restore command is called on the page.
CHAIN_STEP_WORDS = {"restore-full": "full", "restore-diff": "diff", "restore-log": "log"}


def build_restores(runs: list[dict]) -> list[dict]:
    """Each restore as the page lists it (0.39.0), from ``BackupCatalogStore.restore_history``.

    dbabrain keeps the full chain of files a restore used (since 0.39.0), so that it can be shown which
    file was used for which restore. Per run: what the catalog holds, as it holds it - the files in the
    order they went in, each with its step, the database it holds and the name it was restored as, its
    result; and where the TARGET said each database stopped (``landed_json``, in the source's clock).
    Nothing is derived that the store does not state: a run from before 0.39.0 has no chain and no stop
    point, and the page says so rather than leaving a blank that reads as *none*.
    """
    import json as _json

    out = []
    for run in runs:
        chain = run.get("chain") or []
        try:
            landed = _json.loads(run.get("landed_json") or "[]")
        except ValueError:
            landed = []
        steps: dict[str, int] = {}
        results: dict[str, int] = {}
        for row in chain:
            word = CHAIN_STEP_WORDS.get(str(row.get("step") or ""), str(row.get("step") or "?"))
            steps[word] = steps.get(word, 0) + 1
            result = str(row.get("result") or "?")
            results[result] = results.get(result, 0) + 1
        out.append({
            "run": run.get("restore_run_id"), "restoreId": str(run.get("restore_id") or ""),
            "source": str(run.get("source_server_id") or ""), "target": str(run.get("target_server_id") or ""),
            "started": run.get("started_at"), "ended": run.get("ended_at"), "phase": str(run.get("phase") or ""),
            "moment": str(run.get("point_in_time") or ""), "latest": bool(run.get("latest")), "tier": run.get("tier"),
            "databasesOk": run.get("databases_ok"), "databasesFailed": run.get("databases_failed"),
            "error": str(run.get("error_text") or run.get("refused_reason") or ""),
            "landed": [{"database": str(item.get("source_database") or item.get("database_name") or ""),
                        "restoredAs": str(item.get("database_name") or ""), "state": item.get("state"),
                        "stopAt": item.get("stop_at"), "lastBackupFinished": item.get("last_backup_finished"),
                        "byStopat": bool(item.get("by_stopat")), "verdict": str(item.get("verdict") or "")}
                       for item in landed if isinstance(item, dict)],
            "files": len(chain), "steps": steps, "results": results,
            "chain": [{"position": row.get("position"),
                       "step": CHAIN_STEP_WORDS.get(str(row.get("step") or ""), str(row.get("step") or "")),
                       "database": str(row.get("database_name") or ""), "restoredAs": str(row.get("restored_as") or ""),
                       "file": str(row.get("file_name") or ""), "fileType": str(row.get("file_type") or ""),
                       "inCatalog": row.get("file_id") is not None,
                       "backupEnded": row.get("backup_ended_at"), "result": str(row.get("result") or ""),
                       "appliedAt": row.get("applied_at"), "stopat": row.get("stopat"),
                       "recovers": bool(row.get("with_recovery")), "error": str(row.get("error_text") or "")}
                      for row in chain],
            # The run's steps as its list ran them (2.5.0); none for a run from before - said, never invented.
            "runSteps": [_run_step(row) for row in run.get("run_steps") or []],
            "failedStep": next((_run_step(row) for row in run.get("run_steps") or [] if row.get("state") == "failed"),
                               None)})
    return out


def _run_step(row: dict) -> dict:
    return {"number": row.get("number"), "code": str(row.get("step_code") or ""), "name": str(row.get("name") or ""),
            "state": str(row.get("state") or ""), "recoverable": str(row.get("recoverable") or ""),
            "error": str(row.get("error_text") or ""), "started": row.get("started_at"), "ended": row.get("ended_at"),
            "recoveredBy": row.get("recovered_by_restore_run_id")}


def build_open_steps(rows: list[dict]) -> list[dict]:
    """A server's backup steps left open (``BackupCatalogStore.open_backup_steps``), as its page lists them: the run,
    its entry, the step's number and name, why it failed, when - each carried on by the next backup of its kind."""
    return [{"run": row.get("backup_run_id"), "backupId": str(row.get("backup_id") or ""),
             "number": row.get("number"), "name": str(row.get("name") or ""), "kind": str(row.get("kind_code") or ""),
             "error": str(row.get("error_text") or ""), "ended": row.get("ended_at")} for row in rows]


def _held(rows: Iterable[dict]) -> dict[tuple[str, str], dict]:
    """``{(server, database): what the catalog holds}`` from ``BackupCatalogStore.coverage``'s rows, names lower case:
    the file types, how many files and how many of them copied off the host, the newest of each level."""
    held: dict[tuple[str, str], dict] = {}
    for row in rows:
        server, database = str(row.get("server_id") or ""), str(row.get("database_name") or "")
        item = held.setdefault((server.lower(), database.lower()), {
            "server_id": server, "database_name": database, "engine": str(row.get("engine") or ""), "types": set(),
            "files": 0, "offloaded": 0, "waiting": 0, "failed": 0, "full": None, "diff": None, "log": None})
        file_type = str(row.get("file_type") or "").upper()
        level = integrity.LEVEL_OF_FILE_TYPE.get(file_type)
        item["types"].add(file_type)
        item["files"] += int(row.get("files") or 0)
        for count in ("offloaded", "waiting", "failed"):
            item[count] += int(row.get(count) or 0)
        if level:
            item[level] = max(filter(None, [item[level], row.get("newest")]), default=None)
    return held


#: The states of a restore's proof (``db.restore_drill``), worst first: an instance shows the worst of its databases'.
PROOF_ORDER = ("never_restored", "failing", "stale", "slow", "never_drilled", "not_judged", "proven", "not_required")
#: The policy's statuses, worst first. ``NOT_JUDGED``: nothing was read to judge.
BACKUP_ORDER = ("CRITICAL", "WARNING", "NOT_JUDGED", "OK", "NOT_REQUIRED")
NOT_JUDGED = "NOT_JUDGED"


def build_instances(rows: list[dict], *, judged: dict[str, dict], proofs: list[dict],
                    records: dict[str, dict]) -> list[dict]:
    """Each server and database: what backs it up, whether that is within policy, what the catalog holds of it and
    whether a restore of it is proven - the backup and the restore page's one source.

    **No verdict is made here.** ``judged`` is ``lib.backup_policy``'s answer per server, the one the server page, the
    fleet page, the SLA and Telegram print; ``proofs`` is ``db.restore_drill``'s, the SLA's. Until then this page judged
    dbabrain's own entries by a rule of its own: *complete* over twelve databases of a server whose other eight nobody
    backs up. A database is listed when the server reports it **or** the catalog holds a backup of it.

    ``records``: the register's switched-on servers by lower-case ``server_id``. A server of the catalog that is not one
    of them is ``current: False`` - retired, or gone. A PostgreSQL cluster is one unit in the catalog and whatever the
    collector calls it on the server: one row.
    """
    from dbabrain.lib import backup_policy
    from dbabrain.lib.catalog_backups import WHOLE_CLUSTER

    held = _held(rows)
    proof_of = {(one["server_id"].lower(), one["database_name"].lower()): one for one in proofs}
    evaluations = {server.lower(): (server, result) for server, result in judged.items()}
    names = {item["server_id"].lower(): item["server_id"] for item in held.values()}
    names.update({key: server for key, (server, _result) in evaluations.items()})
    out = []
    for key, server in sorted(names.items()):
        result = evaluations.get(key, (server, None))[1]
        reported = {str(one["database"]).lower(): one for one in (result or {}).get("databases") or []}
        of_server = {database: item for (owner, database), item in held.items() if owner == key}
        units: dict[str, tuple[dict | None, dict | None]] = {}
        if WHOLE_CLUSTER in of_server and reported:
            worst = min(reported.values(), key=lambda one: BACKUP_ORDER.index(_status(one)))
            units[WHOLE_CLUSTER] = (worst, of_server.pop(WHOLE_CLUSTER))
            reported = {}
        for database in {*reported, *of_server}:
            units[database] = (reported.get(database), of_server.get(database))
        databases = []
        for database, (record, item) in units.items():
            databases.append({
                "database_name": (item or {}).get("database_name") if database == WHOLE_CLUSTER else
                (record or {}).get("database") or (item or {}).get("database_name"),
                "recovery_model": (record or {}).get("recovery_model") or "",
                "status": _status(record), "reason": (record or {}).get("reason") or "",
                "asked": record is not None and record["status"] != backup_policy.NOT_REQUIRED, "record": record,
                "by": backup_policy.taken_by(record) if record is not None else backup_policy.BY_DBABRAIN,
                "export": any(slot.get("taken_as") == "export" for slot in ((record or {}).get("types") or {}).values()),
                "own": (record or {}).get("types") or {}, "held": item,
                "proof": proof_of.get((key, database)),
            })
        databases.sort(key=lambda one: (BACKUP_ORDER.index(one["status"]), _proof_rank(one),
                                        str(one["database_name"]).lower()))
        record = records.get(key)
        out.append({
            "server_id": server, "current": record is not None, "judged": result is not None,
            "engine": next((item["engine"] for item in of_server.values() if item["engine"]), "")
            or next((one["held"]["engine"] for one in databases if one["held"]), "") or str((record or {}).get("db_type") or ""),
            "summary": (result or {}).get("summary") or {}, "databases": databases})
    return out


def _status(record: dict | None) -> str:
    """A judged database's status; one the server did not report, or no policy could judge, is not judged."""
    status = str((record or {}).get("status") or NOT_JUDGED)
    return status if status in BACKUP_ORDER else NOT_JUDGED


def _proof_rank(database: dict) -> int:
    return PROOF_ORDER.index(database["proof"]["state"]) if database["proof"] else len(PROOF_ORDER)
