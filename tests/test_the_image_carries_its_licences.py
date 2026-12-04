"""The container image carries the licenses of what it ships, and nothing it may not redistribute (1.5.0, 1.461).

Why it matters: a license audit of 1.4.0 (2026-11-30) found the published image without DBA Brain's own LICENSE
and NOTICE, with Microsoft's license texts stripped by Ubuntu's minimal image, and with mssql-tools18, whose
license forbids distributing it "to run on a platform other than the Windows platform". The package and the
repository were in order; the image is what is redistributed most, and a Dockerfile edit can undo any of this
without a word.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DOCKERFILE = (REPO / "Dockerfile").read_text(encoding="utf-8")


def _install_lines() -> list[str]:
    return [line for line in DOCKERFILE.splitlines() if "apt-get" in line and " install " in line]


def test_the_image_does_not_install_mssql_tools18():
    assert not any("mssql-tools" in line for line in _install_lines())
    assert "/opt/mssql-tools18/bin" not in DOCKERFILE.split("PATH=", 1)[1].split("\n", 1)[0]


def test_sqlcmd_is_go_sqlcmd_pinned_by_its_digest_with_its_license():
    assert re.search(r"ARG GO_SQLCMD_VERSION=v\d+\.\d+\.\d+", DOCKERFILE)
    assert re.search(r"ARG GO_SQLCMD_SHA256=[0-9a-f]{64}", DOCKERFILE)
    assert re.search(r"ARG GO_SQLCMD_LICENSE_SHA256=[0-9a-f]{64}", DOCKERFILE)
    assert DOCKERFILE.count("sha256sum -c -") >= 2
    assert "/usr/share/doc/go-sqlcmd" in DOCKERFILE


def test_microsofts_license_texts_stay_in_the_image():
    keep = DOCKERFILE.index("path-include=/usr/share/doc/msodbcsql")
    install = DOCKERFILE.index("msodbcsql18 powershell")
    assert keep < install, "the include must be written before the drivers are installed"


def test_the_image_carries_dbabrains_license_notice_and_third_party_notices():
    copy = next(line for line in DOCKERFILE.splitlines() if line.startswith("COPY pyproject.toml"))
    for name in ("LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md"):
        assert f" {name}" in copy, name
        assert (REPO / name).is_file(), name


def test_the_notices_name_what_is_bundled_and_what_the_image_holds():
    notice = (REPO / "NOTICE").read_text(encoding="utf-8")
    third = (REPO / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert "Tabler" in notice and "Bootstrap" in notice and "THIRD_PARTY_NOTICES.md" in notice
    assert "does not bundle" not in notice
    assert "Manrope" in notice and "SIL Open Font License" in notice
    for name in ("go-sqlcmd", "msodbcsql18", "paramiko", "pymssql", "LGPL", "GPL-3.0", "Tabler", "Manrope",
                 "Space Grotesk", "JetBrains Mono", "site kit"):
        assert name in third, name


def test_the_bundled_stylesheets_licenses_ship_in_the_package():
    pyproject = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    for name in ("vendor/tabler/LICENSE", "vendor/tabler/LICENSE-bootstrap.txt"):
        assert f'"{name}"' in pyproject, name
        assert (REPO / "dbabrain" / "lib" / name).is_file(), name
    assert '"vendor/site_kit/fonts/*/LICENSE"' in pyproject, "each font's OFL travels with it"
    for font in (REPO / "dbabrain" / "lib" / "vendor" / "site_kit" / "fonts").iterdir():
        assert (font / "LICENSE").is_file() and "SIL OPEN FONT LICENSE" in (font / "LICENSE").read_text(encoding="utf-8").upper(), font


def test_the_public_tree_carries_the_third_party_notices():
    from dbabrain.lib import distribution

    assert "THIRD_PARTY_NOTICES.md" in distribution.PUBLIC_PATHS
