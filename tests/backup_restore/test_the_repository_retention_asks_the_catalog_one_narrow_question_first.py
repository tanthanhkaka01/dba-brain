"""Each offload pass asks the catalog one narrow question before it plans the repository's retention or encryption.

The pass runs about every second. Its retention asked "is any copy older than the shortest window?" before reading the
server's whole set of copies, and the newest chain's full - never expired, rule 2 - always was: every pass read the
17,554 copies of the store's server and planned nothing. Its late encryption read every copy and every encrypted row
of the entry to keep the difference, to find none (ORD 559, 2026-12-16). Now the retention asks for a copy past its
OWN type's window and older than its database's newest chain on the repository, and the encryption takes the
difference in the store.
"""

from __future__ import annotations

import pytest

from dbabrain.db.backup_catalog import BackupCatalogStore

NOW_WINDOWS = {"FULL_BASE": "2026-12-02T00:00:00Z", "WAL": "2026-12-09T00:00:00Z"}  # 14 d and 7 d before 12-16


@pytest.fixture
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    return store


def _copy(catalog, name: str, file_type: str, ended: str, *, database: str = "app", verified: bool = True) -> int:
    file_id = catalog.record_backup_file(
        server_id="PG", backup_id="PG_ENTRY", engine="postgresql", file_name=name, file_type=file_type,
        file_path=f"/b/{name}", host_path=f"/b/{name}", verdict="ok", size_bytes=1, database_name=database,
        checksum_after_backup="0" * 64, backup_ended_at=ended)
    if verified:
        run = catalog.start_restore_run(action="offload", restore_id="PG_ENTRY", source_server_id="PG",
                                        target_server_id="REPO", copy_max_retry=3, started_at=ended)
        catalog.set_backup_file(file_id, offload_state="verified", offload_server_id="REPO",
                                offload_path=f"/r/{name}", offload_run_id=run, offload_verified_at=ended)
    return file_id


def _asks(catalog, other: str | None = None) -> bool:
    return catalog.has_expirable_copy(backup_id="PG_ENTRY", before_by_type=NOW_WINDOWS, before_other=other)


def test_the_newest_chains_old_full_alone_is_no_reason_to_plan(catalog):
    _copy(catalog, "base1", "FULL_BASE", "2026-11-01T00:00:00Z")
    _copy(catalog, "wal1", "WAL", "2026-11-01T01:00:00Z")

    assert _asks(catalog) is False


def test_an_older_chains_copy_past_its_own_window_is(catalog):
    _copy(catalog, "base1", "FULL_BASE", "2026-11-01T00:00:00Z")
    _copy(catalog, "wal1", "WAL", "2026-11-01T01:00:00Z")
    _copy(catalog, "base2", "FULL_BASE", "2026-12-10T00:00:00Z")

    assert _asks(catalog) is True


def test_an_older_chain_still_inside_its_own_window_is_not(catalog):
    _copy(catalog, "base1", "FULL_BASE", "2026-12-05T00:00:00Z")
    _copy(catalog, "wal1", "WAL", "2026-12-10T00:00:00Z")
    _copy(catalog, "base2", "FULL_BASE", "2026-12-12T00:00:00Z")

    assert _asks(catalog) is False


def test_a_database_with_no_full_on_the_repository_expires_nothing(catalog):
    _copy(catalog, "base1", "FULL_BASE", "2026-11-01T00:00:00Z", verified=False)
    _copy(catalog, "wal1", "WAL", "2026-11-01T01:00:00Z")

    assert _asks(catalog) is False


def test_a_type_named_by_no_window_goes_by_the_others_and_a_certificate_never(catalog):
    _copy(catalog, "base2", "FULL_BASE", "2026-12-10T00:00:00Z")
    _copy(catalog, "cert", "CERT", "2026-11-01T00:00:00Z")
    assert _asks(catalog, other="2026-12-02T00:00:00Z") is False

    _copy(catalog, "manifest", "MANIFEST", "2026-11-01T02:00:00Z")
    assert _asks(catalog, other="2026-12-02T00:00:00Z") is True
    assert _asks(catalog, other=None) is False


def test_the_copies_to_encrypt_are_those_with_no_encrypted_row(catalog):
    from dbabrain.db.repository_encryption_store import RepositoryEncryptionStore

    done = _copy(catalog, "wal1", "WAL", "2026-12-10T00:00:00Z")
    left = _copy(catalog, "wal2", "WAL", "2026-12-11T00:00:00Z")
    assert {row["file_id"] for row in catalog.repository_copies_to_encrypt(backup_id="PG_ENTRY")} == {done, left}

    pytest.importorskip("pyrage")
    from dbabrain.lib import vault_file as V

    encryption = RepositoryEncryptionStore(catalog.target)
    identity, recipient = V.new_identity()
    key = encryption.add_key(server_id="PG", identity=identity, recipient=recipient, created_at="2026-12-01T00:00:00Z",
                             days=90, passphrase="pw", created_by="t")
    encryption.mark_row_done(file_id=done, backup_id="PG_ENTRY", repository_server_id="REPO", encrypted_files=1,
                             key_id=key["key_id"])

    assert [row["file_id"] for row in catalog.repository_copies_to_encrypt(backup_id="PG_ENTRY")] == [left]
