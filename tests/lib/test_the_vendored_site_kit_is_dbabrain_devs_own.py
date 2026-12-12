"""The site kit the report pages carry is dbabrain.dev's, copied whole - never edited here (1.523).

The kit's rule (kit/README.md, the owner 2026-11-20): a change to the look is made in the kit first, with its
version raised, then copied to the app. A copy edited in place would drift from the kit at the same version
number, and dbabrain.dev/reports/ - the same pages under the site's own kit.css - would no longer match what a
node shows. When the dbabrain.dev repository is beside this one, each vendored file must equal the kit's file of
the same path; elsewhere (CI, the public tree) the check is skipped, like the other cross-repository checks.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dbabrain.lib import page_kit

KIT = Path(__file__).resolve().parents[3] / "dbabrain.dev" / "kit"


def _text(path: Path) -> bytes:
    # Line endings are the checkout's, not the file's: compare what each says.
    return path.read_bytes().replace(b"\r\n", b"\n")


@pytest.mark.skipif(not KIT.is_dir(), reason="the dbabrain.dev repository is not beside this one")
def test_every_vendored_file_equals_the_kits_file_of_the_same_path():
    vendored = sorted(p for p in page_kit.SITE_KIT_DIR.rglob("*") if p.is_file())
    assert vendored
    differ = [str(p.relative_to(page_kit.SITE_KIT_DIR)) for p in vendored
              if _text(p) != _text(KIT / p.relative_to(page_kit.SITE_KIT_DIR))]
    assert not differ, f"edit the kit in dbabrain.dev first, raise its version, then copy: {differ}"


def test_the_copy_carries_the_frames_script_and_the_icons_licence():
    for name in ("VERSION", "kit.css", "kit.js", "bs/kit-bs.css", "icons/LICENSE"):
        assert (page_kit.SITE_KIT_DIR / name).is_file(), name
    version = (page_kit.SITE_KIT_DIR / "VERSION").read_text(encoding="utf-8").strip()
    assert (page_kit.SITE_KIT_DIR / "kit.js").read_text(encoding="utf-8").startswith(f"// Site kit {version}:")
    assert (page_kit.SITE_KIT_DIR / "kit.css").read_text(encoding="utf-8").startswith(f"/* Site kit {version}:")
