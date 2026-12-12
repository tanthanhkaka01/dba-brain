"""The repository's age keys and every file encrypted with them (0.37.0).

Two append-only tables - nothing here deletes a row or rewrites a key:

* ``repository_keys`` - one row per key: the server_id it serves, its public half (``recipient``),
  its private half ENCRYPTED with the secret store's passphrase (PBKDF2 + Fernet, a salt per row),
  when it was made and when it stops encrypting (``encrypt_until``, fixed at creation:
  :mod:`dbabrain.lib.repository_keys`). An expired key stays for ever - every file encrypted with it
  needs it. The private half is also sealed as a file for dbabrain and the offline recovery key
  (:mod:`dbabrain.backup_restore.repository_encryption`), so a lost passphrase is not a lost key.
  When the passphrase changes (1.0.0, 1.411) a key's row is never rewritten: it is copied into a new
  row sealed with the new passphrase and the old one is retired (``retired_at``, ``replaced_by``) -
  :mod:`dbabrain.db.envelope_generations`. One ACTIVE row per recipient; a file's ``key_id`` that names
  a retired row is followed to the active row of the same recipient.
* ``repository_encrypted_rows`` - one row per CATALOG row whose every file is encrypted, proven and
  its plain file deleted on the repository (a base backup directory is several files);
* ``repository_encrypted_files`` - one row per file encrypted on the repository: the catalog row it
  belongs to (``file_id``), the plain file and the ``.age`` file with each one's bytes and sha256,
  the key, the age version, when it was encrypted, proven (decrypted back to the plain facts) and
  when the plain file was deleted on the repository. What the operator asked the catalog to say:
  *encrypted or not, how, with which key, where the key is*.
"""

from __future__ import annotations

import json
from typing import Any

from dbabrain.db import backend as backend_mod
from dbabrain.db import store_keys
from dbabrain.db import envelope_generations as G
from dbabrain.db.backend import StoreTarget
from dbabrain.db.store import utc_now_text
from dbabrain.lib import errors
from dbabrain.lib import repository_keys as K
from dbabrain.lib import secret_text

#: 2 (1.0.0, 1.411): the retire columns; UNIQUE (recipient) over the active rows only.
#: 3 (2.1.0, 1.531): the foreign keys to repository_keys and backup_files - dbabrain.db.store_keys.
REPOSITORY_ENCRYPTION_SCHEMA_VERSION = 3

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS repository_keys
(
    key_id INTEGER PRIMARY KEY AUTOINCREMENT,
    server_id VARCHAR(4000) NOT NULL,
    algorithm VARCHAR(4000) NOT NULL,
    recipient VARCHAR(4000) NOT NULL,
    identity_envelope JSON NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    encrypt_until TIMESTAMPTZ NOT NULL,
    lifetime_days INTEGER NOT NULL,
    created_by VARCHAR(4000) NOT NULL,
    sealed_file VARCHAR(4000) NULL,
    proven_at TIMESTAMPTZ NULL,
    retired_at TIMESTAMPTZ NULL,
    replaced_by INTEGER NULL,
    retired_reason VARCHAR(4000) NULL
);

CREATE INDEX IF NOT EXISTS ix_repository_keys_server ON repository_keys (server_id, encrypt_until);

CREATE TABLE IF NOT EXISTS repository_encrypted_files
(
    encrypted_file_id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id INTEGER NOT NULL,
    backup_id VARCHAR(4000) NOT NULL,
    server_id VARCHAR(4000) NOT NULL,
    repository_server_id VARCHAR(4000) NOT NULL,
    plain_path VARCHAR(4000) NOT NULL,
    plain_size_bytes INTEGER NOT NULL,
    plain_sha256 VARCHAR(4000) NOT NULL,
    encrypted_path VARCHAR(4000) NOT NULL,
    encrypted_size_bytes INTEGER NOT NULL,
    encrypted_sha256 VARCHAR(4000) NOT NULL,
    algorithm VARCHAR(4000) NOT NULL,
    key_id INTEGER NOT NULL,
    age_version VARCHAR(4000) NOT NULL DEFAULT '',
    encrypted_at TIMESTAMPTZ NOT NULL,
    proven_at TIMESTAMPTZ NULL,
    plain_deleted_at TIMESTAMPTZ NULL,
    CONSTRAINT uq_repository_encrypted_files_path UNIQUE (repository_server_id, encrypted_path)
);

CREATE INDEX IF NOT EXISTS ix_repository_encrypted_files_file ON repository_encrypted_files (file_id);

CREATE TABLE IF NOT EXISTS repository_encrypted_rows
(
    file_id INTEGER PRIMARY KEY,
    backup_id VARCHAR(4000) NOT NULL,
    repository_server_id VARCHAR(4000) NOT NULL,
    encrypted_files INTEGER NOT NULL,
    key_id INTEGER NOT NULL,
    completed_at TIMESTAMPTZ NOT NULL
);
"""


class RepositoryEncryptionError(errors.OperationFailed):
    """The key ring or the record refused."""


class RepositoryEncryptionStore:
    def __init__(self, source: Any, *, key: str | None = None, password: str | None = None) -> None:
        self.target = StoreTarget.coerce(source, key=key, password=password)

    @classmethod
    def from_config(cls, config: Any, **kwargs: Any) -> "RepositoryEncryptionStore":
        return cls(StoreTarget.from_config(config, **kwargs))

    def connect(self):
        return self.target.connect()

    def initialize(self) -> None:
        if backend_mod.schema_is_ready("RepositoryEncryptionStore", self.target):
            return
        if backend_mod.remote_schema_is_current(self.target, "RepositoryEncryptionStore",
                                                REPOSITORY_ENCRYPTION_SCHEMA_VERSION):
            backend_mod.mark_schema_ready("RepositoryEncryptionStore", self.target)
            return
        self.target.prepare()
        with self.connect() as conn:
            backend_mod.acquire_schema_lock(conn)
            conn.executescript(SCHEMA_SQL)
            G.migrate(conn, self.target.store.backend, table="repository_keys",
                      old_constraint="uq_repository_keys_recipient", index="uq_repository_keys_recipient_active",
                      unique_columns=("recipient",), schema_sql=SCHEMA_SQL)
            if self.target.is_sqlite or store_keys.hold_foreign_keys(conn, store_keys.REPOSITORY_TABLES):
                backend_mod.record_schema_version(conn, "RepositoryEncryptionStore", REPOSITORY_ENCRYPTION_SCHEMA_VERSION)
        backend_mod.mark_schema_ready("RepositoryEncryptionStore", self.target)

    # ------------------------------------------------------------------ #
    # Keys
    # ------------------------------------------------------------------ #
    def add_key(self, *, server_id: str, identity: str, recipient: str, created_at: str, days: int,
                passphrase: str, created_by: str) -> dict[str, Any]:
        if not passphrase:
            raise RepositoryEncryptionError("no passphrase: a key's private half is never stored in clear.")
        if not K.IDENTITY.match(identity) or not K.RECIPIENT.match(recipient):
            raise RepositoryEncryptionError("not an age key pair.")
        until = K.time_text(K.encrypt_until(K.parse_time(created_at, "created_at"), days))
        envelope = json.dumps(secret_text.encrypt_secret_text({"identity": identity}, passphrase))
        self.initialize()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO repository_keys (server_id, algorithm, recipient, identity_envelope, created_at, "
                "encrypt_until, lifetime_days, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (server_id, K.ALGORITHM, recipient, envelope, created_at, until, int(days), created_by))
        row = self.key_by_recipient(recipient)
        if row is None:
            raise RepositoryEncryptionError("the key was written and cannot be read back.")
        return row

    def mark_key_sealed(self, key_id: int, *, sealed_file: str) -> None:
        """The key's sealed file is written and proven - only then may it encrypt."""
        with self.connect() as conn:
            conn.execute("UPDATE repository_keys SET sealed_file = ?, proven_at = ? WHERE key_id = ? "
                         "AND proven_at IS NULL", (sealed_file, utc_now_text(), int(key_id)))

    def keys(self, *, server_id: str | None = None, include_retired: bool = False) -> list[dict[str, Any]]:
        """Every active key (no private half), oldest first; with ``include_retired`` the retired
        generations too - what a page that names a file's ``key_id`` needs."""
        self.initialize()
        active = "" if include_retired else " AND retired_at IS NULL"
        with self.connect() as conn:
            if server_id is None:
                rows = conn.execute(f"SELECT * FROM repository_keys WHERE 1 = 1{active} ORDER BY key_id").fetchall()
            else:
                rows = conn.execute(f"SELECT * FROM repository_keys WHERE server_id = ?{active} ORDER BY key_id",
                                    (server_id,)).fetchall()
        return [{k: v for k, v in dict(r).items() if k != "identity_envelope"} for r in rows]

    def key(self, key_id: int) -> dict[str, Any] | None:
        self.initialize()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM repository_keys WHERE key_id = ?", (int(key_id),)).fetchone()
        return {k: v for k, v in dict(row).items() if k != "identity_envelope"} if row is not None else None

    def key_by_recipient(self, recipient: str) -> dict[str, Any] | None:
        self.initialize()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM repository_keys WHERE recipient = ? AND retired_at IS NULL",
                               (recipient,)).fetchone()
        return {k: v for k, v in dict(row).items() if k != "identity_envelope"} if row is not None else None

    def identity(self, key_id: int, *, passphrase: str) -> str:
        """The key's private half - for decrypting, which an expired key still does."""
        self.initialize()
        with self.connect() as conn:
            row = conn.execute("SELECT identity_envelope, recipient, retired_at FROM repository_keys "
                               "WHERE key_id = ?", (int(key_id),)).fetchone()
            if row is not None and row["retired_at"]:
                # A retired generation: the same key, sealed with an earlier passphrase (1.411).
                row = conn.execute("SELECT identity_envelope, recipient, retired_at FROM repository_keys "
                                   "WHERE recipient = ? AND retired_at IS NULL", (row["recipient"],)).fetchone()
        if row is None:
            raise RepositoryEncryptionError(f"no repository key {key_id}.")
        try:
            identity = secret_text.decrypt_secret_text(json.loads(row["identity_envelope"]), passphrase)["identity"]
        except Exception as exc:  # noqa: BLE001 - named, with the key
            raise RepositoryEncryptionError(f"repository key {key_id} cannot be decrypted: "
                                            f"{type(exc).__name__}: {exc}") from exc
        return str(identity)

    def reseal(self, conn: Any, *, old_passphrase: str, new_passphrase: str, reason: str) -> list[dict[str, Any]]:
        """Every active key re-sealed with *new_passphrase* as a new row, the old row retired - on the
        caller's connection (:func:`dbabrain.db.envelope_generations.reseal`)."""
        return G.reseal(conn, table="repository_keys", id_column="key_id", envelope_column="identity_envelope",
                        unique_columns=("recipient",), old_passphrase=old_passphrase,
                        new_passphrase=new_passphrase, reason=reason)

    # ------------------------------------------------------------------ #
    # Encrypted files
    # ------------------------------------------------------------------ #
    def record_encrypted(self, **values: Any) -> dict[str, Any]:
        columns = ("file_id", "backup_id", "server_id", "repository_server_id", "plain_path", "plain_size_bytes",
                   "plain_sha256", "encrypted_path", "encrypted_size_bytes", "encrypted_sha256", "key_id",
                   "age_version", "encrypted_at")
        missing = [c for c in columns if values.get(c) in (None, "") and c != "age_version"]
        if missing:
            raise RepositoryEncryptionError(f"an encrypted file is recorded with every fact; missing {', '.join(missing)}.")
        row = {c: ((values.get(c) or "") if c == "age_version" else values[c]) for c in columns}
        row["algorithm"] = K.ALGORITHM
        self.initialize()
        with self.connect() as conn:
            conn.execute(f"INSERT INTO repository_encrypted_files ({', '.join(row)}) "
                         f"VALUES ({', '.join('?' for _ in row)})", tuple(row.values()))
        found = self.encrypted_file(repository_server_id=values["repository_server_id"],
                                    encrypted_path=values["encrypted_path"])
        if found is None:
            raise RepositoryEncryptionError("the encrypted file was recorded and cannot be read back.")
        return found

    def mark_proven(self, encrypted_file_id: int) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE repository_encrypted_files SET proven_at = ? WHERE encrypted_file_id = ? "
                         "AND proven_at IS NULL", (utc_now_text(), int(encrypted_file_id)))

    def mark_plain_deleted(self, encrypted_file_id: int) -> None:
        row = self.encrypted_file_by_id(encrypted_file_id)
        if row is None or not row.get("proven_at"):
            raise RepositoryEncryptionError(f"encrypted file {encrypted_file_id} is not proven - its plain file "
                                            "may not be deleted.")
        with self.connect() as conn:
            conn.execute("UPDATE repository_encrypted_files SET plain_deleted_at = ? WHERE encrypted_file_id = ? "
                         "AND plain_deleted_at IS NULL", (utc_now_text(), int(encrypted_file_id)))

    def encrypted_file(self, *, repository_server_id: str, encrypted_path: str) -> dict[str, Any] | None:
        self.initialize()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM repository_encrypted_files WHERE repository_server_id = ? AND "
                               "encrypted_path = ?", (repository_server_id, encrypted_path)).fetchone()
        return dict(row) if row is not None else None

    def encrypted_file_by_id(self, encrypted_file_id: int) -> dict[str, Any] | None:
        self.initialize()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM repository_encrypted_files WHERE encrypted_file_id = ?",
                               (int(encrypted_file_id),)).fetchone()
        return dict(row) if row is not None else None

    def mark_row_done(self, *, file_id: int, backup_id: str, repository_server_id: str, encrypted_files: int,
                      key_id: int) -> None:
        if encrypted_files < 1:
            raise RepositoryEncryptionError(f"catalog row {file_id}: no file encrypted - not done.")
        self.initialize()
        with self.connect() as conn:
            if conn.execute("SELECT 1 FROM repository_encrypted_rows WHERE file_id = ?", (int(file_id),)).fetchone():
                return
            conn.execute("INSERT INTO repository_encrypted_rows (file_id, backup_id, repository_server_id, "
                         "encrypted_files, key_id, completed_at) VALUES (?, ?, ?, ?, ?, ?)",
                         (int(file_id), backup_id, repository_server_id, int(encrypted_files), int(key_id),
                          utc_now_text()))

    def done_rows(self, *, backup_id: str) -> dict[int, dict[str, Any]]:
        """The catalog rows of an entry whose repository copy is wholly encrypted, by file_id."""
        self.initialize()
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM repository_encrypted_rows WHERE backup_id = ?", (backup_id,)).fetchall()
        return {int(r["file_id"]): dict(r) for r in rows}

    def proven_under(self, *, repository_server_id: str, folder: str) -> dict[str, dict[str, Any]]:
        """Every PROVEN encrypted file under ``folder`` on that repository, by its ``.age`` path - what
        a restore from the repository decrypts, and nothing else."""
        self.initialize()
        prefix = folder.rstrip("/") + "/"
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM repository_encrypted_files WHERE repository_server_id = ? AND proven_at IS NOT NULL "
                "AND substr(encrypted_path, 1, ?) = ? ORDER BY encrypted_file_id",
                (repository_server_id, len(prefix), prefix)).fetchall()
        return {str(r["encrypted_path"]): dict(r) for r in rows}

    def files_for_server(self, *, server_id: str, repository_server_id: str) -> list[dict[str, Any]]:
        """Every encrypted file of one server's backups on one repository, proven or not - what the
        repository check expects there (a pass that stopped between encrypting and proving left one)."""
        self.initialize()
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM repository_encrypted_files WHERE server_id = ? AND repository_server_id = ? "
                "ORDER BY encrypted_file_id", (server_id, repository_server_id)).fetchall()
        return [dict(r) for r in rows]

    def files_of_many(self, file_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
        """:meth:`files_of` for many catalog rows, one read per 500."""
        self.initialize()
        found: dict[int, list[dict[str, Any]]] = {}
        ids = sorted({int(f) for f in file_ids})
        with self.connect() as conn:
            for start in range(0, len(ids), 500):
                chunk = ids[start:start + 500]
                marks = ", ".join("?" for _ in chunk)
                for row in conn.execute(f"SELECT * FROM repository_encrypted_files WHERE file_id IN ({marks}) "
                                        "ORDER BY encrypted_file_id", tuple(chunk)).fetchall():
                    found.setdefault(int(row["file_id"]), []).append(dict(row))
        return found

    def files_of_backup(self, *, backup_id: str) -> dict[int, list[dict[str, Any]]]:
        """:meth:`files_of` for every catalog row of one entry, in ONE read, by file_id.

        Every offload pass asks which of the entry's rows are sealed. Asked row by row it was one
        connection per row ever encrypted: a LOG entry of ~10,000 rows took 13 minutes a pass on
        2026-11-20, its 15-minute cadence was nearly outrun, and its sources waited ~2 hours to be
        released - growing by ~90 s a day as the entry's history grew."""
        self.initialize()
        found: dict[int, list[dict[str, Any]]] = {}
        with self.connect() as conn:
            for row in conn.execute("SELECT * FROM repository_encrypted_files WHERE backup_id = ? "
                                    "ORDER BY encrypted_file_id", (backup_id,)).fetchall():
                found.setdefault(int(row["file_id"]), []).append(dict(row))
        return found

    def files_of(self, file_id: int) -> list[dict[str, Any]]:
        """Every encrypted file of one catalog row (a base backup directory has several)."""
        self.initialize()
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM repository_encrypted_files WHERE file_id = ? "
                                "ORDER BY encrypted_file_id", (int(file_id),)).fetchall()
        return [dict(r) for r in rows]
