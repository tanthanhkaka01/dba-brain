"""A build is the files of the package a process imported, measured - so a changed copy is a different build.

2.4.0.1, layer 3 (the operator, 2026-12-18: *record the build only*): a node tells dbabrain.dev which build it runs,
and the operator's master compares it with the published release of the version it states, naming the files that
differ. That is only worth recording if the digest moves with every byte that runs and with nothing else: a digest
blind to one file lets a changed copy pass for the release, and one that moves with Python's own bytecode cache says
every node runs a changed build and teaches its reader to ignore it. The canonical text is held to
``tests/fixtures/build_digest_vector.json``, measured both as a tree (what a node runs) and as a wheel (what PyPI
publishes, ``wheel_files``) - the two sides of one comparison, which must agree to the byte.
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path

import pytest

from dbabrain.lib import build_digest as bd

VECTOR = json.loads((Path(__file__).parent.parent / "fixtures" / "build_digest_vector.json").read_text(encoding="utf-8"))


def _tree(root: Path, entries) -> Path:
    """The vector's files written under ``root`` - ``root/dbabrain`` is the package."""
    for item in entries:
        path = root.joinpath(*item["path"].split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(base64.b64decode(item["content_b64"]))
    return root / "dbabrain"


@pytest.fixture
def package(tmp_path) -> Path:
    return _tree(tmp_path, VECTOR["files"] + VECTOR["skipped"])


def test_the_vector_tree_measures_to_the_vectors_digest_and_text(package):
    build = bd.measure(package)

    assert bd.canonical_text(build.files) == VECTOR["canonical_text"]
    assert build.digest == VECTOR["digest"]
    assert build.version == VECTOR["version"] and build.file_count == len(VECTOR["files"])


def test_paths_are_sorted_by_their_utf8_bytes_not_by_their_parts_or_code_points(package):
    paths = [path for path, _size, _sha in bd.measure(package).files]

    assert paths == sorted(paths, key=lambda p: p.encode("utf-8"))
    assert paths.index("dbabrain/a-b.py") < paths.index("dbabrain/a.py") < paths.index("dbabrain/a/b.py")
    assert paths.index("dbabrain/lib/z.py") < paths.index("dbabrain/lib/\u00e9t\u00e9.py")


def test_the_same_tree_measured_twice_is_the_same_digest(tmp_path):
    first = bd.measure(_tree(tmp_path / "one", VECTOR["files"]))
    second = bd.measure(_tree(tmp_path / "two", VECTOR["files"]))

    assert first == second


def test_one_byte_changed_is_another_build(package):
    before = bd.measure(package).digest
    (package / "a.py").write_bytes((package / "a.py").read_bytes() + b" ")

    assert bd.measure(package).digest != before


def test_line_endings_are_measured_as_they_are_never_normalised(package):
    before = bd.measure(package).digest
    (package / "crlf.sql").write_bytes(b"SELECT 1;\nSELECT 2;\n")

    assert bd.measure(package).digest != before


def test_a_file_added_is_another_build(package):
    before = bd.measure(package).digest
    (package / "lib" / "extra.py").write_bytes(b"# added\n")

    assert bd.measure(package).digest != before


def test_a_file_removed_is_another_build(package):
    before = bd.measure(package).digest
    (package / "lib" / "z.py").unlink()

    assert bd.measure(package).digest != before


def test_a_pyc_outside_pycache_counts(package):
    before = bd.measure(package).digest
    (package / "lib" / "planted.pyc").write_bytes(b"\x00 planted")

    after = bd.measure(package)
    assert after.digest != before and "dbabrain/lib/planted.pyc" in [p for p, _s, _h in after.files]


def test_pythons_own_bytecode_cache_is_never_measured(package):
    before = bd.measure(package).digest
    cache = package / "a" / "__pycache__"
    cache.mkdir()
    (cache / "b.cpython-313.pyc").write_bytes(b"\x00 bytecode")

    assert bd.measure(package).digest == before


class _Linked:
    """A directory entry that says it is a link - what ``os.scandir`` gives for one, on a machine that cannot make
    one (Windows without the right to)."""

    def __init__(self, entry) -> None:
        self._entry, self.name, self.path = entry, entry.name, entry.path

    def is_symlink(self) -> bool:
        return True


def test_a_symbolic_link_in_the_package_is_refused_by_name_never_followed(package, tmp_path, monkeypatch):
    outside = tmp_path / "outside.py"
    outside.write_bytes(b"# not part of the package\n")
    try:
        os.symlink(outside, package / "lib" / "linked.py")
    except OSError:
        # This machine cannot make a link: the entry is made to say it is one, as scandir says of a real link.
        (package / "lib" / "linked.py").write_bytes(b"")
        real = os.scandir

        class _Scan:
            def __init__(self, folder) -> None:
                self._it = real(folder)

            def __enter__(self):
                return [(_Linked(e) if e.name == "linked.py" else e) for e in self._it.__enter__()]

            def __exit__(self, *exc):
                return self._it.__exit__(*exc)

        monkeypatch.setattr(bd.os, "scandir", _Scan)

    with pytest.raises(bd.BuildDigestError, match=r"dbabrain/lib/linked\.py is a symbolic link"):
        bd.measure(package)


def test_a_tree_that_states_no_version_is_not_a_build(package):
    (package / "lib" / "version.py").write_bytes(b"VERSION = 'x'\n")

    with pytest.raises(bd.BuildDigestError, match="states no __version__"):
        bd.measure(package)


def test_a_path_that_is_not_a_folder_is_refused_by_name(tmp_path):
    with pytest.raises(bd.BuildDigestError, match="is not a folder"):
        bd.measure(tmp_path / "nothing-here")


def test_the_running_build_is_this_package_measured_once():
    first = bd.running()

    assert first is bd.running()
    assert first.version == __import__("dbabrain.lib.version", fromlist=["__version__"]).__version__
    assert "dbabrain/lib/build_digest.py" in [p for p, _s, _h in first.files]
    assert not any("/__pycache__/" in p for p, _s, _h in first.files)


def _wheel(entries, extra: dict[str, bytes] | None = None) -> bytes:
    """A wheel as one is published: the package's files, a folder entry and its dist-info, deflated."""
    import io
    import zipfile

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as wheel:
        wheel.writestr("dbabrain/lib/", b"")
        for item in entries:
            wheel.writestr(item["path"], base64.b64decode(item["content_b64"]))
        wheel.writestr("dbabrain-9.99.1.dist-info/METADATA", "Name: dbabrain\nVersion: 9.99.1\n")
        for name, data in (extra or {}).items():
            wheel.writestr(name, data)
    return out.getvalue()


def test_a_wheel_measures_to_the_digest_of_the_tree_it_installs(package):
    files = bd.wheel_files(_wheel(VECTOR["files"] + VECTOR["skipped"]))

    assert files == bd.measure(package).files
    assert bd.digest_of(files) == VECTOR["digest"]


def test_a_wheel_that_is_not_a_zip_or_holds_a_link_is_refused_by_name():
    import io
    import zipfile

    with pytest.raises(bd.BuildDigestError, match="not a ZIP file"):
        bd.wheel_files(b"not a wheel")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as wheel:
        link = zipfile.ZipInfo("dbabrain/lib/link.py")
        link.external_attr = (0o120777 << 16)
        wheel.writestr(link, "/etc/passwd")
    with pytest.raises(bd.BuildDigestError, match="symbolic link"):
        bd.wheel_files(out.getvalue())


def test_the_files_that_differ_are_named_in_the_texts_order_whichever_side_holds_them():
    published = (("dbabrain/a.py", 1, "a" * 64), ("dbabrain/b.py", 2, "b" * 64), ("dbabrain/c.py", 3, "c" * 64))
    stated = (("dbabrain/c.py", 3, "c" * 64), ("dbabrain/b.py", 2, "e" * 64), ("dbabrain/planted.py", 4, "f" * 64))

    assert bd.differing_files(stated, published) == ["dbabrain/a.py", "dbabrain/b.py", "dbabrain/planted.py"]
    assert bd.differing_files(published, published) == []
