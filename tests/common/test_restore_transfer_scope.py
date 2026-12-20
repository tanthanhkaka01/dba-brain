"""A restore must copy the chain it restores, not the whole backup history.

The transfer used to send the entire source backup directory, and ``prune_target_dir`` then
deleted whatever was past the target's retention. Because the source keeps 14 days and the target
8, the files in that gap were copied and deleted again on every run — measured on the CLOUD lab
as ``copied=1090 skipped=14495 pruned=1089`` on three consecutive runs, about 310 MB crossing an
internet link each time to be thrown away. The comment on the prune call assumed "whatever is old
here is old at the source too", which is only true when the two retentions agree.

PostgreSQL's chain is not chosen here at all since 2.2.0 (1.592): the names `<stamp>_FULL` /
`<stamp>_INCR` say what a backup is, not which base an incremental was taken FROM, and `wal/` whole was
17,058 segments (286 GB) where 64 were the chain. The restore reads the chain by LSN from the backup
catalog and states it as ``include``; asked to choose one from the folder, ``common`` refuses (the
operator, 2026-12-14: *remove the rule by name*). Oracle's layout does not name its chain either: an RMAN directory is flat
and its chain is a property of the catalog, not of the file names. Oracle is narrowed all the same,
by **asking RMAN** — `RESTORE DATABASE PREVIEW` for the datafile pieces, then the catalog for
everything recorded from that level 0 onward. The rule these tests pin is the distinction, not the
absence of narrowing: deriving an RMAN chain from `FREE_L0_<date>_...` file names is still
forbidden, because it is a second and weaker copy of logic RMAN already owns, and getting it wrong
does not fail loudly — DUPLICATE restores to whatever point the pieces present allow.

It matters at this size: the lab's directory reached 90 GB, of which the chain was ~5 GB, the rest
seven days of 45 MB controlfile autobackups written every 15 minutes.

The directory listing is the real one from the lab on 2026-08-04.
"""

from __future__ import annotations

import pytest

from dbabrain.common import backup_copy


# The chain moved into common with the copy (0.23.0); the job objects below are what the app
# holds, and these two lines are how it hands their values over.
def _transfer_include(job, client, source=None, point_in_time=""):
    return backup_copy.chain_include(job.db_type, client, source_dir=job.source_backup_host_dir,
                                     backup_dir=getattr(job, "backup_dir", ""),
                                     container=source.container_name if source else "",
                                     point_in_time=point_in_time)


LAB_LISTING = """\
/b/base/20260725T122854Z_FULL
/b/base/20260725T122857Z_INCR
/b/base/20260725T180522Z_INCR
/b/base/20260726T180136Z_FULL
/b/base/20260727T132956Z_FULL
/b/base/20260728T011007Z_FULL
/b/base/20260728T011010Z_INCR
/b/base/20260728T211213Z_INCR
/b/base/20260729T180315Z_INCR
/b/base/20260730T180209Z_INCR
/b/base/20260731T180522Z_INCR
/b/base/20260801T180602Z_INCR
/b/base/20260801T224721Z_INCR
/b/base/20260802T185220Z_FULL
/b/base/20260802T225227Z_FULL
/b/base/20260803T185512Z_INCR
/b/base/20260804T081733Z_INCR
"""


class _FakeStdout:
    def __init__(self, text):
        self._text = text.encode("utf-8")

    def read(self):
        return self._text


class _FakeClient:
    """Just enough paramiko to answer the one `ls` the chain selection makes."""

    def __init__(self, listing):
        self.listing = listing
        self.commands = []

    def open_stream(self, command, timeout_seconds=None):
        self.commands.append(command)
        return None, _FakeStdout(self.listing), None


class _Job:
    def __init__(self, db_type):
        self.db_type = db_type
        self.source_backup_host_dir = "/b"


@pytest.mark.parametrize("spelling", ["postgresql", "postgres", "PostgreSQL"])
def test_a_postgresql_chain_is_never_chosen_from_the_folder_names(spelling):
    """Whatever the folder holds - here 17 bases of five chains - nothing is listed and nothing chosen."""
    from dbabrain.common.backup_copy import ChainUnknownError

    client = _FakeClient(LAB_LISTING)
    with pytest.raises(ChainUnknownError, match="read by LSN from the backup catalog"):
        _transfer_include(_Job(spelling), client)
    assert client.commands == [], "the source is not even listed"


def test_a_postgresql_moment_is_refused_the_same_way():
    from dbabrain.common.backup_copy import ChainUnknownError

    with pytest.raises(ChainUnknownError, match="not chosen from the folder's names"):
        _transfer_include(_Job("postgresql"), _FakeClient(LAB_LISTING), point_in_time="2026-08-03T00:00:00Z")


@pytest.mark.parametrize("spelling", ["sqlserver", "mssql", "SQLServer"])
def test_a_sql_server_chain_is_never_chosen_from_the_folder_names_nor_copied_whole(spelling):
    """A layout it could not read was copied whole until 2.2.0 - here a folder with no FULL/DIFF/LOG at all. The
    chain is read by LSN from the catalog by the restore (1.592); asked here, nothing is listed and nothing copied."""
    from dbabrain.common.backup_copy import ChainUnknownError

    client = _FakeClient(LAB_LISTING)
    with pytest.raises(ChainUnknownError, match="SQL Server chain is not chosen from the folder's names"):
        _transfer_include(_Job(spelling), client)
    assert client.commands == [], "the source is not even listed"


# --------------------------------------------------------------------------- #
# Oracle: narrowed by the catalog, never by the file names
# --------------------------------------------------------------------------- #
RMAN_PREVIEW = """\
List of Backup Sets
BS Key  Type LV Size
  Piece Name: /opt/oracle/backup/dbops/FREE_L0_20260805_6q9auau9_4314_1_1.bkp
  Piece Name: /opt/oracle/backup/dbops/FREE_L0_20260805_6rmbuavm_4315_1_1.bkp
  Piece Name: /opt/oracle/backup/dbops/FREE_L0_20260805_6sfcub0f_4316_1_1.bkp
List of Archived Log Copies for database with db_unique_name FREE
  Name: /opt/oracle/oradata/fra/FREE/archivelog/2026_08_05/o1_mf_1_6041_o75yt05g_.arc
"""

# What the catalog answers for "every piece from that level 0 onward": the level 0 itself, the
# archivelog backups that roll it forward, a controlfile autobackup - and one handle that lives
# outside the directory being transferred.
CATALOG_HANDLES = """\
/opt/oracle/backup/dbops/FREE_L0_20260805_6q9auau9_4314_1_1.bkp
/opt/oracle/backup/dbops/FREE_L0_20260805_6rmbuavm_4315_1_1.bkp
/opt/oracle/backup/dbops/FREE_L0_20260805_6sfcub0f_4316_1_1.bkp
/opt/oracle/backup/dbops/arch_FREE_20260805_6mamtaaa_4310_1_1.bkp
/opt/oracle/backup/dbops/autobackup_c-1506701350-20260805-1c
/opt/oracle/fra/autobackup_c-1506701350-20260805-1d
"""


class _OracleClient:
    """Answers the newest log backup's SCN (none here), the RMAN preview and the catalog query, in that order."""

    def __init__(self, preview=RMAN_PREVIEW, handles=CATALOG_HANDLES):
        self.preview, self.handles = preview, handles
        self.commands = []

    def open_stream(self, command, timeout_seconds=None):
        self.commands.append(command)
        payload = ('{"next_change":null}\n' if "v$backup_redolog" in command
                   else self.preview if "rman target" in command else self.handles)
        return None, _FakeStdout(payload), None


class _OracleSource:
    container_name = "ora_dg_lab-primary"


class _OracleJob:
    db_type = "oracle"
    backup_dir = "/opt/oracle/backup/dbops"
    source_backup_host_dir = "/opt/db_ops/containers/ora_dg_lab/backup/dbops"


def test_oracle_copies_only_the_pieces_the_catalog_names():
    include = _transfer_include(
        _OracleJob(), _OracleClient(), source=_OracleSource())

    assert include == (
        "FREE_L0_20260805_6q9auau9_4314_1_1.bkp",
        "FREE_L0_20260805_6rmbuavm_4315_1_1.bkp",
        "FREE_L0_20260805_6sfcub0f_4316_1_1.bkp",
        "arch_FREE_20260805_6mamtaaa_4310_1_1.bkp",
        "autobackup_c-1506701350-20260805-1c",
    )


def test_a_piece_outside_the_transferred_directory_is_not_included():
    """The catalog knows handles anywhere on the source - an FRA copy has no counterpart here."""
    include = _transfer_include(
        _OracleJob(), _OracleClient(), source=_OracleSource())

    assert not any(name.endswith("-1d") for name in include)


def test_oracle_asks_rman_and_never_reads_the_file_names():
    """The guard on the whole design: the chain must come from RMAN, not from a directory listing."""
    client = _OracleClient()
    _transfer_include(_OracleJob(), client, source=_OracleSource())

    assert any("rman target" in c for c in client.commands)
    assert any("v$backup_piece" in c for c in client.commands)
    assert not any(c.lstrip().startswith("ls ") for c in client.commands)


def test_a_preview_that_names_no_pieces_is_refused():
    """No fallback to the whole directory (review 0.25.0, G2.9): the chain is unknown, so say so."""
    from dbabrain.common.backup_copy import ChainUnknownError

    with pytest.raises(ChainUnknownError, match="named no backup pieces"):
        _transfer_include(_OracleJob(), _OracleClient(preview="RMAN-06026: some targets not found\n"),
                          source=_OracleSource())


def test_a_catalog_answer_with_nothing_under_the_backup_dir_is_refused():
    from dbabrain.common.backup_copy import ChainUnknownError

    with pytest.raises(ChainUnknownError, match="does not hold the chain"):
        _transfer_include(_OracleJob(), _OracleClient(handles="/somewhere/else/piece.bkp\n"),
                          source=_OracleSource())


def test_oracle_without_a_source_container_is_refused():
    """Without a container there is nothing to ask, and guessing is what this must never do."""
    from dbabrain.common.backup_copy import ChainUnknownError

    with pytest.raises(ChainUnknownError, match="no container"):
        _transfer_include(_OracleJob(), _OracleClient())
