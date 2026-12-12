"""Every library DBA Brain installs is named in THIRD_PARTY_NOTICES.md, and none is under a license nobody reviewed (2.0.0).

Why it matters: the notices are written by hand, while the libraries are not chosen by hand. Every
requirement is a `>=` range, so the set pip resolves - the direct libraries and everything they pull in -
changes under a release without a line of this repository changing. A library that arrives that way is
redistributed in the container image the day it arrives, and the notices say nothing about it; one that
arrives under the GPL changes what the image may be redistributed as. Read on 2026-12-03, five of them
(annotated-types, jsonschema-specifications, six, sspilib, typing-inspection) had already slipped in.

The libraries are found the way pip finds them: from what `pyproject.toml` (every extra but `dev`) and
`requirements.txt` (what the image installs) declare, through the metadata of each installed distribution,
markers evaluated for this platform. Only what is installed can be read, so a check run with fewer extras
judges fewer libraries; the `licenses` workflow installs them all and sets `DBABRAIN_LICENSE_CHECK=complete`,
which turns a declared library that is not installed into a failure instead of a silence.
"""

from __future__ import annotations

import importlib.metadata as metadata
import os
import re
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

REPO = Path(__file__).resolve().parents[2]

# A copyleft library is allowed only by name, with the reason it is acceptable written beside it - the same
# reason THIRD_PARTY_NOTICES.md gives its reader. A new one fails until someone has read its terms.
REVIEWED_WEAK_COPYLEFT = {
    "paramiko": "LGPL-2.1, pure Python, imported unmodified and replaceable (notices: The LGPL libraries)",
    "pymssql": "LGPL-2.1, imported unmodified; its wheel's FreeTDS is LGPL too (notices: The LGPL libraries)",
    "certifi": "MPL-2.0, unmodified; its source is the PyPI distribution",
    "ldap3": "LGPL-3.0, pure Python, required by impacket [wmi] and not imported by DBA Brain (notices: The LGPL libraries)",
}

# Never acceptable for a library imported into an Apache-2.0 tool that is redistributed as an image: no
# review can make them fit, so they are not on any list. AGPL and SSPL reach users of a network service.
_STRONG = re.compile(r"\bA?GPL|AFFERO|SERVER SIDE PUBLIC|\bSSPL|(?<!LESSER )GENERAL PUBLIC LICENSE")
_WEAK = re.compile(r"\bLGPL|LESSER GENERAL PUBLIC|LIBRARY GENERAL PUBLIC|\bMPL\b|MPL-|MOZILLA|\bEPL\b|EPL-|ECLIPSE PUBLIC")
# "Proprietary" only: "commercial" is in Apache-2.0's own text and "All rights reserved" in every BSD text.
_UNFREE = re.compile(r"PROPRIETARY")


def _declared_requirements() -> list[str]:
    project = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    roots = list(project["dependencies"])
    for extra, requirements in project.get("optional-dependencies", {}).items():
        if extra != "dev":
            roots.extend(requirements)
    for line in (REPO / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            roots.append(line)
    return roots


def _installed_closure() -> tuple[dict[str, metadata.Distribution], set[str]]:
    """Every installed distribution reachable from the declared requirements, and the declared names not installed."""
    found: dict[str, metadata.Distribution] = {}
    walked: set[tuple[str, frozenset[str]]] = set()
    absent: set[str] = set()
    pending = [(raw, frozenset[str]()) for raw in _declared_requirements()]
    while pending:
        raw, wanted_extras = pending.pop()
        requirement = Requirement(raw)
        if requirement.marker is not None and not any(
            requirement.marker.evaluate({"extra": extra}) for extra in (wanted_extras or {""})
        ):
            continue
        name = canonicalize_name(requirement.name)
        try:
            distribution = metadata.distribution(requirement.name)
        except metadata.PackageNotFoundError:
            absent.add(name)
            continue
        key = (name, frozenset(requirement.extras))
        if key in walked:
            continue
        walked.add(key)
        found[name] = distribution
        pending.extend((child, frozenset(requirement.extras)) for child in distribution.requires or [])
    return found, absent


def _license_evidence(distribution: metadata.Distribution) -> str:
    """What the distribution says its license is: the SPDX expression, the License field, the classifiers, and
    the head of its license files when the metadata says nothing (pyrage states it in its LICENSE alone)."""
    meta = distribution.metadata
    parts = [meta.get("License-Expression") or "", meta.get("License") or ""]
    parts += [c for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    if not any(part.strip() for part in parts):
        for license_file in meta.get_all("License-File") or []:
            for path in (f"licenses/{license_file}", license_file):
                text = distribution.read_text(path)
                if text:
                    parts.append("\n".join(text.splitlines()[:5]))
                    break
    return "\n".join(part for part in parts if part.strip())


def _python_libraries_section() -> str:
    text = (REPO / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    return text.split("## Python libraries", 1)[1].split("\n## ", 1)[0]


def _closure_or_skip() -> dict[str, metadata.Distribution]:
    found, _absent = _installed_closure()
    if not found:
        pytest.skip("none of the declared libraries is installed in this environment")
    return found


def test_every_installed_library_is_named_in_the_third_party_notices():
    named = {canonicalize_name(word) for word in re.findall(r"[A-Za-z0-9][A-Za-z0-9._-]*", _python_libraries_section())}
    unnamed = sorted(name for name in _closure_or_skip() if name not in named)
    assert not unnamed, f"add to THIRD_PARTY_NOTICES.md, Python libraries, with their license: {unnamed}"


def test_every_installed_library_states_a_license():
    silent = sorted(name for name, dist in _closure_or_skip().items() if not _license_evidence(dist))
    assert not silent, f"no license in the metadata or license files of: {silent} - read it and decide by hand"


def test_no_installed_library_is_under_a_strong_copyleft_or_unfree_license():
    found = []
    for name, distribution in _closure_or_skip().items():
        evidence = _license_evidence(distribution).upper()
        if _WEAK.search(evidence):
            continue  # an LGPL text names the GPL it amends: judged as weak below, not as strong here
        if _STRONG.search(evidence) or _UNFREE.search(evidence):
            found.append(f"{name}: {evidence.splitlines()[0][:80]}")
    assert not found, f"cannot ship under Apache-2.0 in the image: {found}"


def test_a_weak_copyleft_library_is_one_somebody_reviewed():
    unreviewed = []
    for name, distribution in _closure_or_skip().items():
        evidence = _license_evidence(distribution).upper()
        if _WEAK.search(evidence) and name not in REVIEWED_WEAK_COPYLEFT:
            unreviewed.append(f"{name}: {evidence.splitlines()[0][:80]}")
    assert not unreviewed, f"review the terms, then add to REVIEWED_WEAK_COPYLEFT and the notices: {unreviewed}"


def test_every_reviewed_copyleft_library_is_explained_in_the_notices():
    section = _python_libraries_section()
    for name in REVIEWED_WEAK_COPYLEFT:
        assert re.search(rf"\b{re.escape(name)}\b", section, re.IGNORECASE), name


@pytest.mark.skipif(
    os.environ.get("DBABRAIN_LICENSE_CHECK") != "complete",
    reason="only where every extra is installed: the licenses workflow sets DBABRAIN_LICENSE_CHECK=complete",
)
def test_where_the_check_is_complete_every_declared_library_is_installed():
    _found, absent = _installed_closure()
    assert not absent, f"declared but not installed, so their licenses were not read: {sorted(absent)}"


def test_the_matchers_read_the_licenses_they_are_meant_to():
    # The three expressions decide what ships; a typo in one would pass every library silently.
    assert _STRONG.search("GPL-3.0-ONLY") and _STRONG.search("AGPL-3.0") and _STRONG.search("SSPL-1.0")
    assert _STRONG.search("GNU GENERAL PUBLIC LICENSE")
    assert not _STRONG.search("GNU LESSER GENERAL PUBLIC LICENSE") and not _STRONG.search("LGPL-2.1")
    assert _WEAK.search("GNU LESSER GENERAL PUBLIC LICENSE")
    assert _WEAK.search("LGPL-2.1") and _WEAK.search("MPL-2.0") and _WEAK.search("MOZILLA PUBLIC LICENSE 2.0 (MPL 2.0)")
    for permissive in ("MIT", "MIT-0", "BSD-3-CLAUSE", "APACHE-2.0 OR BSD-3-CLAUSE", "PSF-2.0", "UPL-1.0 OR APACHE-2.0", "ISC"):
        assert not (_STRONG.search(permissive) or _WEAK.search(permissive) or _UNFREE.search(permissive)), permissive
