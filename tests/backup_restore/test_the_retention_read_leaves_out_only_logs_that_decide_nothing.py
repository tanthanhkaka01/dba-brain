"""What the repository's retention would delete is the same whether it reads every copy or only those that can decide it.

Why it matters: the offload pass runs about every second and asks each entry what its retention would remove. A log
past its window stays while a staying log rolls forward through it, so for a SQL Server entry with weekly fulls the
answer to "is anything past its window" is yes all week, and every pass then read every copy of the server, whole,
twice: 76,911 rows, nine tenths of the pass's CPU, to expire nothing (2026-12-23). The pass now reads the backups that
are not logs, the logs past their window, and of the rest only the logs that can keep one of those.

A copy left out that did matter would delete a backup something still needs, or keep one for ever. So the decision as it
was made from the whole read is kept here, word for word, and held against the pass's own over generated catalogs of
every engine: weekly and daily chains, stripes, copy-only fulls, logs of an idle database, logs missing, logs with no
place, clocks that disagree, files of two engines under one name - at many moments of each.
"""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import pytest

from dbabrain.backup_restore import offload as O
from dbabrain.db.backup_catalog import BackupCatalogError, BackupCatalogStore, PartRow
from dbabrain.lib import chain_coordinates as C
from dbabrain.lib import cleanup_retention as R
from dbabrain.lib import integrity as I
from tests.tree.test_every_backup_is_copied_off_its_server_before_it_is_released import _entry, _offload

HOUR, DAY = 3600, 86400
BEGIN = datetime(2026, 9, 1, tzinfo=timezone.utc)


# --------------------------------------------------------------------------- #
# The decision as it was made from the whole read (2.7.0), kept to be compared with
# --------------------------------------------------------------------------- #
def _at(row):
    return str(row.get("backup_ended_at") or row.get("created_at") or "")


def _plan_of_the_whole_read(rows, offload, *, now):
    links_types = frozenset(R.CHAIN_MEMBERS.values())
    expire = []
    by_db = defaultdict(list)
    for row in rows:
        by_db[str(row.get("database_name") or "")].append(row)

    def old(row):
        keep_for = offload.retention_of(str(row["file_type"]))
        if keep_for is None or int(keep_for) <= 0 or not _at(row):
            return False
        ended = datetime.strptime(_at(row)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
        return (now - ended).total_seconds() > int(keep_for)

    def level_of(row):
        return I.LEVEL_OF_FILE_TYPE.get(str(row["file_type"]).upper())

    def start_of(row):
        return str(row.get("chain_start") or _at(row))

    for _database, copies in by_db.items():
        copies.sort(key=lambda r: (_at(r), int(r["file_id"])))
        groups = defaultdict(list)
        for row in copies:
            if level_of(row) == "full":
                groups[start_of(row)].append(row)
        if not groups:
            continue
        starts = sorted(groups)
        newest = starts[-1]
        if all(str(row["file_type"]).upper() in ("FULL", "DIFF", "LOG") for row in copies if level_of(row)):
            leveled = [row for row in copies if level_of(row)]
            going = [row for row in leveled if old(row)
                     and not (start_of(row) if level_of(row) == "full" else _at(row)) >= newest]
            ids = {id(row) for row in going}

            def entry(row):
                return row, str(row["file_type"]).upper(), C.of(row)

            spared = {id(row) for row, _why in C.still_needed(
                [entry(row) for row in leveled if id(row) not in ids], [entry(row) for row in going],
                name=lambda row: str(row["file_name"]))}
            expire.extend(row for row in going if id(row) not in spared)
            continue
        dependents = defaultdict(list)
        for row in copies:
            level = level_of(row)
            if level is None:
                if str(row["file_type"]).upper() != "CERT" and start_of(row) in groups:
                    groups[start_of(row)].append(row)
            elif level in ("diff", "log"):
                owner = max((s for s in starts if s <= _at(row)), default=None)
                if owner is None:
                    if old(row):
                        expire.append(row)
                    continue
                dependents[owner].append(row)
        for start in starts:
            if start >= newest:
                continue
            links = [row for row in dependents[start] if str(row["file_type"]).upper() in links_types]
            links_go = bool(links) and all(old(row) for row in links)
            gone = [row for row in dependents[start]
                    if (links_go if str(row["file_type"]).upper() in links_types else old(row))]
            expire.extend(gone)
            members = groups[start]
            if not all(old(row) for row in members) or len(gone) < len(dependents[start]):
                continue
            expire.extend(members)
    return expire


def _whole(entry, catalog, *, now):
    """The pass's answer as it was: the one question, then the plan over every copy of the server."""
    if entry.offload.shortest_retention() is None:
        return []
    if not catalog.has_expirable_copy(backup_id=entry.backup_id, **O._retention_starts(entry.offload, now=now)):
        return []
    rows = catalog.server_repository_copies(server_id=entry.server_id)
    return [row["file_id"] for row in _plan_of_the_whole_read(rows, entry.offload, now=now)
            if row["backup_id"] == entry.backup_id]


def _now(entry, catalog, *, now):
    return [row["file_id"] for row in O._expirable(entry, catalog, now=now)]


# --------------------------------------------------------------------------- #
# A catalog to hold them against
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def catalog(tmp_path_factory):
    store = BackupCatalogStore(tmp_path_factory.mktemp("catalog") / "catalog.sqlite")
    store.initialize()
    store.offloaded_by = store.start_restore_run(action="offload", restore_id="FULLS", source_server_id="S",
                                                 target_server_id="REPO", copy_max_retry=0, started_at=_text(BEGIN))
    return store


class _Server:
    """One server's copies, written straight into the catalog: thousands of them, in one transaction."""

    def __init__(self, catalog, server_id, engine):
        self.catalog, self.server_id, self.engine, self.files, self.runs = catalog, server_id, engine, [], {}

    def run(self, backup_id, moment):
        run = (f"{self.server_id} {backup_id}", self.server_id, self.engine, _text(moment))
        return self.runs.setdefault(run, len(self.runs))

    def file(self, backup_id, kind, ended, *, run=None, database="app", offload="verified", state="present",
             ended_known=True, **chain):
        self.files.append((run, {
            "backup_id": backup_id, "server_id": self.server_id, "database_name": database, "engine": self.engine,
            "file_name": f"{database}_{kind}_{len(self.files)}", "file_type": kind,
            "file_path": f"/b/{len(self.files)}", "checksum_after_backup": "0" * 64, "size_bytes": 1,
            "verdict": "ok", "state": state, "backup_ended_at": _text(ended) if ended_known else None,
            "created_at": _text(ended), "offload_state": offload, "offload_server_id": "REPO",
            "offload_path": f"/r/{len(self.files)}", "offload_run_id": self.catalog.offloaded_by, "offload_verified_at": _text(ended),
            "offload_expired_at": _text(ended) if offload == "expired" else None,
            **{name: None if value is None else str(value) for name, value in chain.items()}}))

    def written(self):
        with self.catalog.connect() as conn:
            ids = [conn.execute("INSERT INTO backup_runs (backup_id, server_id, engine, started_at) VALUES (?, ?, ?, ?)",
                                run).lastrowid for run in self.runs]
            for run, row in self.files:
                row = {**row, "backup_run_id": None if run is None else ids[run]}
                conn.execute(f"INSERT INTO backup_files ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                             tuple(row.values()))
        return self


def _text(moment):
    """A moment as the store answers it: its fraction only when it has one."""
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ" if moment.microsecond else "%Y-%m-%dT%H:%M:%SZ")


def _some_moment(rng, hour):
    """About ``hour`` hours from the beginning - now and then by a clock that disagrees, or with a fraction."""
    moment = BEGIN + timedelta(hours=hour, minutes=rng.randint(0, 40))
    if rng.random() < 0.02:
        moment += timedelta(hours=rng.choice([-30, 30, 200]))
    return moment + timedelta(microseconds=500_000 if rng.random() < 0.1 else 0)


def _sql_server(server, rng, days):
    """A SQL Server's fulls, differentials and logs with their LSNs, and all that goes wrong with them."""
    for number in range(rng.randint(1, 3)):
        database = f"db{number}"
        full_every, diff_every, log_every = rng.choice([1, 3, 7, 14]), rng.choice([0, 1, 1, 2]), rng.choice([2, 4, 8, 24])
        lsn = rng.choice([10 ** 5, 10 ** 17 - 10 ** 6, 10 ** 21])
        base, log_from = None, lsn
        for hour in range(0, days * 24, 2):
            moment = _some_moment(rng, hour)
            broken = rng.random() < 0.02
            if hour % (full_every * 24) == 0:
                run = server.run("FULLS", moment - timedelta(minutes=rng.randint(0, 30)))
                checkpoint, lsn = lsn + 10, lsn + rng.choice([10, 500])
                copy_only = rng.random() < 0.1
                for _stripe in range(rng.choice([1, 1, 2])):
                    server.file("FULLS", "FULL", moment + timedelta(minutes=_stripe), run=run, database=database,
                                offload=_state(rng), chain_first=checkpoint, chain_last=None if broken else lsn,
                                chain_checkpoint=checkpoint)
                if not copy_only:
                    base = checkpoint
            elif diff_every and base is not None and hour % (diff_every * 24) == 0:
                run = server.run("DIFFS", moment)
                checkpoint, lsn = lsn + 10, lsn + rng.choice([10, 300])
                server.file("DIFFS", "DIFF", moment, run=run, database=database, offload=_state(rng),
                            chain_first=checkpoint, chain_last=lsn, chain_checkpoint=checkpoint,
                            chain_diff_base=None if broken else base)
            elif hour % log_every == 0:
                idle = rng.random() < 0.15
                lsn += 0 if idle else rng.choice([20, 1000, 10 ** 6])
                for _twice in range(2 if rng.random() < 0.02 else 1):     # one log catalogued twice, a day apart
                    server.file("LOGS", "LOG", moment + timedelta(days=_twice), run=server.run("LOGS", moment),
                                database=database, offload=_state(rng), ended_known=rng.random() > 0.03,
                                chain_first=None if broken else ("0" if rng.random() < 0.01 else "") + str(log_from),
                                chain_last=lsn)
                log_from = lsn
        if rng.random() < 0.3:
            server.file("FULLS", "CERT", BEGIN, database=database)
        if rng.random() < 0.08:                            # another engine's files under one database's name
            for hour in range(0, days * 24, 12):
                server.file("LOGS", "WAL", BEGIN + timedelta(hours=hour), database=database)


def _by_time(server, rng, days):
    """A PostgreSQL's or an Oracle's fulls, incrementals and logs - their files, control files and gaps."""
    full, link, log = rng.choice([("FULL_BASE", "INCR_BASE", "WAL"), ("RMAN_L0", "RMAN_L1", "ARCHIVELOG"),
                                  ("EXPDP_DUMP", None, None), ("EXP_DUMP", None, None)])
    full_every, link_every, log_every = rng.choice([1, 2, 7]), rng.choice([0, 1, 1]), rng.choice([2, 4, 12])
    for number in range(rng.randint(1, 2)):
        database = f"db{number}"
        for hour in range(0, days * 24, 2):
            moment = _some_moment(rng, hour)
            if hour % (full_every * 24) == 0:
                server.last_full = moment - timedelta(minutes=rng.choice([0, 5, 90]))
                run = server.run("FULLS", server.last_full)
                for piece in range(rng.choice([1, 1, 3])):
                    server.file("FULLS", full, moment + timedelta(minutes=piece), run=run, database=database,
                                offload=_state(rng))
                if full == "RMAN_L0":
                    server.file("FULLS", "CONTROLFILE", moment + timedelta(hours=1), run=run, database=database)
            elif link and link_every and hour % (link_every * 24) == 0:
                server.file("FULLS", link, moment, run=server.run("FULLS", moment), database=database,
                            offload=_state(rng))
            elif log and hour % log_every == 0:
                run = server.run("LOGS", moment)
                server.file("LOGS", log, moment, run=run, database=database, offload=_state(rng),
                            ended_known=rng.random() > 0.03)
                if rng.random() < 0.03:                    # ended in the very second the last full's run began
                    server.file("LOGS", log, server.last_full + timedelta(microseconds=rng.choice([0, 500_000])),
                                database=database)
                if log == "ARCHIVELOG":
                    server.file("LOGS", "SPFILE", moment, run=run, database=database)
        if rng.random() < 0.05:
            server.file("LOGS", "LOG", BEGIN + timedelta(days=days // 2), database=database)


def _state(rng):
    return rng.choices(["verified", "expired", "failed", None], [40, 1, 1, 1])[0]


def _windows(rng):
    days = [1, 2, 5, 7, 10, 14, 20, 30]
    if rng.random() < 0.2:
        return {"default": rng.choice(days) * DAY}
    windows = {}
    for kinds in (("FULL", "FULL_BASE", "RMAN_L0", "EXP_DUMP", "EXPDP_DUMP"), ("DIFF",), ("LOG", "WAL", "ARCHIVELOG")):
        if rng.random() < 0.9:
            windows.update(dict.fromkeys(kinds, rng.choice(days) * DAY))
    for member, base in (("INCR_BASE", "FULL_BASE"), ("RMAN_L1", "RMAN_L0")):
        if base in windows:
            windows[member] = windows[base]
    return windows or {"LOG": 7 * DAY}


def _moment_of(rng, server, offload, days):
    """Any moment, or - half the time - the very second one of its copies leaves its window."""
    now = BEGIN + timedelta(days=rng.uniform(1, days + 35), microseconds=rng.randint(0, 999_999))
    row = rng.choice(server.files)[1]
    window = offload.retention_of(row["file_type"])
    if window is None or rng.random() < 0.5:
        return now
    ended = datetime.strptime(row["created_at"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    return ended + timedelta(seconds=window, microseconds=rng.choice([0, 1, 500_000]))


@pytest.fixture
def asked(monkeypatch):
    """How each database was asked for its logs, counted: a comparison that met no case of one proves nothing of it."""
    seen = Counter()
    real = O._logs_that_decide

    def spy(copies, offload, *, now):
        found = real(copies, offload, now=now)
        seen.update(ask["by"] for ask in found)
        return found

    monkeypatch.setattr(O, "_logs_that_decide", spy)
    return seen


@pytest.mark.parametrize("build, seeds, kinds", [(_sql_server, 16, {"lsn", "all"}), (_by_time, 16, {"time"})])
def test_it_names_the_copies_the_whole_read_named_in_every_generated_catalog(catalog, asked, build, seeds, kinds):
    told = Counter()
    for seed in range(seeds):
        rng = random.Random(f"{build.__name__}-{seed}")
        days = rng.choice([10, 20, 30])
        server = _Server(catalog, f"{build.__name__}-{seed}", "sqlserver" if build is _sql_server else "postgresql")
        build(server, rng, days)
        server.written()
        for _moment in range(5):
            offload = _offload(retention=_windows(rng))
            now = _moment_of(rng, server, offload, days)
            for backup_id in ("FULLS", "DIFFS", "LOGS"):
                entry = _entry(backup_id=backup_id, server_id=server.server_id, offload=offload)
                was, is_now = _whole(entry, catalog, now=now), _now(entry, catalog, now=now)
                assert is_now == was, (f"{build.__name__} {seed} {backup_id} at {now}: "
                                       f"more {sorted(set(is_now) - set(was))[:5]}, less {sorted(set(was) - set(is_now))[:5]}")
                asks = catalog.has_expirable_copy(backup_id=backup_id, **O._retention_starts(offload, now=now))
                told["expires" if was else "asked, expires nothing" if asks else "not asked"] += 1

    assert kinds <= set(asked), f"no database of these catalogs was asked by {kinds - set(asked)}"
    assert min(told["expires"], told["asked, expires nothing"], told["not asked"]) >= 20, told


def test_a_week_of_logs_that_only_wait_is_not_read(catalog, monkeypatch):
    """The case found: a full a week, a log each quarter of an hour kept two weeks, and nothing to expire. Only the
    logs past their window and the one after them are read, of some thousand and a half."""
    server = _Server(catalog, "weekly", "sqlserver")
    lsn = 1000
    for quarter in range(18 * 96):
        moment = BEGIN + timedelta(minutes=15 * quarter)
        if quarter % (7 * 96) == 0:
            lsn += 10
            server.file("FULLS", "FULL", moment, run=server.run("FULLS", moment), chain_first=lsn - 5, chain_last=lsn,
                        chain_checkpoint=lsn - 5)
        server.file("LOGS", "LOG", moment + timedelta(minutes=5), chain_first=lsn - (8 if quarter % (7 * 96) == 0 else 0),
                    chain_last=lsn + 5)
        lsn += 5
    server.written()
    entry = _entry(backup_id="LOGS", server_id="weekly", offload=_offload(retention={"FULL": 60 * DAY, "LOG": 14 * DAY}))
    now = BEGIN + timedelta(days=18)
    rows = []
    real = BackupCatalogStore._retention_rows

    def counted(self, where, params):
        found = real(self, where, params)
        rows.extend(found)
        return found

    monkeypatch.setattr(BackupCatalogStore, "_retention_rows", counted)
    monkeypatch.setattr(BackupCatalogStore, "server_repository_copies", lambda *a, **k: pytest.fail("read whole"))
    monkeypatch.setattr(BackupCatalogStore, "repository_copies", lambda *a, **k: pytest.fail("read whole"))

    assert O._expirable(entry, catalog, now=now) == []

    old = sum(1 for row in rows if O._past_window(row, entry.offload, now=now))
    fulls = sum(1 for row in rows if row["file_type"] == "FULL")
    assert 380 < old < 390 and fulls == 3 and len(rows) == old + fulls + 1


def test_a_database_whose_logs_are_another_engines_is_read_as_the_whole_read_did(catalog):
    """Its fulls say SQL Server, and only a log still inside its window says otherwise: read by time, that log keeps
    the full it follows; read by LSN, nobody would need it."""
    server = _Server(catalog, "two engines", "sqlserver")
    for day in (0, 20):
        moment = BEGIN + timedelta(days=day)
        server.file("FULLS", "FULL", moment, run=server.run("FULLS", moment), chain_first=day + 1, chain_last=day + 2,
                    chain_checkpoint=day + 1)
    server.file("LOGS", "WAL", BEGIN + timedelta(days=1))
    server.written()
    now = BEGIN + timedelta(days=30)

    kept = _entry(backup_id="FULLS", server_id="two engines", offload=_offload(retention={"FULL": 5 * DAY}))
    goes = _entry(backup_id="FULLS", server_id="two engines", offload=_offload(retention={"FULL": 5 * DAY, "WAL": DAY}))

    assert _whole(kept, catalog, now=now) == _now(kept, catalog, now=now) == []
    assert _whole(goes, catalog, now=now) == _now(goes, catalog, now=now) != []


def test_a_chains_logs_are_asked_a_second_wider_than_the_chain():
    """The plan orders moments as text, where a second with a fraction comes before the same second without one; the
    store orders them as moments. A log of either second is answered, and the plan says whose it is."""
    def full(file_id, at):
        return {"file_id": file_id, "file_type": "FULL_BASE", "database_name": "app", "file_name": str(file_id),
                "backup_ended_at": at, "created_at": at, "chain_start": at}

    asks = O._logs_that_decide([full(1, "2026-09-01T00:00:10Z"), full(2, "2026-09-02T00:00:20.500000Z")],
                               _offload(retention={"FULL_BASE": DAY}), now=BEGIN + timedelta(days=30))

    assert asks == [{"database_name": "app", "by": "time", "from": "2026-09-01T00:00:09Z",
                     "before": "2026-09-02T00:00:21Z"}]


def test_a_column_that_was_not_read_is_refused():
    row = PartRow({"file_id": 1, "chain_first": None})

    assert row.get("chain_first") is None
    with pytest.raises(KeyError, match="size_bytes"):
        row.get("size_bytes")


def test_every_log_type_states_its_window(catalog):
    with pytest.raises(BackupCatalogError, match="each log type states its window, or None: ARCHIVELOG, LOG, WAL"):
        catalog.repository_copies_but_new_logs(server_id="weekly", logs_before={"LOG": None})


def test_logs_are_asked_in_no_other_way(catalog):
    windows = {"LOG": None, "WAL": None, "ARCHIVELOG": None}
    with pytest.raises(BackupCatalogError, match="by lsn, time or all, not 'name'"):
        catalog.repository_new_logs(server_id="weekly", logs_before=windows,
                                    wanted=[{"database_name": "app", "by": "name"}])
