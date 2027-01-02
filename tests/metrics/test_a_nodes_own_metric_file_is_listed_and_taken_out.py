"""``metrics own-files`` says which metric files a node keeps of its own, and takes one out for good (2.9.0.18).

Such a file is read in the place of the package's. Left there after its reason has gone it hides every later mend of that file, and on a
sealed node nothing could take it out: its sealed twin brought it back at the next start.
"""

from __future__ import annotations

import pytest

from dbabrain.lib import errors, sealed_tree
from dbabrain.lib.paths import builtin_asset_root
from dbabrain.metrics import cli, own_files

PACKAGE = builtin_asset_root("metrics")
SQL, SHELL = "sqlserver/001_sqlserver_instance_status.sql", next(path.relative_to(PACKAGE).as_posix() for path in sorted((PACKAGE / "os" / "linux").glob("*.sh")))


@pytest.fixture
def node(tmp_path, monkeypatch):
    monkeypatch.setattr(own_files, "TOOL_ROOT", tmp_path)

    def put(relative, data):
        path = tmp_path / "assets" / "metrics" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path
    return put


def test_each_file_is_said_by_what_it_is_to_the_packages(node):
    sql, shell = (PACKAGE / SQL).read_bytes(), (PACKAGE / SHELL).read_bytes()
    node(SQL, sql.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    node(SHELL, shell + b"\n# a word of ours\n\n")
    node("sqlserver/900_ours.sql", b"SELECT 1")
    assert own_files.survey() == [{"path": SHELL, "state": "comments"}, {"path": SQL, "state": "same"}, {"path": "sqlserver/900_ours.sql", "state": "own"}]
    assert own_files.hiding(own_files.survey()) == ""
    node(SQL, sql + b"\nSELECT 2;\n")
    assert [item for item in own_files.survey() if item["state"] == "hides"] == [{"path": SQL, "state": "hides"}]
    assert SQL in own_files.hiding(own_files.survey())


def test_a_literal_that_looks_like_a_comment_is_code(node):
    sql = (PACKAGE / SQL).read_bytes()
    node(SQL, sql + b"\nSELECT '/* not a comment */';\n")
    assert own_files.survey() == [{"path": SQL, "state": "hides"}]


def test_a_node_with_no_folder_of_its_own_has_none(node):
    assert own_files.survey() == [] and own_files.hiding([]) == ""


def test_one_is_taken_out_only_with_apply_and_the_packages_is_read_then(node, capsys):
    path = node(SQL, (PACKAGE / SQL).read_bytes())
    assert cli.main(["own-files", "--remove", f"assets/metrics/{SQL}"]) == 0
    assert path.is_file() and "would be taken out" in capsys.readouterr().out
    assert cli.main(["own-files", "--remove", SQL, "--apply"]) == 0
    assert not path.exists() and own_files.survey() == []


@pytest.mark.parametrize("asked, why", [([SQL], "--also-different"), (["sqlserver/900_ours.sql"], "nothing to run"), (["../../data/users.json"], "not under"),
                                        ([SHELL, SQL], "--also-different")])
def test_what_would_lose_something_is_refused_and_nothing_goes(node, asked, why, capsys):
    kept = [node(SQL, b"SELECT 2;"), node("sqlserver/900_ours.sql", b"SELECT 1"), node(SHELL, (PACKAGE / SHELL).read_bytes())]
    assert cli.main(["own-files", *(word for path in asked for word in ("--remove", path)), "--apply"]) == 1
    assert why in capsys.readouterr().err and all(path.is_file() for path in kept)
    with pytest.raises(errors.Refused):
        own_files.remove(asked, apply=True)


def test_one_that_says_something_else_goes_by_consent(node):
    path = node(SQL, b"SELECT 2;")
    assert own_files.remove([SQL], apply=True, also_different=True) == [{"path": SQL, "state": "hides", "removed": True}]
    assert not path.exists()


def test_on_a_sealed_node_its_sealed_twin_goes_with_it(node, tmp_path, monkeypatch):
    path = node(SQL, (PACKAGE / SQL).read_bytes())
    tree = tmp_path / "sealed"
    twin = tmp_path / sealed_tree.sealed_relative(f"assets/metrics/{SQL}")
    twin.parent.mkdir(parents=True)
    twin.write_bytes(b"age-encryption.org/v1\n")
    beside = twin.with_name("002_other.sql.age")
    beside.write_bytes(b"age-encryption.org/v1\n")
    monkeypatch.setattr(sealed_tree, "tree_from_env", lambda _environ=None: tree)
    with pytest.raises(sealed_tree.SealedTreeError, match="still there"):
        sealed_tree.forget(path)
    own_files.remove([SQL], apply=True)
    assert not path.exists() and not twin.exists() and beside.is_file()
    assert sealed_tree.forget(path) is None, "a second time there is nothing"
