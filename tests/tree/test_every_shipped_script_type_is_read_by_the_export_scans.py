"""Every kind of script the package ships is read by the export's scans (2026-12-09).

The VBScript collectors for a host reached over WMI shipped in the wheel from 2.88.24, but `.vbs` was in neither
the export's text types nor the identifier scan's: the first real export of 2.1 refused eight files as binaries a
text scanner cannot read - and had they been allow-listed instead, their comments about the hosts they were written
for would never have been read (the v0.4.0 leak was an unread `.html`). `--plan-only`, the commit gate, never opens
a file, so only the release found it. This walks the package for every script suffix it holds and holds both lists
to them.
"""

from __future__ import annotations

from pathlib import Path

from dbabrain.common.identifier_scan import DEFAULT_EXTENSIONS
from dbabrain.control.export_public import TEXT_SUFFIXES

PACKAGE = Path(__file__).resolve().parents[2] / "dbabrain"
SCRIPTS = {".py", ".sql", ".sh", ".ps1", ".bat", ".cmd", ".vbs", ".html", ".j2", ".json", ".md"}


def _shipped_suffixes() -> set[str]:
    return {path.suffix.lower() for path in PACKAGE.rglob("*")
            if path.is_file() and "__pycache__" not in path.parts and path.suffix.lower() in SCRIPTS}


def test_the_package_ships_vbscript():
    assert ".vbs" in _shipped_suffixes()


def test_every_script_type_shipped_is_text_to_the_export():
    assert _shipped_suffixes() <= set(TEXT_SUFFIXES) | {".html", ".j2"}


def test_every_script_type_shipped_is_read_by_the_identifier_scan():
    assert _shipped_suffixes() <= set(DEFAULT_EXTENSIONS)
