"""Every engine copies its chain or its window, and the restore still finds what it applies.

The operator, 2026-10-03: check `window` and `chain` for SQL Server, PostgreSQL and Oracle - all
three engines must work, with both kinds of copy. Until that day only the share-driven SQL Server
restore read `copy_selection`; a copy to another machine ignored it - PostgreSQL and Oracle always
took their chain, SQL Server always took the whole directory.

The rule now, the same for every engine and both ways to a target:

* ``chain`` - the backups the restore applies - never ``_cert/`` (0.37.0: the certificate is imported from
  dbabrain's vault). Oracle: the pieces RMAN names. PostgreSQL and SQL Server: never chosen by ``common`` since
  2.2.0 (1.592) - the restore reads the chain by LSN from the catalog (``lib.restore.position_chain``) and states
  it as ``include``: PostgreSQL's bases and WAL segments, SQL Server's full, differential and logs per database;
  asked for either ``chain``, ``common`` refuses (the operator, 2026-12-14: *remove the rule by name*; drill 5 of
  ORD 531 copied a SQL Server log by its name that ended where its differential ended). An Oracle RMAN restore states its chain read by SCN
  the same way; the RMAN rule below is ``common``'s, for a request that asks it for a ``chain``.
* ``window`` - the chain AND every other file the source wrote in ``copy_recent_hours``: every
  restore point of the window, never fewer backups than the chain.
* a point in time copies everything, in either mode.

Each test below names the exact files that travel, from layouts shaped like the 0.26 labs'.
"""

from __future__ import annotations

import posixpath
import stat as st

import pytest

from dbabrain.common import backup_copy

NOW = 1_759_469_400          # 2026-10-03 05:30:00Z
HOURS = 3600
WINDOW = 2                   # copy_recent_hours for the window cases


# --------------------------------------------------------------------------- #
# The three sources: relative path -> age in hours
# --------------------------------------------------------------------------- #
POSTGRESQL = {
    "base/20261003T030018Z_FULL/backup_manifest": 2.5,
    "base/20261003T030018Z_FULL/global/pg_control": 2.5,
    "base/20261003T031022Z_INCR/backup_manifest": 2.3,
    "base/20261003T031022Z_INCR/global/pg_control": 2.3,
    "base/20261003T040018Z_FULL/backup_manifest": 1.5,
    "base/20261003T040018Z_FULL/global/pg_control": 1.5,
    "base/20261003T041026Z_INCR/backup_manifest": 1.3,
    "base/20261003T041026Z_INCR/global/pg_control": 1.3,
    "base/20261003T050007Z_FULL/backup_manifest": 0.5,
    "base/20261003T050007Z_FULL/global/pg_control": 0.5,
    "base/20261003T051015Z_INCR/backup_manifest": 0.3,
    "base/20261003T051015Z_INCR/global/pg_control": 0.3,
    "wal/000000010000000000000041": 2.4,
    "wal/000000010000000000000042": 1.2,
    "wal/000000010000000000000043": 0.1,
}
SQLSERVER = {
    "LABTEST/FULL/LABTEST_FULL_20261003_030012Z.bak": 2.5,
    "LABTEST/FULL/LABTEST_FULL_20261003_040015Z.bak": 1.5,
    "LABTEST/FULL/LABTEST_FULL_20261003_050004Z.bak": 0.5,
    "LABTEST/DIFF/LABTEST_DIFF_20261003_041024Z.bak": 1.3,
    "LABTEST/DIFF/LABTEST_DIFF_20261003_051012Z.bak": 0.3,
    "LABTEST/LOG/LABTEST_LOG_20261003_032001Z.trn": 2.2,
    "LABTEST/LOG/LABTEST_LOG_20261003_043006Z.trn": 1.0,
    "LABTEST/LOG/LABTEST_LOG_20261003_052026Z.trn": 0.16,
    "LABTEST/LOG/LABTEST_LOG_20261003_052519Z.trn": 0.08,
    "_cert/db_ops_backup_cert.cer": 13.0,
    "_cert/db_ops_backup_cert.pvk": 13.0,
}
ORACLE = {
    "FREE_L0_20261003_jgsu1usa_600_1_1.bkp": 1.5,       # the level 0 before the newest
    "arch_FREE_20261003_k8hq12qh_648_1_1.bkp": 1.8,
    "autobackup_c-1514744796-20261003-27": 1.8,
    "spfile_FREE_20261003_kalq12ql_650_1_1.bkp": 1.8,
    "FREE_L0_20261003_kgsu23us_656_1_1.bkp": 0.5,       # the newest level 0
    "FREE_L0_20261003_kh3v23v3_657_1_1.bkp": 0.5,
    "FREE_L1_20261003_klsh34hs_661_1_1.bkp": 0.3,
    "arch_FREE_20261003_kq654556_666_1_1.bkp": 0.15,
    "autobackup_c-1514744796-20261003-2c": 0.1,
    "FREE_L0_20261002_ab12cd34_100_1_1.bkp": 20.0,      # yesterday's, outside every window
}
ORACLE_DIR = "/opt/db_ops/backup/ORACLE_LAB"
#: What RMAN answers for the newest level 0 onward (the catalog query of oracle_chain_include).
ORACLE_CHAIN = ("FREE_L0_20261003_kgsu23us_656_1_1.bkp", "FREE_L0_20261003_kh3v23v3_657_1_1.bkp",
                "FREE_L1_20261003_klsh34hs_661_1_1.bkp", "arch_FREE_20261003_kq654556_666_1_1.bkp",
                "autobackup_c-1514744796-20261003-2c")


# --------------------------------------------------------------------------- #
# Fakes: an SFTP tree with times, and the source's answers to `ls`, `find` and RMAN
# --------------------------------------------------------------------------- #
class _Sftp:
    def __init__(self, files: dict[str, tuple[int, float]], dirs: set[str]):
        self.files, self.dirs = dict(files), set(dirs)

    def listdir_attr(self, path):
        path = path.rstrip("/")
        if path not in self.dirs:
            raise IOError(2, "No such file")

        class _E:
            def __init__(self, filename, size, mtime, isdir):
                self.filename, self.st_size, self.st_mtime = filename, size, mtime
                self.st_mode = (st.S_IFDIR if isdir else st.S_IFREG) | 0o644

        found = [_E(posixpath.basename(p), size, mtime, False)
                 for p, (size, mtime) in self.files.items() if posixpath.dirname(p) == path]
        found += [_E(posixpath.basename(d), 0, 0, True) for d in self.dirs if posixpath.dirname(d) == path]
        return found

    def stat(self, path):
        if path.rstrip("/") in self.dirs or path in self.files:
            return object()
        raise IOError(2, "No such file")

    def mkdir(self, path):
        self.dirs.add(path.rstrip("/"))

    def open(self, path, mode="r"):
        files = self.files

        class _F:
            def write(self, _data):
                files[path] = (1, NOW)

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        return _F()

    def remove(self, path):
        self.files.pop(path)

    def rmdir(self, path):
        self.dirs.discard(path.rstrip("/"))

    def close(self):
        pass


def _tree(root: str, layout: dict[str, float]) -> _Sftp:
    files = {f"{root}/{rel}": (10, NOW - age * HOURS) for rel, age in layout.items()}
    dirs = {root}
    for path in files:
        parent = posixpath.dirname(path)
        while parent.startswith(root):
            dirs.add(parent)
            parent = posixpath.dirname(parent)
    return _Sftp(files, dirs)


class _Out:
    def __init__(self, text):
        self._text = text.encode("utf-8")

    def read(self):
        return self._text


class _Source:
    """The source host: what the chain is chosen from, and the SFTP the copy walks."""

    def __init__(self, root: str, layout: dict[str, float]):
        self.root, self.layout = root, layout
        self._sftp = _tree(root, layout)

    def open_stream(self, command, timeout_seconds=None):
        if "v$backup_redolog" in command:                  # Oracle: no log backup to stop at
            text = '{"next_change":null}\n'
        elif "rman target" in command:                     # Oracle: the preview names pieces
            text = "".join(f"  Piece Name: {ORACLE_DIR}/{name}\n" for name in ORACLE_CHAIN)
        elif "v$backup_piece" in command:                  # Oracle: the catalog from that L0 on
            text = "".join(f"{ORACLE_DIR}/{name}\n" for name in ORACLE_CHAIN)
        elif command.startswith("ls -1d"):                 # PostgreSQL: the backup directories
            names = sorted({rel.split("/")[1] for rel in self.layout if rel.startswith("base/")})
            text = "".join(f"{self.root}/base/{name}\n" for name in names)
        else:                                              # SQL Server: every file and its time
            text = "".join(f"{rel}|{NOW - age * HOURS:.3f}\n" for rel, age in self.layout.items())
        return None, _Out(text), None

    def sftp(self):
        return self._sftp


class _Target:
    def __init__(self):
        self._sftp = _Sftp({"/dst/" + backup_copy.STAGING_MARKER: (1, NOW)}, {"/dst"})

    def sftp(self):
        return self._sftp


def _copied(engine: str, layout: dict[str, float], *, selection: str,
            point_in_time: str = "", include: tuple[str, ...] | None = None) -> list[str]:
    """The files one copy moves onto an empty staging: the chain read on the source, then what
    ``prepare_staging`` answers as still to travel with the window - the list ``copy-files`` is
    handed (0.38.0; until then the same selection was streamed by ``copy-backup-dir`` itself)."""
    root = ORACLE_DIR if engine == "oracle" else "/src"
    source = _Source(root, layout)
    # PostgreSQL's and SQL Server's chains are stated by the restore, read by LSN (2.2.0); RMAN is asked here.
    if include is None:
        include = (PG_STATED if engine == "postgresql"
                   else tuple(sorted(SQL_AT_THE_MOMENT if point_in_time else SQL_CHAIN)) if engine == "sqlserver"
                   else backup_copy.chain_include(engine, source, source_dir=root, backup_dir=root,
                                                  container="ORACLE_LAB", point_in_time=point_in_time))
    prepared = backup_copy.prepare_staging(
        source_session=source, source_dir=root, target_session=_Target(), target_dir="/dst",
        include=include, window_since=(NOW - WINDOW * HOURS) if selection == "window" else None)
    assert [rel for rel, _size, _mtime in prepared.pending] == [rel for rel, _size in prepared.files], \
        "on an empty staging every selected file travels - and the gate is told of the same files"
    return sorted(rel for rel, _size, _mtime in prepared.pending)


def _within(layout: dict[str, float], hours: float) -> set[str]:
    return {rel for rel, age in layout.items() if age <= hours}


# --------------------------------------------------------------------------- #
# PostgreSQL
# --------------------------------------------------------------------------- #
#: What a restore states for this layout when the catalog's LSNs name the newest full, its incremental and
#: the one segment from the incremental's start - held by tests/lib/test_a_restore_copies_the_chain_its_
#: positions_name.py.
PG_STATED = ("base/20261003T050007Z_FULL/", "base/20261003T051015Z_INCR/", "wal/000000010000000000000043")
PG_CHAIN = {rel for rel in POSTGRESQL if rel.startswith(PG_STATED)}


def test_postgresql_moves_exactly_the_chain_its_restore_states_and_no_other_wal():
    moved = _copied("postgresql", POSTGRESQL, selection="chain")

    assert moved == sorted(PG_CHAIN)
    assert "wal/000000010000000000000042" not in moved, "wal/ never travels whole"


@pytest.mark.parametrize("moment", ["", "2026-10-03 03:45:00 +00:00"])
def test_common_never_chooses_a_postgresql_chain_from_the_names(moment):
    source = _Source("/src", POSTGRESQL)
    with pytest.raises(backup_copy.ChainUnknownError, match="read by LSN from the backup catalog"):
        backup_copy.chain_include("postgresql", source, source_dir="/src", point_in_time=moment)


def test_postgresql_window_adds_every_backup_of_the_window_to_the_chain():
    moved = _copied("postgresql", POSTGRESQL, selection="window")

    assert moved == sorted(PG_CHAIN | _within(POSTGRESQL, WINDOW))
    assert "base/20261003T040018Z_FULL/backup_manifest" in moved          # the restore point before
    assert "base/20261003T030018Z_FULL/backup_manifest" not in moved      # older than the window


# --------------------------------------------------------------------------- #
# SQL Server (a copy to another machine)
# --------------------------------------------------------------------------- #
#: Before the newest full: the 03:00Z chain, its logs to the first one past the moment (03:45Z).
SQL_AT_THE_MOMENT = {"LABTEST/FULL/LABTEST_FULL_20261003_030012Z.bak", "LABTEST/LOG/LABTEST_LOG_20261003_032001Z.trn",
                     "LABTEST/LOG/LABTEST_LOG_20261003_043006Z.trn"}
SQL_CHAIN = {"LABTEST/FULL/LABTEST_FULL_20261003_050004Z.bak",
             "LABTEST/DIFF/LABTEST_DIFF_20261003_051012Z.bak",
             "LABTEST/LOG/LABTEST_LOG_20261003_052026Z.trn",
             "LABTEST/LOG/LABTEST_LOG_20261003_052519Z.trn"}


def test_sqlserver_chain_moves_exactly_the_chain_its_restore_states_and_never_the_certificate():
    """It took the whole directory until 2026-10-03, whatever the entry asked for. The certificate
    travelled with it until 0.37.0 - the operator: kept in dbabrain, copied by its own command,
    never with the backups. The chain is the one read by LSN (held by tests/lib/test_a_restore_copies_the_
    chain_its_positions_name.py)."""
    assert _copied("sqlserver", SQLSERVER, selection="chain") == sorted(SQL_CHAIN)


def test_a_whole_directory_copy_never_carries_the_certificate_or_its_key():
    flat = {"APPDB_20261003_050000Z.bak": 0.5, "_cert/db_ops_backup_cert.cer": 13.0,
            "_cert/db_ops_backup_cert.pvk": 13.0, "stray.pvk": 1.0, "old/_CERT/x.cer": 1.0}

    assert _copied("sqlserver", flat, selection="window", include=()) == ["APPDB_20261003_050000Z.bak"]


def test_sqlserver_window_adds_every_backup_of_the_window_to_the_chain():
    moved = _copied("sqlserver", SQLSERVER, selection="window")

    assert moved == sorted(SQL_CHAIN | _within(SQLSERVER, WINDOW))
    assert "LABTEST/FULL/LABTEST_FULL_20261003_040015Z.bak" in moved
    assert "LABTEST/FULL/LABTEST_FULL_20261003_030012Z.bak" not in moved


@pytest.mark.parametrize("moment", ["", "2026-10-03 03:45:00 +00:00"])
@pytest.mark.parametrize("layout", [SQLSERVER, {"APPDB_20261003_050000Z.bak": 0.5}])
def test_common_never_chooses_a_sql_server_chain_from_the_names(moment, layout):
    """Neither from the ``FULL|DIFF|LOG`` folders and the stamps in the names, nor - a layout it could not read -
    by copying the whole folder, as it did until 2.2.0."""
    with pytest.raises(backup_copy.ChainUnknownError, match="read by LSN from the backup catalog"):
        backup_copy.chain_include("sqlserver", _Source("/src", layout), source_dir="/src", point_in_time=moment)


# --------------------------------------------------------------------------- #
# Oracle
# --------------------------------------------------------------------------- #
def test_oracle_chain_moves_the_pieces_rman_names():
    assert _copied("oracle", ORACLE, selection="chain") == sorted(ORACLE_CHAIN)


def test_oracle_chain_reaches_back_to_the_level_0_the_newest_log_can_recover(monkeypatch):
    """A level 0 taken after the newest archived-log backup is one a DUPLICATE cannot use: with no
    UNTIL it recovers through that log and stops, so it needs the level 0 before. On the 0.26.0 lab
    (2026-10-04) the chain was cut at the new level 0 (SCN 2899140) while the newest log backup
    ended at 2898894, and every run failed RMAN-06023 until the next archivelog job. RMAN is now
    asked for the preview UNTIL that SCN, so it names the level 0 the restore will really use."""
    asked: list[str] = []
    older_l0, newer_l0 = "FREE_L0_20261003_old_1316_1_1.bkp", "FREE_L0_20261004_new_1330_1_1.bkp"

    class _LabSource:
        def open_stream(self, command, timeout_seconds=None):
            asked.append(command)
            if "v$backup_redolog" in command:            # the newest log backup in the directory
                text = '{"next_change":2898894}\n'
            elif "rman target" in command:                # the level 0 RMAN would use up to there
                piece = older_l0 if "UNTIL SCN 2898894" in command else newer_l0
                text = f"  Piece Name: {ORACLE_DIR}/{piece}\n"
            else:                                         # the catalog from that piece's set on
                names = [older_l0, newer_l0] if older_l0 in command else [newer_l0]
                text = "".join(f"{ORACLE_DIR}/{name}\n" for name in names)
            return None, _Out(text), None

    include = backup_copy.oracle_chain_include(_LabSource(), backup_dir=ORACLE_DIR,
                                               container="ORACLE_LAB")

    assert any("RESTORE DATABASE UNTIL SCN 2898894 PREVIEW" in command for command in asked)
    assert set(include) == {older_l0, newer_l0}


@pytest.mark.parametrize("answer, until", [
    ('{"next_change":2898894}\n', 2898894),
    ('{"next_change":null}\n', None),
])
def test_the_newest_log_scn_is_the_sources_declared_answer(answer, until):
    class _Source:
        def open_stream(self, command, timeout_seconds=None):
            return None, _Out(answer), None

    assert backup_copy._oracle_newest_log_scn(_Source(), "ORACLE_LAB", ORACLE_DIR) == until


@pytest.mark.parametrize("answer", ["   2.898894E+06\n", "   2898894\n", "ORA-01034: ORACLE not available\n", ""])
def test_a_newest_log_scn_not_given_as_its_object_leaves_the_chain_unknown(answer):
    # 2.2, 1.615: a line of digits was the SCN; E-notation (a NUMWIDTH too narrow) or an error read as "no log".
    class _Source:
        def open_stream(self, command, timeout_seconds=None):
            return None, _Out(answer), None

    with pytest.raises(backup_copy.ChainUnknownError, match="did not say which SCN"):
        backup_copy._oracle_newest_log_scn(_Source(), "ORACLE_LAB", ORACLE_DIR)


def test_no_sql_sent_through_printf_carries_a_format_character():
    """The Oracle queries reach sqlplus as `printf <text> | sqlplus`, and printf reads `%` as a
    format: a `LIKE '<dir>/%'` failed the newest-log query on the lab (2026-10-04, "printf: `;':
    invalid format character") and the chain silently fell back to the newest level 0."""
    for text in (backup_copy._ORACLE_NEWEST_LOG_SQL.format(directory=ORACLE_DIR),
                 backup_copy._ORACLE_CHAIN_SQL.format(handles="'x'"),
                 backup_copy._ORACLE_PREVIEW):
        assert "%" not in text


def test_oracle_window_adds_every_piece_of_the_window_to_the_chain():
    moved = _copied("oracle", ORACLE, selection="window")

    assert moved == sorted(set(ORACLE_CHAIN) | _within(ORACLE, WINDOW))
    assert "FREE_L0_20261003_jgsu1usa_600_1_1.bkp" in moved              # the level 0 before
    assert "FREE_L0_20261002_ab12cd34_100_1_1.bkp" not in moved          # yesterday's


# --------------------------------------------------------------------------- #
# A point in time: the chain that reaches the moment (0.39.0, 1.360), in either mode
# --------------------------------------------------------------------------- #
MOMENT = "2026-10-03 03:45:00 +00:00"
@pytest.mark.parametrize("selection", ["chain", "window"])
def test_a_point_in_time_copies_the_chain_that_reaches_the_moment(selection):
    """It copied the whole directory - from the repository every file of every chain, where one newest
    log not yet sealed refused the run. Now the chain its restore read by LSN to the moment; a window still adds
    its own files. Never the certificate (0.37.0)."""
    moved = set(_copied("sqlserver", SQLSERVER, selection=selection, point_in_time=MOMENT))

    expected = SQL_AT_THE_MOMENT | (_within(SQLSERVER, WINDOW) if selection == "window" else set())
    assert moved == expected
    assert not any(rel.startswith("_cert/") for rel in moved)


@pytest.mark.parametrize("selection", ["chain", "window"])
def test_an_oracle_point_in_time_still_copies_the_whole_directory(selection):
    """RMAN decides what a moment needs; the copy cannot read it from names."""
    moved = _copied("oracle", ORACLE, selection=selection, point_in_time=MOMENT)

    assert moved == sorted(ORACLE)


@pytest.mark.parametrize("engine,layout", [("postgresql", POSTGRESQL), ("sqlserver", SQLSERVER),
                                           ("oracle", ORACLE)])
def test_a_window_never_moves_fewer_files_than_the_chain(engine, layout):
    chain = set(_copied(engine, layout, selection="chain"))
    window = set(_copied(engine, layout, selection="window"))

    assert chain <= window


# --------------------------------------------------------------------------- #
# The app hands the entry's choice to common
# --------------------------------------------------------------------------- #
def _entry(**extra):
    return {"restore_id": "LAB_PG", "db_type": "postgresql", "server_id": "SRC-PG",
            "target_server_id": "DST-PG", "backup_dir": "/opt/db_ops/backup/PG",
            "source_backup_host_dir": "/opt/db_ops/backup/PG", "target_backup_dir": "/opt/stage",
            "script": "assets/restore/postgresql/pg_restore_basebackup.sh",
            "time_window": {"repeat_interval": 3600}, "cleanup_retention": 7200,
            "integrity": {"copy_max_retry": 3}, **extra}


def _parsed(**extra):
    from dbabrain.backup_restore.restore_script import _script_restore

    entry = _entry(**extra)
    return _script_restore(0, entry, entry["restore_id"])


def test_a_script_entry_reads_its_copy_selection_and_refuses_a_misspelling():
    assert _parsed().copy_selection == "chain"
    job = _parsed(copy_selection="WINDOW", copy_recent_hours=6)
    assert (job.copy_selection, job.copy_recent_hours) == ("window", 6)
    with pytest.raises(ValueError, match="copy_selection"):
        _parsed(copy_selection="windows")


@pytest.mark.parametrize("selection,hours,by_position,window_hours", [
    ("chain", 24, True, None),
    ("window", 6, True, 6),
    ("window", 0, False, None),       # a window with no limit is the whole directory
])
def test_the_copy_states_the_chain_read_by_position_and_the_window_the_entry_chose(
        monkeypatch, selection, hours, by_position, window_hours):
    from dbabrain.backup_restore import restore_script
    from dbabrain.lib.restore.position_chain import Chosen

    job = _parsed(copy_selection=selection, copy_recent_hours=hours)
    chain = ["base/20261003T050007Z_FULL/", "wal/000000010000000000000043"]
    monkeypatch.setattr(restore_script, "_position_chain", lambda *_a, **_k: Chosen(
        engine="postgresql", include=tuple(chain), paths=(), members=("20261003T050007Z_FULL",), logs=1,
        first_log="000000010000000000000043", last_log="000000010000000000000043", reached=False, said="by LSN"))
    sent: list[tuple[str, dict]] = []

    def run(command, request, **_kw):
        sent.append((command, request))
        if command == "prepare-staging" and request.get("plan_only"):
            # The command reads the chain itself when it is asked to, and answers what it settled on.
            return {"include": chain if "chain" in request else list(request["include"]), "files": []}
        return {}

    monkeypatch.setattr(restore_script.common_cli, "run", run)
    monkeypatch.setattr(restore_script, "_ssh_login", lambda *_a, **_k: {"host": "192.0.2.10"})
    source = type("S", (), {"container_name": ""})()

    out = restore_script.transfer_backup_to_target(job, source=source, target=source, data_dir=None,
                                                   prune=False)

    # The plan, then - nothing being selected on this fake source - the one round a copy always makes.
    assert [command for command, _request in sent] == ["prepare-staging", "prepare-staging", "finish-staging"]
    plan, staged = sent[0][1], sent[1][1]
    assert plan["plan_only"] is True and "plan_only" not in staged
    # Never asked of common's layout rule: the chain is the catalog's, stated.
    assert "chain" not in plan and "chain" not in staged
    assert plan["include"] == staged["include"] == out["include"] == (chain if by_position else [])
    assert plan.get("window_hours") == staged.get("window_hours") == window_hours
    assert out["copy_selection"] == selection
