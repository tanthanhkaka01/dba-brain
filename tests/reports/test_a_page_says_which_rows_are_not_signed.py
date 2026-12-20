"""The backup pages say which catalog rows are not signed by this node's data key (2.4.0.1, phase 2.6).

Since phase 2.5 a restore, a copy, a prune and a release refuse a catalog row that does not verify (rule R61). An
operator who learns it only when a drill is refused at 3 a.m. has learnt it too late: the page that lists the files
says it first - a line above the table counting them ("restore refuses them"), the count in the table's summary, and
each such file marked NOT SIGNED with why. A node that holds no data key cannot read the signatures: the page says
so once and marks nothing, rather than marking every row.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from dbabrain.db import data_signing
from dbabrain.db.backup_catalog import BackupCatalogStore
from dbabrain.reports import backup_catalog_sections as sections

SHA = "a" * 64
SERVER = "ACME-192-0-2-197"
SHARED_JS = Path(__file__).resolve().parents[2] / "dbabrain" / "reports" / "templates" / "backup_files.js"
NODE = shutil.which("node")


@pytest.fixture
def catalog(tmp_path):
    store = BackupCatalogStore(tmp_path / "catalog.sqlite")
    store.initialize()
    return store


def _backup(catalog, name):
    return catalog.record_backup_file(
        server_id=SERVER, database_name="SALESDB", engine="sqlserver", file_name=name, file_type="LOG",
        file_path=f"/b/{name}", checksum_after_backup=SHA, size_bytes=40960, verdict="ok",
        backup_ended_at="2026-12-19T02:42:10Z")


def _unsign(catalog, file_id):
    with catalog.connect() as conn:
        conn.execute("UPDATE backup_files SET row_sig = NULL WHERE file_id = ?", (file_id,))


def _section(catalog):
    rows = catalog.server_backup_files(SERVER)
    return sections.build_files(rows, catalog.server_restore_files(SERVER), server_id=SERVER,
                                signatures=sections.load_signatures(catalog, rows))


def test_a_file_this_node_signed_is_not_marked(catalog):
    _backup(catalog, "SALESDB_LOG_1.trn")

    section = _section(catalog)

    assert section["files"][0]["signature"] is None and section["unsigned"] == 0


def test_a_file_whose_row_does_not_verify_is_marked_with_its_state_and_why(catalog):
    _backup(catalog, "SALESDB_LOG_1.trn")
    _unsign(catalog, _backup(catalog, "SALESDB_LOG_2.trn"))

    section = _section(catalog)

    marked = {f["name"]: f["signature"] for f in section["files"]}
    assert marked["SALESDB_LOG_1.trn"] is None
    assert marked["SALESDB_LOG_2.trn"] == {"state": "unsigned", "reason": "this backup_file carries no signature"}
    assert section["unsigned"] == 1


def test_the_fleet_table_counts_them_too(catalog):
    _unsign(catalog, _backup(catalog, "SALESDB_LOG_1.trn"))
    rows = catalog.server_backup_files(SERVER)

    fleet = sections.build_fleet({SERVER: (rows, [])}, signatures=sections.load_signatures(catalog, rows))

    assert fleet["unsigned"] == 1 and fleet["signaturesUnread"] is None


class _NoKey:
    def file_verdicts(self, *_a, **_k):
        raise data_signing.NoDataKey("this node holds no data key - renew its certificate")


def test_a_node_without_its_data_key_says_so_once_and_marks_nothing():
    rows = [{"file_id": 1, "server_id": SERVER}]

    found = sections.load_signatures(_NoKey(), rows)

    assert found == {"refused": {}, "unread": "this node holds no data key - renew its certificate"}


def _render(section):
    script = (
        'const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",\'"\':"&quot;"}[c]));\n'
        'const when = v => v ? String(v) : "";\n'
        + SHARED_JS.read_text(encoding="utf-8")
        + f"\nprocess.stdout.write(backupFilesBlock({json.dumps(section, default=str)}, {{fleet: false}}));\n")
    done = subprocess.run([NODE, "-"], input=script, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_page_says_how_many_rows_restore_refuses_and_marks_each(catalog):
    _backup(catalog, "SALESDB_LOG_1.trn")
    _unsign(catalog, _backup(catalog, "SALESDB_LOG_2.trn"))

    page = _render(_section(catalog))

    assert "1 catalog row(s) are not signed by\n       this node's data key - restore refuses them" in page
    assert '<span class="sev crit" title="this backup_file carries no signature">NOT SIGNED</span>' in page
    assert "1 not signed" in page
    assert "<details class=\"fold\" id=\"backupFiles\" open>" in page, "a problem opens the section"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_a_page_with_every_row_signed_says_nothing_of_it(catalog):
    _backup(catalog, "SALESDB_LOG_1.trn")

    page = _render(_section(catalog))

    assert "NOT SIGNED" not in page and "not signed" not in page


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_a_page_built_without_the_key_says_the_signatures_were_not_read(catalog):
    _backup(catalog, "SALESDB_LOG_1.trn")
    rows = catalog.server_backup_files(SERVER)
    section = sections.build_files(rows, [], server_id=SERVER, signatures=sections.load_signatures(_NoKey(), rows))

    page = _render(section)

    assert "Signatures not read: this node holds no data key - renew its certificate" in page
    assert "NOT SIGNED" not in page
